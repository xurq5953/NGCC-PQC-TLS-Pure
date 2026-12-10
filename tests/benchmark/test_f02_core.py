"""Small F02 contract/data/envelope/confirmation tests; no product fault API."""

from __future__ import annotations

import copy
import hashlib
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from benchmark import dataset, encoding
from benchmark.cycle_protocol import confirm, make_packet, validate_ack
from benchmark.engine import execute_group
from benchmark.store import Store
from benchmark.types import parse_draft
from benchmark.workloads import PROTOCOL_WORKLOAD
from tools.contracts.errors import ContractError


def draft() -> dict:
    return {
        "spec_version": "tls-benchmark-v1",
        "sampling_policy": "successful_repeats",
        "dataset": {"source": "auto", "dataset_id": None},
        "tls_mode": "hybrid",
        "tls_backend_id": "oqs-reference",
        "security_level": 0,
        "classical_group": "x25519",
        "key_establishment_ids": ["ke-nist-mlkem768"],
        "tls_authentication_ids": ["auth-classic-ecdsa-p256"],
        "network_profile_ids": ["local"],
        "repetitions": 5,
    }


class CoreTests(unittest.TestCase):
    def test_submission_retry_busy_and_partial_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_root = Path(temporary)
            data_root.chmod(0o700)
            store = Store(data_root)
            selection = parse_draft(draft())
            request_id = str(uuid4())
            cases = [{"tls_profile_id": "fixture"}]
            accepted = store.submit("owner1", request_id, selection, cases, {})
            self.assertEqual(store.submit("owner1", request_id, selection, [], {}), accepted)
            self.assertEqual(store.list_datasets("owner1")["total"], 1)
            store.path("active.json").unlink()
            self.assertEqual(store.previous_submission("owner1", request_id, selection), accepted)
            self.assertTrue(store.path("active.json").exists())
            with self.assertRaises(ContractError) as busy:
                store.submit("owner2", str(uuid4()), selection, cases, {})
            self.assertEqual(busy.exception.code, "EXPERIMENT_BUSY")
            with self.assertRaises(ContractError) as conflict:
                store.previous_submission("owner1", request_id, parse_draft({**draft(), "repetitions": 1}))
            self.assertEqual(conflict.exception.code, "IDEMPOTENCY_CONFLICT")
            self.assertEqual(store.list_datasets("owner2")["total"], 0)

    def test_strict_draft_and_repetition_limits(self) -> None:
        self.assertEqual(parse_draft(draft()).repetitions, 5)
        for version in ("bench-1", "bench-2", "bench-3", "bench-4", "bench-5"):
            with self.subTest(version=version), self.assertRaises(ContractError) as failure:
                parse_draft({**draft(), "spec_version": version})
            self.assertEqual(failure.exception.field, "spec_version")
        for key in ("warmup", "fault", "test_mode", "custom_network", "count", "message_size", "arbitrary_url", "message_signatures"):
            with self.subTest(key=key), self.assertRaises(ContractError):
                parse_draft({**draft(), key: 0})
        for count in (True, 0, 101, 1.5):
            with self.subTest(count=count), self.assertRaises(ContractError):
                parse_draft({**draft(), "repetitions": count})
        with self.assertRaises(ContractError):
            parse_draft({**draft(), "dataset": {"source": "auto", "dataset_id": str(uuid4())}})

    def test_queued_legacy_groups_cannot_run(self) -> None:
        for version in ("bench-1", "bench-2", "bench-3", "bench-4", "bench-5"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temporary:
                store = Store(Path(temporary))
                selection = parse_draft(draft())
                accepted = store.submit("owner1", str(uuid4()), selection, [{"tls_profile_id": "fixture"}], {})
                group_id = accepted["group_id"]
                root = store.group_path(group_id)
                config = store.group_config("owner1", group_id)
                config["draft"]["spec_version"] = version
                store.write_json(root / "config.json", config)
                with patch("benchmark.transport.send_packet") as send:
                    summary = execute_group(group_id, lambda: False, store=store)
                send.assert_not_called()
                self.assertEqual(summary["started_repeats"], 0)
                status = store.read_json(root / "status.json")
                self.assertEqual(status["status"], "failed")
                self.assertEqual(status["error"]["error_code"], "SCHEMA_INVALID")
                self.assertEqual(store.group_config("owner1", group_id), config)

    def test_data_is_fixed_and_digest_depends_only_on_raw_bytes(self) -> None:
        seed, items = dataset.generate(7)
        self.assertEqual(seed, 7)
        self.assertEqual([len(item) for item in items], [256] * 100)
        self.assertEqual(items[0], hashlib.shake_256(b"NGCC-DATA-1\0\0\0\0\x07\0\0\0\x01").digest(256))
        self.assertEqual(dataset.content_digest(items), dataset.content_digest(dataset.generate(7)[1]))
        changed = (b"changed", *items[1:])
        self.assertNotEqual(dataset.content_digest(items), dataset.content_digest(changed))
        with self.assertRaises(ContractError):
            dataset.content_digest(items[:-1])
        with self.assertRaises(ContractError):
            dataset.validate_items([b"a" * 3073] * 100)

    def test_exact_envelope_and_identity_binding(self) -> None:
        group_id, case_id = str(uuid4()), str(uuid4())
        raw = b"hello"
        payload = encoding.encode(group_id, case_id, 2, 9, "ab" * 32, "cd" * 32, raw)
        expected = encoding.PREFIX + UUID(group_id).bytes + UUID(case_id).bytes + struct.pack(">II", 2, 9) + bytes.fromhex("ab" * 32) + bytes.fromhex("cd" * 32) + struct.pack(">I", 5) + raw
        self.assertEqual(payload, expected)
        self.assertEqual(encoding.decode(payload)["raw_payload"], raw)
        with self.assertRaises(ContractError):
            encoding.decode(payload + b"trailing")
        self.assertNotEqual(payload, encoding.encode(group_id, case_id, 3, 9, "ab" * 32, "cd" * 32, raw))

    def packet(self) -> tuple[dict, dict]:
        group_id, case_id, cycle_id = str(uuid4()), str(uuid4()), str(uuid4())
        items = dataset.generate(9)[1]
        context = {
            "group_id": group_id,
            "case_id": case_id,
            "cycle_id": cycle_id,
            "repeat_index": 1,
            "repetitions": 5,
            "dataset_digest": dataset.content_digest(items),
            "config_digest": "ca" * 32,
            "payload_digests": [hashlib.sha256(raw).hexdigest() for raw in items],
            "tls_profile_id": "fixture",
            "workload_profile": PROTOCOL_WORKLOAD.snapshot(),
        }
        return make_packet(context, items, 1), context

    def test_confirmation_binds_all_items_to_the_registered_request(self) -> None:
        packet, context = self.packet()
        profile = context["tls_profile_id"]
        response = confirm(packet, context, profile)
        self.assertEqual(validate_ack(packet, response)["confirmed_count"], 100)
        for field, value in (("confirmed", False), ("payload_digest", "ff" * 32), ("item_index", 2)):
            changed = copy.deepcopy(response)
            changed["items"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_ack(packet, changed)
        with self.assertRaises(ContractError):
            confirm({**packet, "repeat_index": 2}, context, profile)
        with self.assertRaises(ContractError):
            confirm({**packet, "records": packet["records"][:-1] + packet["records"][:1]}, context, profile)

    def test_storage_owner_soft_delete_and_content_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_root = Path(temporary)
            data_root.chmod(0o700)
            store = Store(data_root)
            self.assertFalse(store.root.exists())
            summary = store.create_dataset("owner1", seed=7)
            identity = summary["dataset_id"]
            self.assertEqual(store.dataset_items("owner1", identity), dataset.generate(7)[1])
            with self.assertRaises(ContractError):
                store.dataset_summary("owner2", identity)
            self.assertEqual(store.list_datasets("owner2")["total"], 0)
            store.delete_dataset("owner1", identity)
            self.assertEqual(store.list_datasets("owner1")["total"], 0)
            self.assertEqual(store.dataset_items("owner1", identity, historical=True), dataset.generate(7)[1])
            with self.assertRaises(ContractError):
                store.dataset_items("owner1", identity)
            target = store.dataset_path(identity) / "items.jsonl"
            target.chmod(0o644)
            with self.assertRaises(ContractError):
                store.read(target)

    def test_store_rejects_path_escape_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_root = Path(temporary)
            data_root.chmod(0o700)
            store = Store(data_root)
            with self.assertRaises(ContractError):
                store.path("..", "outside")
            store.directory(store.root)
            link = store.root / "linked"
            os.symlink(data_root, link, target_is_directory=True)
            with self.assertRaises(ContractError):
                store.path("linked", "secret")


if __name__ == "__main__":
    unittest.main()
