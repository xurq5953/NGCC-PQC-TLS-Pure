"""Regressions for archive identity and evidence binding at the NGCC boundary."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from native.ngcc import catalog_registry, manage
from native.ngcc.build_native import manifest
from native.ngcc.registry import algorithms
from native.ngcc.test_tls import public_trace
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate


class PipelineTests(unittest.TestCase):
    def test_long_tls_names_fit_x509_decoder_without_changing_existing_oid(self) -> None:
        identity = "ops-digital-signature-algorithm-reference-iccs"
        name, oid = catalog_registry.tls_identifiers(identity)
        self.assertLess(len(name.encode()), 40)
        self.assertEqual(oid, "2.25.280050856047542936736878447307821755521")
        self.assertEqual(catalog_registry.tls_identifiers("bit-128-shake")[0], "ngcc_bit_128_shake")
        self.assertNotEqual(name, catalog_registry.tls_identifiers(identity + "-next")[0])

    def test_aigis_functional_adaptation_keeps_known_issues_without_excluding_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pilot = Path(directory)
            catalogue = [
                {"kind": kind, "official_rank": rank, "family": f"Example-{kind}-{rank}", "archive": f"downloads/{kind}-{rank}.zip", "archive_sha256": "1" * 64}
                for kind, count in (("signature", 34), ("kem", 41))
                for rank in range(1, count + 1)
            ]
            for index, family, adapter in ((0, "Aigis-Sig+", "aigis_reference_sig"), (34, "Aigis-Enc+", "aigis_reference_kem")):
                catalogue[index]["family"] = family
                output = pilot / "adapters" / adapter
                output.mkdir(parents=True)
                module = output / "module.so"
                module.write_bytes(b"verified functional adapter")
                row = {
                    "archive": catalogue[index]["archive"],
                    "id": adapter,
                    "implementation": "Reference C",
                    "build_status": "pass",
                    "primitive_status": "pass",
                    "module": str(module.relative_to(pilot)),
                    "module_sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
                    "claimed_security_bits": 128,
                    "security_claim_evidence": {"scope": "official parameter claim"},
                    "upstream_known_issues": ["original implementation defects retained"],
                    "primitive_validation_scope": "functional adaptation",
                }
                (output / "result.json").write_text(json.dumps([row]))
            (pilot / "full-catalogue.json").write_text(json.dumps({"algorithms": catalogue}))
            (pilot / "security-claims.json").write_text(json.dumps({"algorithms": {}}))
            with patch.object(catalog_registry, "PILOT", pilot), patch.object(catalog_registry, "REGISTRY", pilot / "registry.json"):
                rows = catalog_registry.collect()["algorithms"]
            for index in (0, 34):
                self.assertTrue(rows[index]["tls_eligible"])
                self.assertIsNone(rows[index]["blocked_code"])
                self.assertEqual(rows[index]["primitive_validation_scope"], "functional adaptation")
                self.assertTrue(rows[index]["upstream_known_issues"])

    def test_public_tls_trace_removes_session_secrets(self) -> None:
        trace = "CertificateVerify: UNKNOWN (0xfe82)\n    Resumption PSK: aabbcc\n    Master-Key: ddeeff\n"
        exported = public_trace(trace)
        self.assertNotIn("aabbcc", exported)
        self.assertNotIn("ddeeff", exported)
        self.assertIn("CertificateVerify: UNKNOWN (0xfe82)", exported)

    def test_official_archive_digest_is_not_disguised_as_git(self) -> None:
        row = next(row for row in algorithms() if row["kind"] == "signature" and row["primitive_status"] == "pass")
        declaration = manifest(row)
        validate("algorithm_manifest", declaration)
        self.assertEqual(declaration["source_commit"], row["archive_sha256"])
        self.assertEqual(len(declaration["source_commit"]), 64)
        with self.assertRaises(ContractError):
            validate("algorithm_manifest", {**declaration, "source_commit": "g" * 64})

    def test_collect_rejects_module_changed_after_primitive_test(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pilot = Path(directory)
            owner = pilot / "adapters/signatures"
            owner.mkdir(parents=True)
            (pilot / "module.so").write_bytes(b"changed module")
            row = {"archive": "downloads/example.zip", "id": "example", "implementation": "Reference", "primitive_status": "pass", "module": "module.so", "module_sha256": "0" * 64}
            (owner / "result.json").write_text(json.dumps([row]))
            catalogue = [
                {"kind": kind, "official_rank": rank, "family": f"Example-{kind}-{rank}", "archive": f"downloads/{kind}-{rank}.zip", "archive_sha256": "1" * 64}
                for kind, count in (("signature", 34), ("kem", 41))
                for rank in range(1, count + 1)
            ]
            catalogue[0]["archive"] = row["archive"]
            (pilot / "full-catalogue.json").write_text(json.dumps({"algorithms": catalogue}))
            (pilot / "security-claims.json").write_text(json.dumps({"algorithms": {}}))
            with patch.object(catalog_registry, "PILOT", pilot), patch.object(catalog_registry, "REGISTRY", pilot / "registry.json"):
                with self.assertRaisesRegex(RuntimeError, "Primitive evidence module mismatch"):
                    manage.collect()
            self.assertFalse((pilot / "registry.json").exists())


if __name__ == "__main__":
    unittest.main()
