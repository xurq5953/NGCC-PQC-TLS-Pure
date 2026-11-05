"""Evidence gating and explicit environment selection for NGCC extensions."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark import catalog
from benchmark.types import parse_draft
from profiles.tls import ngcc
from profiles.tls.benchmark_gateway import _certificate_verify_matches
from tests.benchmark.test_f02_core import SIGNATURE, draft
from tools.contracts.errors import ContractError
from tools.transport.curl import _safe_environment


class NGCCBindingTests(unittest.TestCase):
    def test_network_helper_budget_covers_every_valid_retry_matrix(self) -> None:
        from benchmark.engine import MAX_CONSECUTIVE_FAILURES
        from benchmark.menu import options

        limits = options()["limits"]
        source = (ngcc.native.ROOT / "scripts/network_lab/helper.sh").read_text()
        budget = int(re.search(r"readonly MAX_CALLS=(\d+)", source)[1])
        for cases in range(1, limits["cases"] + 1):
            for repetitions in range(1, limits["repetitions"] + 1):
                if cases * repetitions <= limits["repeats"]:
                    self.assertLessEqual(cases * (repetitions + max(MAX_CONSECUTIVE_FAILURES, repetitions)), budget)

    def test_private_certificate_verify_trace_uses_exact_wire_code(self) -> None:
        self.assertTrue(_certificate_verify_matches("UNKNOWN (0xfe82)", "ngcc_bit_128_shake", 0xFE82))
        self.assertTrue(_certificate_verify_matches("UNKNOWN (65154)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("UNKNOWN (0xfe83)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("ngcc_bit_128_shake (0xfe83)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("ngcc_bit_128_shake", "ngcc_bit_128_shake", 0xFE82))
        self.assertTrue(_certificate_verify_matches("ecdsa_secp256r1_sha256 (0x0403)", "ecdsa_secp256r1_sha256"))
        self.assertFalse(_certificate_verify_matches("other_ecdsa_secp256r1_sha256", "ecdsa_secp256r1_sha256"))

    def test_evidence_enables_only_exact_passed_combination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "reports").mkdir()
            (root / "build-report.json").write_text("{}")
            kem = {"id": "test-kem", "kind": "kem", "tls_name": "ngcc_testkem", "code_point": 65090, "official_rank": 2}
            sig = {"id": "test-sig", "kind": "signature", "tls_name": "ngcc_testsig", "code_point": 65155, "official_rank": 3}
            passed = {
                "kem_id": kem["id"],
                "signature_id": sig["id"],
                "status": "pass",
                "actual_group": kem["tls_name"],
                "certificate_verify_code_point": sig["code_point"],
                "ca_hostname_verified": True,
                "curl_application_data": True,
                "session_resumption": False,
                "early_data": False,
            }
            report = {"evp": [{"id": kem["id"], "status": "pass"}, {"id": sig["id"], "status": "pass"}], "tls": [passed, {**passed, "signature_id": None, "status": "fail"}]}
            path = root / "reports/tls-integration.json"
            path.write_text(json.dumps(report))
            with (
                patch.object(ngcc.native, "PILOT", root),
                patch.object(ngcc.native, "RUNTIME", root),
                patch.object(ngcc.native, "enabled", return_value=[kem, sig]),
                patch.object(ngcc, "runtime_facts"),
            ):
                rows = ngcc.bindings()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["id"], "bench-ngcc-s3-k2")
                self.assertEqual(rows[0]["port"], 26035)
                report["tls"][0]["ca_hostname_verified"] = False
                path.write_text(json.dumps(report))
                self.assertEqual(ngcc.bindings(), [])

    def test_stale_artifact_inventory_cannot_create_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "reports").mkdir()
            (root / "reports/tls-integration.json").write_text("{}")
            (root / "build-report.json").write_text("{}")
            with patch.object(ngcc.native, "PILOT", root), patch.object(ngcc.native, "RUNTIME", root), patch.object(ngcc, "runtime_facts", side_effect=ContractError("SOURCE_UNVERIFIED", "changed")):
                self.assertEqual(ngcc.bindings(), [])

    def test_ngcc_and_reference_preserve_all_measured_network_presets(self) -> None:
        binding = {"id": "bench-ngcc-s0-k2", "key_establishment_id": "ke-ngcc-test", "tls_authentication_id": "auth-ecdsa-p256", "ngcc": True, "available": True, "profile": {}}
        current = {
            "signatures": [{"selection": SIGNATURE, "capability": {"available": True}}],
            "bindings": [binding],
            "network_profiles": [{"id": name, "available": True, "topology": "namespaces-v1"} for name in ("local", "delay20", "limited")],
        }
        with patch("benchmark.types.tls_choices", return_value=(("ke-ngcc-test",), ("auth-ecdsa-p256",))):
            for preset in ("local", "delay20", "limited"):
                selection = parse_draft({**draft(), "key_establishment_ids": ["ke-ngcc-test"], "network_profile_ids": [preset]})
                self.assertEqual(catalog.expand(selection, current)[0]["network_profile"], {"id": preset, "available": True, "topology": "namespaces-v1"})
            current["network_profiles"][1]["available"] = False
            with self.assertRaises(ContractError):
                catalog.expand(parse_draft({**draft(), "key_establishment_ids": ["ke-ngcc-test"], "network_profile_ids": ["delay20"]}), current)

    def test_extended_environment_is_explicit_and_does_not_recurse(self) -> None:
        baseline = _safe_environment()
        extended = _safe_environment(ngcc=True)
        self.assertIn("crypto/install", baseline["OPENSSL_CONF"])
        self.assertIn("ngcc", extended["OPENSSL_CONF"])
        self.assertNotEqual(baseline["OPENSSL_MODULES"], extended["OPENSSL_MODULES"])
        self.assertNotIn("LD_LIBRARY_PATH", baseline)

    def test_ecdsa_ca_scheme_is_not_duplicated_for_ecdsa_leaf(self) -> None:
        from profiles.tls import benchmark_gateway

        self.assertEqual(benchmark_gateway._signature_algorithms("ecdsa_secp256r1_sha256"), "ecdsa_secp256r1_sha256")
        self.assertEqual(benchmark_gateway._signature_algorithms("ngcc_test"), "ngcc_test:ecdsa_secp256r1_sha256")

    def test_excluded_algorithm_with_null_descriptor_has_a_label(self) -> None:
        with patch.object(ngcc.native, "algorithms", return_value=[{"id": "excluded", "family": "Example", "kind": "kem", "descriptor_identity": None}]):
            self.assertEqual(ngcc.labels("kem"), {"ke-ngcc-excluded": "Example · excluded"})


if __name__ == "__main__":
    unittest.main()
