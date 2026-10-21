"""Small F02 contract/data/envelope/confirmation tests; no product fault API."""

from __future__ import annotations

import base64
import copy
import hashlib
import os
import struct
import tempfile
import unittest
from pathlib import Path
from uuid import UUID, uuid4

from benchmark import dataset, encoding
from benchmark.native import compute_ns
from benchmark.receiver import validate_ack, verify_packet
from benchmark.store import Store
from benchmark.types import parse_draft
from tools.contracts.errors import ContractError

SIGNATURE = {"algorithm_id": "ml-dsa", "parameter_set_id": "65", "implementation_id": "liboqs-auto"}


def draft() -> dict:
    return {
        "spec_version": "bench-1",
        "dataset": {"source": "auto", "dataset_id": None},
        "message_signatures": [dict(SIGNATURE)],
        "key_establishment_ids": ["ke-x25519-mlkem768"],
        "tls_authentication_ids": ["auth-ecdsa-p256"],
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
            accepted = store.submit("owner1", request_id, selection, [{"signature": SIGNATURE}], {})
            self.assertEqual(store.submit("owner1", request_id, selection, [], {}), accepted)
            self.assertEqual(store.list_datasets("owner1")["total"], 1)
            store.path("active.json").unlink()
            self.assertEqual(store.previous_submission("owner1", request_id, selection), accepted)
            self.assertTrue(store.path("active.json").exists())
            with self.assertRaises(ContractError) as busy:
                store.submit("owner2", str(uuid4()), selection, [{"signature": SIGNATURE}], {})
            self.assertEqual(busy.exception.code, "EXPERIMENT_BUSY")
            with self.assertRaises(ContractError) as conflict:
                store.previous_submission("owner1", request_id, parse_draft({**draft(), "repetitions": 1}))
            self.assertEqual(conflict.exception.code, "IDEMPOTENCY_CONFLICT")
            self.assertEqual(store.list_datasets("owner2")["total"], 0)

    def test_strict_draft_and_repetition_limits(self) -> None:
        self.assertEqual(parse_draft(draft()).repetitions, 5)
        for key in ("warmup", "fault", "test_mode", "custom_network", "count", "message_size", "arbitrary_url"):
            with self.subTest(key=key), self.assertRaises(ContractError):
                parse_draft({**draft(), key: 0})
        for count in (True, 0, 101, 1.5):
            with self.subTest(count=count), self.assertRaises(ContractError):
                parse_draft({**draft(), "repetitions": count})
        with self.assertRaises(ContractError):
            parse_draft({**draft(), "dataset": {"source": "auto", "dataset_id": str(uuid4())}})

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
        expected = b"NGCC-BENCH-1\0" + UUID(group_id).bytes + UUID(case_id).bytes + struct.pack(">II", 2, 9) + bytes.fromhex("ab" * 32) + bytes.fromhex("cd" * 32) + struct.pack(">I", 5) + raw
        self.assertEqual(payload, expected)
        self.assertEqual(encoding.decode(payload)["raw_payload"], raw)
        with self.assertRaises(ContractError):
            encoding.decode(payload + b"trailing")
        self.assertNotEqual(payload, encoding.encode(group_id, case_id, 3, 9, "ab" * 32, "cd" * 32, raw))

    def packet(self) -> tuple[dict, dict]:
        group_id, case_id, request_id = str(uuid4()), str(uuid4()), str(uuid4())
        items = dataset.generate(9)[1]
        context = {
            "group_id": group_id,
            "case_id": case_id,
            "request_id": request_id,
            "repeat_index": 1,
            "repetitions": 5,
            "dataset_digest": dataset.content_digest(items),
            "config_digest": "ca" * 32,
            "payload_digests": [hashlib.sha256(raw).hexdigest() for raw in items],
            "tls_profile_id": "bench-ecdsa-x25519",
        }
        rows = [
            {
                "item_index": index,
                "payload_b64": base64.b64encode(encoding.encode(group_id, case_id, 1, index, context["dataset_digest"], context["config_digest"], raw)).decode(),
                "signature_b64": "YWJj",
            }
            for index, raw in enumerate(items, 1)
        ]
        return {key: context[key] for key in ("group_id", "case_id", "request_id", "repeat_index")} | {"records": rows}, context

    def test_complete_confirmation_and_bad_signature(self) -> None:
        packet, context = self.packet()
        response = verify_packet(packet, context, context["tls_profile_id"], lambda messages, signatures: ([True] * 100, "1200", None))
        self.assertTrue(validate_ack(packet, response)["success"])
        bad = verify_packet(packet, context, context["tls_profile_id"], lambda messages, signatures: ([False, *([True] * 99)], "1300", None))
        summary = validate_ack(packet, bad)
        self.assertFalse(summary["success"])
        self.assertEqual(summary["confirmed_count"], 99)

    def test_missing_duplicate_and_changed_identity_never_confirm(self) -> None:
        packet, context = self.packet()
        response = verify_packet(packet, context, context["tls_profile_id"], lambda messages, signatures: ([True] * 100, "1200", None))
        for alteration in ("missing", "duplicate", "identity", "payload", "boolean"):
            changed = copy.deepcopy(response)
            if alteration == "missing":
                changed["items"].pop()
            elif alteration == "duplicate":
                changed["items"][0] = dict(changed["items"][1])
            elif alteration == "identity":
                changed["request_id"] = str(uuid4())
            elif alteration == "boolean":
                changed["items"][0]["confirmed"] = 1
            else:
                changed["items"][0]["payload_digest"] = "ff" * 32
            with self.subTest(alteration=alteration), self.assertRaises(ContractError):
                validate_ack(packet, changed)
        changed = copy.deepcopy(packet)
        changed["repeat_index"] = 2
        with self.assertRaises(ContractError):
            verify_packet(changed, context, context["tls_profile_id"], lambda messages, signatures: ([True] * 100, "1200", None))
        changed = copy.deepcopy(packet)
        changed["records"][0] = dict(changed["records"][1])
        with self.assertRaises(ContractError):
            verify_packet(changed, context, context["tls_profile_id"], lambda messages, signatures: ([True] * 100, "1200", None))

    def test_compute_timing_uses_integer_text_without_wall_clock_estimates(self) -> None:
        value = (1 << 53) + 1
        self.assertEqual(compute_ns({"items": [{"sign_compute_ns": value, "timing_reasons": {"sign_compute_ns": None}}]}, "sign_compute_ns"), (str(value), None))
        self.assertEqual(compute_ns({"items": [{"sign_compute_ns": None, "timing_reasons": {"sign_compute_ns": "NOT_MEASURED"}}], "native_wall_ms": 1}, "sign_compute_ns"), (None, "NOT_MEASURED"))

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
