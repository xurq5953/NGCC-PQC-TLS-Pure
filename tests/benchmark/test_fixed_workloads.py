"""Fixed contract, large immutable datasets, replay ledger and partial-cycle accounting."""

from __future__ import annotations

import base64
import copy
import hashlib
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from benchmark import cycle_protocol, dataset, uploads
from benchmark.cycles import interrupted_cycle, run_cycle
from benchmark.export import export
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import Draft, canonical, parse_draft
from benchmark.workloads import WORKLOAD_PROFILES, from_snapshot, get_profile, validate_payloads, workload_plan
from tools.contracts.errors import ContractError


def financial_items(identity: str) -> tuple[bytes, ...]:
    profile = get_profile(identity)
    items = []
    for i in range(1, profile.item_count + 1):
        value = {"schema": "financial-workload-2", "scene": profile.scene, "workload_profile_id": identity, "synthetic": True, "message_id": f"M-{profile.scene}-{i}"}
        if profile.scene == "payment":
            value["instructions"] = [{"instruction_id": f"P{i}", "amount_minor": i}]
        elif profile.scene == "clearing":
            value["entries"] = [{"entry_id": f"C{i}", "debit_minor": i, "credit_minor": i + 1}]
        else:
            value.update(query_id=f"Q{i}", features={"account_age_days": i, "amount_minor": i * 100})
        value["test_extension"] = ""
        value["test_extension"] = "x" * (profile.item_bytes - len(canonical(value)))
        items.append(canonical(value))
    return tuple(items)


def fixture(store: Store, identity: str) -> tuple:
    profile = get_profile(identity)
    payloads = financial_items(identity)
    group, case_id = str(uuid4()), str(uuid4())
    checksum = dataset.content_digest(payloads, identity)
    case = {
        "case_id": case_id,
        "key_establishment_id": "test-kem",
        "tls_authentication_id": "test-auth",
        "tls_profile_id": "test-profile",
        "network_profile_id": "local",
        "network_profile": {"topology": "loopback-v1"},
        "tls_profile": {"id": "test-profile"},
    }
    context = {
        "group_id": group,
        "case_id": case_id,
        "dataset_digest": checksum,
        "config_digest": "ab" * 32,
        "payload_digests": [hashlib.sha256(raw).hexdigest() for raw in payloads],
        "tls_profile_id": "test-profile",
        "workload_profile_id": identity,
        "cycle_id": str(uuid4()),
        "repeat_index": 1,
    }
    config = {"group_id": group, "draft": {"spec_version": "bench-4", "repetitions": 1}, "workload_profile": profile.snapshot(), "method": "tls-business-cycle-v1", "planned_repeats": 1}
    store.write_json(store.group_path(group) / "status.json", {"status": "running"})
    root = store.group_path(group) / "cases" / case_id / "cycles/1"
    store.write_json(root / "context.json", context)
    store.write_json(root / "ledger.json", {"closed": False, "accepted": {}, "confirmed_count": 0})
    return config, case, context, payloads


class FixedWorkloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        root.chmod(0o700)
        self.store = Store(root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_sizes_counts_budget_and_strict_draft(self) -> None:
        for identity, profile in WORKLOAD_PROFILES.items():
            items = financial_items(identity)
            self.assertEqual(len(validate_payloads(items, identity)), profile.item_count)
            self.assertEqual(set(map(len, items)), {profile.item_bytes})
            plan = workload_plan(identity, 5, 2)
            self.assertEqual(plan["planned_requests"], profile.request_count * 10)
            self.assertEqual(plan["planned_messages"], profile.item_count * 10)
        value = {
            "spec_version": "bench-4",
            "dataset": {"source": "existing", "dataset_id": str(uuid4())},
            "workload_profile_id": "risk-query-v1",
            "tls_mode": "hybrid",
            "tls_backend_id": "oqs-reference",
            "security_level": 0,
            "classical_group": "x25519",
            "key_establishment_ids": ["ke-nist-mlkem768"],
            "tls_authentication_ids": ["auth-nist-mldsa65"],
            "network_profile_ids": ["local"],
            "repetitions": 5,
        }
        self.assertEqual(parse_draft(value).method, "tls-business-cycle-v1")
        for field, fixed in (("pool_size", 100), ("item_count", 2), ("target_qps", 500), ("connection_policy", "fresh"), ("packet_size", 100)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                parse_draft({**value, field: fixed})
        with self.assertRaises(ContractError):
            workload_plan("risk-query-v1", 5, 5)

    def test_large_upload_roundtrip_and_legacy_digest(self) -> None:
        legacy = dataset.generate(7)[1]
        check = hashlib.sha256(b"NGCC-DATASET-1\0" + (100).to_bytes(4, "big"))
        for raw in legacy:
            check.update(len(raw).to_bytes(4, "big") + raw)
        self.assertEqual(dataset.content_digest(legacy), check.hexdigest())
        for identity in WORKLOAD_PROFILES:
            items = financial_items(identity)
            upload = str(uuid4())
            uploads.begin(self.store, "owner", upload, identity, "Synthetic")
            with self.assertRaises(ContractError):
                uploads.commit(self.store, "owner", upload, dataset.content_digest(items, identity))
            for index in range(len(items) // 100):
                chunk = [base64.b64encode(raw).decode() for raw in items[index * 100 : (index + 1) * 100]]
                uploads.chunk(self.store, "owner", upload, index, chunk)
                uploads.chunk(self.store, "owner", upload, index, chunk)
            metadata = uploads.commit(self.store, "owner", upload, dataset.content_digest(items, identity))
            self.assertEqual(metadata["item_count"], len(items))
            self.assertEqual(self.store.dataset_items("owner", metadata["dataset_id"]), items)
            self.assertEqual(uploads.commit(self.store, "owner", upload, metadata["dataset_digest"]), metadata)
            with self.assertRaises(ContractError):
                self.store.dataset_items("other-owner", metadata["dataset_id"])
            self.store.delete_dataset("owner", metadata["dataset_id"])
            self.assertEqual(self.store.dataset_items("owner", metadata["dataset_id"], historical=True), items)

    def test_sequence_replay_tamper_and_cross_case_rejected(self) -> None:
        config, case, context, items = fixture(self.store, "clearing-exchange-v1")
        parsed = validate_payloads(items, context["workload_profile_id"])
        with self.assertRaises(ContractError):
            cycle_protocol.receive(self.store, cycle_protocol.make_packet(context, items, parsed, 2), "test-profile")
        for index in range(1, 11):
            packet = cycle_protocol.make_packet(context, items, parsed, index)
            ack = cycle_protocol.receive(self.store, packet, "test-profile")
            self.assertEqual(cycle_protocol.validate_ack(packet, ack)["confirmed_count"], 100)
            with self.assertRaises(ContractError):
                cycle_protocol.receive(self.store, packet, "test-profile")
            bad = copy.deepcopy(packet)
            bad["business"]["entry_count"] = 1
            with self.assertRaises(ContractError):
                cycle_protocol.confirm(bad, context, "test-profile")
        wrong = {**context, "cycle_id": str(uuid4())}
        with self.assertRaises(ContractError):
            cycle_protocol.confirm(packet, wrong, "test-profile")

    def test_partial_cycle_is_not_retried_and_counts_real_acknowledgements(self) -> None:
        config, case, context, items = fixture(self.store, "clearing-exchange-v1")
        store = self.store

        class UnitSession:
            def __init__(self, *args, **kwargs):
                self.connection_id, self.count = "unit-test-connection", 0

            def send(self, packet):
                self.count += 1
                if self.count == 3:
                    raise ContractError("TLS_TRANSPORT_ERROR", "unit test injected disconnect")
                return {"response": cycle_protocol.receive(store, packet, "test-profile"), "tls_evidence": {"connection_id": self.connection_id, "connection_requests": str(self.count)}}

            def close(self):
                pass

        sample = run_cycle(store, config, case, context, items, 1, SimpleNamespace(), lambda: False, session_factory=UnitSession)
        self.assertEqual(sample["status"], "partial")
        self.assertEqual((sample["confirmed_count"], sample["sent_requests"], sample["not_started_requests"]), (200, 3, 7))
        summary = summarize(config, [sample])
        self.assertEqual(summary["success_rate"], 0.2)
        self.assertEqual(summary["completed_requests"], 2)
        csv = export(config, [sample], "csv")["content"]
        self.assertNotIn("request_total_ms", csv)
        self.assertNotIn("connection_setup_latency", csv)
        self.assertNotIn("reused_request_latency", csv)

    def test_interruption_preserves_receiver_ledger_without_inventing_client_facts(self) -> None:
        config, case, context, items = fixture(self.store, "clearing-exchange-v1")
        parsed = validate_payloads(items, context["workload_profile_id"])
        packet = cycle_protocol.make_packet(context, items, parsed, 1)
        cycle_protocol.receive(self.store, packet, "test-profile")
        sample = interrupted_cycle(self.store, config["group_id"], {"group_id": config["group_id"], "case_id": case["case_id"], "repeat_index": 1, "request_id": context["cycle_id"]})
        self.assertEqual(sample["confirmed_count"], 100)
        self.assertEqual(sample["status"], "partial")
        self.assertIsNone(sample["online_elapsed_ms"])
        self.assertIsNone(sample["completed_requests"])
        summary = summarize(config, [sample])
        self.assertEqual(summary["success_rate"], 0.1)
        self.assertIsNone(summary["completed_requests"])
        self.assertIsNone(summary["not_started_requests"])

    def test_risk_refills_exactly_eight_connections_until_all_queries_complete(self) -> None:
        config, case, context, items = fixture(self.store, "risk-query-v1")
        self.assertIsNone(get_profile("risk-query-v1").target_qps)
        self.assertEqual(get_profile("risk-query-v1").execution_version, "financial-execution-3")
        self.assertEqual(workload_plan("risk-query-v1", 5, 1)["deadline_budget_s"], 600)
        barrier, lock = threading.Barrier(8), threading.Lock()
        state = {"created": 0, "active": 0, "peak": 0, "closed": 0}
        store = self.store

        class UnitPoolSession:
            def __init__(self, *args, **kwargs):
                with lock:
                    state["created"] += 1
                    self.connection_id = f"unit-pool-{state['created']}"
                self.count = 0
                self.context = store.read_json(store.group_path(config["group_id"]) / "cases" / case["case_id"] / "cycles/1/context.json")

            def send(self, packet):
                with lock:
                    state["active"] += 1
                    state["peak"] = max(state["peak"], state["active"])
                self.count += 1
                try:
                    if self.count == 1:
                        barrier.wait(timeout=15)
                    result = cycle_protocol.confirm(packet, self.context, "test-profile")
                    return {"response": result, "tls_evidence": {"connection_id": self.connection_id, "connection_requests": str(self.count)}}
                finally:
                    with lock:
                        state["active"] -= 1

            def close(self):
                with lock:
                    state["closed"] += 1

        sample = run_cycle(store, config, case, context, items, 1, SimpleNamespace(), lambda: False, session_factory=UnitPoolSession)
        self.assertEqual(sample["status"], "success")
        self.assertEqual((sample["sent_requests"], sample["completed_requests"], sample["confirmed_count"]), (2000, 2000, 2000))
        self.assertEqual((state["created"], state["peak"], state["closed"]), (8, 8, 8))
        self.assertEqual(sample["skipped_requests"], 0)
        self.assertEqual(sample["late_requests"], 0)
        self.assertEqual(sum(row["request_count"] for row in sample["connection_evidence"]), 2000)

    def test_historical_fixed_rate_snapshot_is_not_reinterpreted_as_closed_loop(self) -> None:
        config, _, _, _ = fixture(self.store, "risk-query-v1")
        old = {**config["workload_profile"], "target_qps": 100}
        old.pop("scheduling_policy")
        old.pop("execution_version")
        self.assertEqual(from_snapshot(old).scheduling_policy, "legacy_fixed_rate")
        result = summarize({**config, "workload_profile": old}, [])
        self.assertEqual(result["workload_profile"]["target_qps"], 100)
        self.assertEqual(result["workload_profile"]["execution_version"], "financial-execution-1")
        earlier = {**config["workload_profile"], "execution_version": "financial-execution-2", "cycle_timeout_s": 60}
        historical = summarize({**config, "workload_profile": earlier}, [])
        self.assertEqual(historical["workload_profile"]["cycle_timeout_s"], 60)
        self.assertEqual(historical["workload_profile"]["execution_version"], "financial-execution-2")

    def test_idempotency_binds_frozen_data_and_execution_version(self) -> None:
        profile = get_profile("risk-query-v1")
        metadata = self.store.create_dataset("owner", items=financial_items(profile.id), workload_profile_id=profile.id)
        draft = Draft("existing", metadata["dataset_id"], (), ("test-kem",), ("test-auth",), ("local",), 1, spec_version="bench-4", workload_profile_id=profile.id)
        request = str(uuid4())
        accepted = self.store.submit("owner", request, draft, [{"tls_profile_id": "unit-profile"}], {})
        self.assertEqual(self.store.previous_submission("owner", request, draft), accepted)
        with patch("benchmark.workloads.get_profile", return_value=replace(profile, execution_version="future-execution")):
            with self.assertRaises(ContractError) as failure:
                self.store.previous_submission("owner", request, draft)
        self.assertEqual(failure.exception.code, "IDEMPOTENCY_CONFLICT")

    def test_atomic_snapshot_replacement_during_read_is_valid_but_hardlinks_are_not(self) -> None:
        path = self.store.path("atomic-snapshot.json")
        self.store.write(path, b"old")
        original_fstat = os.fstat
        replaced = False

        def replace_after_open(fd: int):
            nonlocal replaced
            if not replaced:
                replaced = True
                replacement = path.with_suffix(".replacement")
                replacement.write_bytes(b"new")
                replacement.chmod(0o600)
                replacement.replace(path)
            return original_fstat(fd)

        with patch("benchmark.store.os.fstat", side_effect=replace_after_open):
            self.assertEqual(self.store.read(path), b"old")
        self.assertEqual(self.store.read(path), b"new")
        linked = path.with_suffix(".linked")
        os.link(path, linked)
        with self.assertRaises(ContractError):
            self.store.read(path)


if __name__ == "__main__":
    unittest.main()
