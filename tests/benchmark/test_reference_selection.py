"""Reference policy and independent TLS selection regressions."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.business.pqc.benchmark_api.service import public_view
from benchmark import menu, reference_catalog
from benchmark.types import parse_draft
from native.nist.catalog import algorithms as nist_algorithms
from profiles.tls import benchmark_gateway, reference_materials
from profiles.tls.inspection import inspection
from tools.contracts.boundary import normalize_control
from tools.contracts.errors import ContractError


def draft(**changes) -> dict:
    return {
        "spec_version": "bench-3",
        "dataset": {"source": "auto", "dataset_id": None},
        "key_establishment_ids": ["ke-nist-mlkem768"],
        "tls_authentication_ids": ["auth-nist-mldsa65"],
        "network_profile_ids": ["local"],
        "repetitions": 1,
        "tls_mode": "hybrid",
        "tls_backend_id": "oqs-reference",
        "classical_group": "x25519",
        "security_level": 3,
        **changes,
    }


class ReferenceSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        rows = nist_algorithms()
        patcher = patch("benchmark.reference_catalog.tls_proof", return_value={"tls_available_ids": [row["id"] for row in rows], "algorithms": rows})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_standard_hybrid_and_pure_use_same_independent_selections(self) -> None:
        hybrid = menu.plan(parse_draft(draft()))[0]
        pure = menu.plan(parse_draft(draft(tls_mode="pure_pqc", classical_group=None)))[0]
        self.assertEqual(hybrid["key_establishment_id"], pure["key_establishment_id"])
        self.assertNotEqual(hybrid["tls_profile_id"], pure["tls_profile_id"])

    def test_invalid_hybrid_strength_and_classical_pure_auth_are_rejected(self) -> None:
        for changes in (
            {"key_establishment_ids": ["ke-nist-mlkem512"]},
            {"security_level": 5},
            {"tls_mode": "pure_pqc", "classical_group": None, "tls_authentication_ids": ["auth-classic-ecdsa-p256"]},
            {"tls_authentication_ids": ["auth-classic-sm2"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                menu.plan(parse_draft(draft(**changes)))

    def test_menu_is_static_and_keeps_unavailable_algorithms(self) -> None:
        with patch("subprocess.run", side_effect=AssertionError("menu must not execute programs")):
            value = menu.options()
        sm2 = next(row for row in value["signatures"] if row["family"] == "SM2")
        self.assertFalse(sm2["available"])
        self.assertIn("8998", sm2["reason"])
        self.assertTrue({"ML-DSA", "SLH-DSA", "Falcon"} <= {row["family"] for row in value["signatures"]})
        self.assertEqual(len([row for row in value["key_establishments"] if row["family"] == "HQC"]), 3)

    def test_primitive_success_cannot_enable_unverified_tls(self) -> None:
        with patch("benchmark.reference_catalog.tls_proof", return_value={}):
            row = next(row for row in reference_catalog.choices("signature") if row["id"] == "auth-nist-mldsa65")
        self.assertFalse(row["available"])
        self.assertIn("TLS 验证", row["reason"])

    def test_ngcc_unclassified_claim_uses_conservative_strength_mapping(self) -> None:
        source = next(row for row in reference_catalog.ngcc.algorithms() if row["family"] == "BiT")
        with patch("benchmark.reference_catalog.ngcc.algorithms", return_value=[{**source, "claimed_nist_level": None}]):
            bit = next(row for row in reference_catalog.algorithms() if row["family"] == "BiT")
        self.assertIsNone(bit["claimed_nist_level"])
        self.assertEqual(bit["security_level"], 1)
        self.assertEqual(bit["claimed_security_bits"], 128)

    def test_reference_evidence_paths_cross_http_boundary(self) -> None:
        value = {"runtime": {"artifacts": {".runtime/tls-reference/libssl.so.3": "a" * 64}, "reports": {"build-report.json": "b" * 64}}}
        public = public_view(value)
        self.assertEqual(normalize_control(200, {"code": "0000", "msg": "ok", "data": public}), public)
        self.assertIsInstance(public["runtime"]["reports"], list)

    def test_startup_inventory_snapshot_is_reused_but_not_retained_between_operations(self) -> None:
        rows = nist_algorithms()
        evidence = {"tls_available_ids": [row["id"] for row in rows], "algorithms": rows}
        with patch.object(benchmark_gateway, "reference_active", return_value=True), patch.object(reference_catalog, "tls_proof", return_value=evidence) as proof:
            with inspection():
                first = benchmark_gateway.registry()
                first.clear()
                self.assertTrue(benchmark_gateway.registry())
                reference_catalog.algorithms()
                self.assertEqual(proof.call_count, 1)
            with inspection():
                benchmark_gateway.registry()
                self.assertEqual(proof.call_count, 2)

    def test_startup_defers_existing_certificates_but_explicit_validation_still_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            materials = Path(directory)
            identity = "auth-nist-mldsa65"
            cert, key, ca, ca_key = [materials / (identity + suffix) for suffix in (".pem", ".key.pem", ".ca.pem", ".ca.key.pem")]
            for path in (cert, key, ca, ca_key):
                path.write_bytes(b"test material")
            with (
                patch.object(reference_materials, "MATERIALS", materials),
                patch("benchmark.store.Store", return_value=Mock()),
                patch("profiles.tls.reference_bindings.bindings", return_value=[{"tls_authentication_id": identity}]),
                patch.object(reference_materials, "paths", return_value=(cert, key)),
                patch.object(reference_materials, "ca_file", return_value=ca),
                patch.object(reference_materials.base, "_private_file") as private_file,
                patch.object(reference_materials, "certificate_metadata", side_effect=ContractError("PROFILE_UNVERIFIED", "Invalid certificate")) as verify,
                patch.object(reference_materials, "command", side_effect=AssertionError("Startup must not run crypto for existing materials")),
            ):
                self.assertEqual(reference_materials.prepare(validate_existing=False), {identity: {"status": "prepared"}})
                verify.assert_not_called()
                self.assertEqual(private_file.call_count, 4)
                with self.assertRaises(ContractError):
                    reference_materials.prepare()
                verify.assert_called_once_with(identity)
                ca_key.unlink()
                with self.assertRaisesRegex(ContractError, "Incomplete"):
                    reference_materials.prepare(validate_existing=False)


if __name__ == "__main__":
    unittest.main()
