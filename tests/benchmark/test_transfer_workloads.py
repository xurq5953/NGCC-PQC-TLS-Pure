"""Regression coverage for transfer sizing, immutable data, and receiver accounting."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from benchmark import cycle_protocol, dataset, uploads
from benchmark.cycles import run_case, run_cycle
from benchmark.planning import workload_plan
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import parse_draft
from benchmark.workloads import PRESETS, Workload, parse
from tests.benchmark.test_f02_core import draft
from tools.contracts.errors import ContractError


class TransferWorkloadTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        root.chmod(0o700)
        self.store = Store(root)

    def test_presets_have_original_transfer_shape(self) -> None:
        for profile, expected in zip(PRESETS.values(), [(100, 1, 1), (1000, 10, 1), (2000, 2000, 8)], strict=True):
            self.assertEqual((profile.item_count, profile.request_count, profile.pool_size), expected)
            self.assertEqual(parse(profile.parameters()), profile)
            seed, items = dataset.generate(42, profile)
            self.assertEqual(dataset.generate(seed, profile)[1], items)
            self.assertEqual({len(item) for item in items}, {profile.item_bytes})
        with self.assertRaises(ContractError):
            workload_plan(PRESETS["connection-pool"], 100, 11)
        with self.assertRaises(ContractError):
            parse(Workload(17, 3, 1, "fixed_keepalive_pool", 4).parameters())

    def test_immutable_upload_accepts_short_final_chunk(self) -> None:
        profile = Workload(17, 101, 1, "fixed_keepalive_pool", 2)
        _, items = dataset.generate(42, profile)
        identity = str(uuid4())
        uploads.begin(self.store, "owner", identity, profile, "Transfer dataset")
        encoded = [base64.b64encode(item).decode("ascii") for item in items]
        uploads.chunk(self.store, "owner", identity, 0, encoded[:100])
        uploads.chunk(self.store, "owner", identity, 1, encoded[100:])
        data = uploads.commit(self.store, "owner", identity, dataset.content_digest(items, profile))
        self.assertEqual(data["workload_profile"], profile.snapshot())
        self.assertEqual(self.store.dataset_items("owner", data["dataset_id"]), items)

    def test_ack_covers_exact_request_and_replay_is_rejected(self) -> None:
        profile = Workload(19, 2, 3, "single_keepalive", 1)
        _, items = dataset.generate(3, profile)
        context = {
            "group_id": str(uuid4()),
            "case_id": str(uuid4()),
            "cycle_id": str(uuid4()),
            "dataset_digest": dataset.content_digest(items, profile),
            "config_digest": "ac" * 32,
            "payload_digests": [hashlib.sha256(item).hexdigest() for item in items],
            "tls_profile_id": "profile",
            "repeat_index": 1,
            "workload_profile": profile.snapshot(),
        }
        root = self.store.group_path(context["group_id"]) / "cases" / context["case_id"] / "cycles" / "1"
        self.store.write_json(root / "context.json", context)
        self.store.write_json(root / "ledger.json", {"closed": False, "accepted": {}, "confirmed_count": 0})
        first, second = (cycle_protocol.make_packet(context, items, index) for index in (1, 2))
        with self.assertRaises(ContractError):
            cycle_protocol.receive(self.store, second, "profile")
        for packet in (first, second):
            ack = cycle_protocol.receive(self.store, packet, "profile")
            self.assertEqual(cycle_protocol.validate_ack(packet, ack)["confirmed_count"], 3)
            with self.assertRaises(ContractError):
                cycle_protocol.receive(self.store, packet, "profile")
        self.assertEqual(self.store.read_json(root / "ledger.json")["confirmed_count"], 6)

    def test_planned_cycles_keep_partial_confirmation_without_retry(self) -> None:
        profile = Workload(32, 2, 1, "single_keepalive", 1)
        selection = parse_draft({**draft(), "sampling_policy": "planned_cycles", "workload": profile.parameters(), "repetitions": 2})
        case = {
            "key_establishment_id": selection.key_establishment_ids[0],
            "tls_authentication_id": selection.tls_authentication_ids[0],
            "tls_profile_id": "test-profile",
            "tls_profile": {"id": "test-profile"},
            "network_profile_id": "local",
            "network_profile": {"topology": "loopback-v1"},
        }
        group_id = self.store.submit("owner", str(uuid4()), selection, [case], {})["group_id"]
        config = self.store.group_config("owner", group_id)
        payloads = self.store.dataset_items("owner", config["dataset"]["dataset_id"])
        context = {
            "dataset_digest": config["dataset"]["dataset_digest"],
            "config_digest": "ac" * 32,
            "payload_digests": [hashlib.sha256(item).hexdigest() for item in payloads],
            "tls_profile_id": case["tls_profile_id"],
        }
        seen = []
        store = self.store

        class Session:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                self.connection_id = "fixture"
                self.count = 0

            def send(self, packet: dict) -> dict:
                identity = (packet["repeat_index"], packet["request_index"])
                seen.append(identity)
                if identity == (1, 2):
                    raise ContractError("NETWORK_TIMEOUT", "Fixture dropped one response")
                self.count += 1
                return {
                    "response": cycle_protocol.receive(store, packet, "test-profile"),
                    "tls_evidence": {"connection_id": self.connection_id, "connection_requests": self.count},
                }

            def close(self) -> None:
                pass

        with (
            patch("benchmark.cycles.client_binary"),
            patch("profiles.tls.benchmark_gateway.client_material"),
            patch("benchmark.cycles.run_cycle", new=partial(run_cycle, session_factory=Session)),
            patch("benchmark.qualification.record_pass", return_value={"status": "success", "verified_at": "fixture"}),
        ):
            samples = run_case(store, config, config["cases"][0], context, payloads, object(), lambda: False)
        self.assertEqual(seen, [(1, 1), (1, 2), (2, 1), (2, 2)])
        self.assertEqual([row["status"] for row in samples], ["partial", "success"])
        summary = summarize(config, samples)
        self.assertEqual(summary["confirmation_rate"], 0.75)
        self.assertEqual(summary["cycle_success_rate"], 0.5)
