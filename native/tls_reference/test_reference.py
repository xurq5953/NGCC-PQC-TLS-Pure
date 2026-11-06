import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from profiles.tls.backends import reference
from profiles.tls.backends.provider import NATIVE_POLICY, PROOF_REPORTS, selected_prefix
from profiles.tls.backends.reference import hybrid_choices, require_pqc_chain, resolve_group


class ReferencePolicyTests(unittest.TestCase):
    def test_native_runtime_requires_current_qualified_reports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / "tls-reference"
            native = original.with_name("tls-reference-native")
            native.mkdir()
            reports = {}
            for name in PROOF_REPORTS:
                (native / name).write_bytes(b"{}")
                reports[name] = hashlib.sha256(b"{}").hexdigest()
            proof = {"backend_id": "oqs-reference", "pqc_implementation_policy": NATIVE_POLICY, "verified_pairs": [{}], "reports": reports}
            validation = native / "validation-report.json"
            validation.write_text(json.dumps(proof))
            self.assertEqual(selected_prefix(original, "oqs-reference"), original / "install")
            proof["qualified"] = True
            validation.write_text(json.dumps(proof))
            self.assertEqual(selected_prefix(original, "oqs-reference"), native / "install")
            (native / "transport-build-report.json").write_bytes(b"changed")
            self.assertEqual(selected_prefix(original, "oqs-reference"), original / "install")

    def test_reused_certificate_requires_verification_with_current_provider(self) -> None:
        from native.tls_reference.handshake import certificate

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "old" / "testsig"
            source.mkdir(parents=True)
            for name in ("ca.pem", "leaf.pem", "leaf.key"):
                (source / name).write_bytes(b"invalid fixture")
            with patch("native.tls_reference.handshake.run", side_effect=RuntimeError("current provider rejected fixture")) as verify:
                with self.assertRaisesRegex(RuntimeError, "current provider rejected"):
                    certificate({"tls_name": "testsig"}, root / "new", root / "old")
            self.assertEqual(verify.call_args.args[0][0], "verify")

    def test_rfc10024_wire_groups(self) -> None:
        self.assertEqual(resolve_group("ke-nist-mlkem768", "hybrid", "x25519"), "X25519MLKEM768")
        self.assertEqual(resolve_group("ke-nist-mlkem768", "hybrid", "p256"), "SecP256r1MLKEM768")
        self.assertEqual(resolve_group("ke-nist-mlkem1024", "hybrid", "p384"), "SecP384r1MLKEM1024")

    def test_no_invented_hybrid(self) -> None:
        for kem, classical in (("ke-nist-hqc128", "x25519"), ("ke-nist-mlkem512", "p256"), ("ke-nist-mlkem768", "p384")):
            with self.assertRaises(ValueError):
                resolve_group(kem, "hybrid", classical)

    def test_pure_mode_requires_no_classical_group(self) -> None:
        self.assertEqual(resolve_group("ke-nist-mlkem768", "pure_pqc", None), "mlkem768")
        with self.assertRaises(ValueError):
            resolve_group("ke-nist-mlkem768", "pure_pqc", "x25519")

    def test_classical_ca_is_not_pure_pqc(self) -> None:
        with self.assertRaises(ValueError):
            require_pqc_chain("pure_pqc", True, False)
        require_pqc_chain("pure_pqc", True, True)
        require_pqc_chain("hybrid", False, False)

    def test_security_claims_are_separate(self) -> None:
        choice = hybrid_choices("ke-nist-mlkem768")[0]
        self.assertEqual(choice["pqc_security_level"], 3)
        self.assertEqual(choice["classical_security_bits"], 128)

    def test_runtime_rejects_stale_tls_verification(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            for name in ("build-report.json", "provider-build-report.json", "transport-build-report.json"):
                (runtime / name).write_text(json.dumps({"pqc_implementation_policy": "official-reference-c-only", "artifacts": {}}))
            for name in ("handshake-report.json", "application-report.json"):
                (runtime / name).write_text("{}")
            links = {name: hashlib.sha256((runtime / name).read_bytes()).hexdigest() for name in ("provider-build-report.json", "handshake-report.json", "application-report.json")}
            (runtime / "validation-report.json").write_text(json.dumps({"reports": links}))
            with patch.object(reference, "ROOT", root), patch.object(reference, "prefix", return_value=runtime / "install"):
                self.assertIn("validation-report.json", reference.runtime_facts()["reports"])
                (runtime / "provider-build-report.json").write_text(json.dumps({"pqc_implementation_policy": "official-reference-c-only", "artifacts": {}, "changed": True}))
                with self.assertRaisesRegex(ValueError, "验证记录"):
                    reference.runtime_facts()


if __name__ == "__main__":
    unittest.main()
