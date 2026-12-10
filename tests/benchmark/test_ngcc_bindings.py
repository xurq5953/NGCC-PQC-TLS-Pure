"""Wire evidence and network presets for registered NGCC bindings."""

from __future__ import annotations

import re
import unittest
from unittest.mock import patch

from benchmark import catalog
from benchmark.types import parse_draft
from native.platform_support import ROOT
from profiles.tls.benchmark_gateway import _certificate_verify_matches
from tests.benchmark.test_f02_core import draft
from tools.contracts.errors import ContractError


class NGCCBindingTests(unittest.TestCase):
    def test_network_helper_budget_covers_retries_for_each_trial_lease(self) -> None:
        from benchmark.engine import MAX_CONSECUTIVE_FAILURES
        from benchmark.menu import options

        limits = options()["limits"]
        source = (ROOT / "scripts/network_lab/helper.sh").read_text()
        budget = int(re.search(r"readonly MAX_CALLS=(\d+)", source)[1])
        repetitions = limits["repetitions"]
        self.assertLessEqual(repetitions + max(MAX_CONSECUTIVE_FAILURES, repetitions), budget)

    def test_private_certificate_verify_trace_uses_exact_wire_code(self) -> None:
        self.assertTrue(_certificate_verify_matches("UNKNOWN (0xfe82)", "ngcc_bit_128_shake", 0xFE82))
        self.assertTrue(_certificate_verify_matches("UNKNOWN (65154)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("UNKNOWN (0xfe83)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("ngcc_bit_128_shake (0xfe83)", "ngcc_bit_128_shake", 0xFE82))
        self.assertFalse(_certificate_verify_matches("ngcc_bit_128_shake", "ngcc_bit_128_shake", 0xFE82))
        self.assertTrue(_certificate_verify_matches("ecdsa_secp256r1_sha256 (0x0403)", "ecdsa_secp256r1_sha256"))
        self.assertFalse(_certificate_verify_matches("other_ecdsa_secp256r1_sha256", "ecdsa_secp256r1_sha256"))

    def test_ngcc_and_reference_preserve_all_measured_network_presets(self) -> None:
        binding = {
            "id": "bench-ref-s0-k2-v1",
            "key_establishment_id": "ke-ngcc-test",
            "tls_authentication_id": "auth-classic-ecdsa-p256",
            "tls_mode": "hybrid",
            "tls_backend_id": "oqs-reference",
            "classical_group": "x25519",
            "available": True,
            "profile": {},
        }
        current = {
            "bindings": [binding],
            "network_profiles": [{"id": name, "available": True, "topology": "namespaces-v1"} for name in ("local", "delay20", "limited")],
        }
        with patch("profiles.tls.reference_bindings.trial_inventory", return_value=([{"id": binding["tls_authentication_id"]}], [{"id": "ke-ngcc-test"}])):
            for preset in ("local", "delay20", "limited"):
                selection = parse_draft({**draft(), "key_establishment_ids": ["ke-ngcc-test"], "network_profile_ids": [preset]})
                self.assertEqual(catalog.expand(selection, current)[0]["network_profile"], {"id": preset, "available": True, "topology": "namespaces-v1"})
            current["network_profiles"][1]["available"] = False
            with self.assertRaises(ContractError):
                catalog.expand(parse_draft({**draft(), "key_establishment_ids": ["ke-ngcc-test"], "network_profile_ids": ["delay20"]}), current)


if __name__ == "__main__":
    unittest.main()
