"""Exercise parameter evidence merging without real catalogues or native modules."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from native.ngcc import parameter_registry, registry


class ParameterRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pilot = Path(directory.name)
        self.baseline: list[dict] = []
        self.records: list[dict] = []
        self.report = self.pilot / "adapters/parameters/kems/result.json"
        self.report.parent.mkdir(parents=True)
        for target, name, value in (
            (parameter_registry, "PILOT", self.pilot),
            (parameter_registry, "PUBLISHED", self.pilot / "parameter-registry.json"),
            (parameter_registry, "OWNERS", ("kems",)),
            (registry, "PILOT", self.pilot),
            (registry, "REGISTRY", self.pilot / "registry.json"),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_base(self, identity: str = "example-128", kind: str = "kem") -> dict:
        row = {
            "id": identity,
            "family": "Example " + identity,
            "kind": kind,
            "parameter_set": "128",
            "reference_path": identity + "/Reference",
            "archive": "downloads/" + identity + ".zip",
            "archive_sha256": "a" * 64,
            "source_url": "https://example.invalid/" + identity,
            "official_rank": len(self.baseline) + 1,
            "official_title": "Example",
            "tls_name": "ngcc_" + identity.replace("-", "_"),
            "experimental_oid": "2.25." + str(len(self.baseline) + 1),
            "code_point": 0xFE80 + len(self.baseline),
            "oqs_level": 1,
            "claimed_security_bits": 128,
            "claimed_quantum_security_bits": 80,
            "primitive_status": "baseline-not-verified",
        }
        self.baseline.append(row)
        return row

    def add_record(self, base: dict, identity: str, **values: object) -> dict:
        module = self.pilot / "modules" / (identity + ".so")
        module.parent.mkdir(exist_ok=True)
        module.write_bytes(("fixture module " + identity).encode())
        row = {
            "id": identity,
            "base_id": base["id"],
            "parameter_set": identity,
            "reference_path": identity + "/Reference",
            "implementation": "Reference C",
            "build_status": "pass",
            "adaptation_status": "pass",
            "primitive_status": "pass",
            "descriptor_identity": identity,
            "module": module.relative_to(self.pilot).as_posix(),
            "module_sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
            "security_bits": None,
            "quantum_security_bits": None,
            "sizes": {"public_key_bytes": 1024, "ciphertext_bytes": 1024, "signature_bytes_max": 1024},
            "evp_status": "not_run",
            "tls_status": "not_run",
        }
        row.update(values)
        self.records.append(row)
        return row

    def merge(self) -> dict:
        (self.pilot / "registry.json").write_text(json.dumps({"algorithms": self.baseline}), encoding="utf-8")
        self.report.write_text(json.dumps({"parameters": self.records}), encoding="utf-8")
        return parameter_registry.merge()

    def test_original_512_and_fractional_models_survive_without_nist_mapping(self) -> None:
        base = self.add_base()
        strengths = [
            {"model": "MATZOV", "classical_bits": 512.97},
            {"model": "Core-C", "classical_bits": 498.68},
            {"model": "Core-Q", "quantum_bits": 456.47},
        ]
        self.add_record(base, "example-512", security_bits=512, security_strengths=strengths)
        self.add_record(base, "example-unknown")
        rows = {row["id"]: row for row in self.merge()["algorithms"]}
        strong = rows["example-512"]
        self.assertEqual(strong["security_bits"], 512)
        self.assertEqual(strong["claimed_security_bits"], 512)
        self.assertEqual(strong["security_strengths"], strengths)
        self.assertIsNone(strong["quantum_security_bits"])
        for key in ("security_level", "security_level_basis", "claimed_nist_level", "nist_level"):
            self.assertIsNone(strong[key])
        self.assertIsNone(rows["example-unknown"]["security_bits"])
        self.assertIsNone(rows["example-unknown"]["quantum_security_bits"])
        public = next(row for row in registry.algorithms() if row["id"] == "example-512")
        self.assertEqual(public["security_strengths"], strengths)

    def test_twelve_legacy_defaults_are_replaced_once_and_keep_wire_identity(self) -> None:
        aliases = {
            "aigis-enc-plus-i-sha3": "aigis-enc-i-sha3",
            "flit-128-fips202": "flit-flit128-fips202",
            "lore-l1-shake": "lore-lore-l1-shake",
            "mamba-frost-128-shake": "mamba-frost-mamba-frost-128-shake",
            "mamba-viper-128-shake": "mamba-viper-mamba-viper-128",
            "nev-c1-sha3": "nev-nev-c1",
            "nss-hqc-128": "nss-hqc-hqc-128",
            "polarlac-128-shake": "polarlac-polarlac-128",
            "qimen-pike-1-shake": "qimen-pike-ngcc-1-shake",
            "qctm-128": "qctm-qctm128",
            "scloudplus-128-shake": "scloud-scloudplus-128-shake",
            "weaver-128-shake": "weaver-weaverkem-128-shake",
        }
        for legacy_id, identity in aliases.items():
            base = self.add_base(legacy_id)
            self.add_record(base, identity, legacy_id=legacy_id, aliases=[legacy_id], reference_path=base["reference_path"])
        self.merge()
        public = registry.algorithms()
        self.assertEqual(len(public), 12)
        self.assertEqual({row["id"] for row in public}, set(aliases))
        self.assertTrue(set(aliases.values()).isdisjoint(row["id"] for row in public))
        by_id = {row["id"]: row for row in public}
        for base in self.baseline:
            row = by_id[base["id"]]
            self.assertEqual(row["primitive_status"], "pass")
            self.assertEqual(row["aliases"], [base["id"]])
            self.assertEqual(row["security_bits"], 128)
            self.assertEqual(row["quantum_security_bits"], 80)
            for key in ("tls_name", "experimental_oid", "code_point"):
                self.assertEqual(row[key], base[key])

    def test_new_parameters_get_distinct_stable_codepoints_and_oids(self) -> None:
        base = self.add_base()
        for profile in ("128", "512"):
            self.add_record(base, "new-profile-" + profile)
        first = {row["id"]: row for row in self.merge()["algorithms"]}
        self.records.reverse()
        self.add_record(base, "new-profile-256")
        second = {row["id"]: row for row in self.merge()["algorithms"]}
        for key in ("code_point", "experimental_oid", "tls_name"):
            values = [row[key] for row in second.values()] + [base[key]]
            self.assertEqual(len(set(values)), 4)
            for identity, row in first.items():
                self.assertEqual(second[identity][key], row[key])

    def test_expanded_parameters_do_not_enter_legacy_rank_based_runtime(self) -> None:
        base = self.add_base()
        base.update(primitive_status="pass", tls_eligible=True, implementation="Reference C", module="old-runtime.so")
        self.add_record(base, "expanded-512", security_bits=512)
        self.add_record(base, "new-default", legacy_id=base["id"], reference_path=base["reference_path"])
        self.merge()
        self.assertEqual({row["id"] for row in registry.algorithms()}, {base["id"], "expanded-512"})
        self.assertEqual(registry.enabled(), [base])

    def test_module_hash_mismatch_rejects_changed_evidence_without_republishing(self) -> None:
        self.add_record(self.add_base(), "example-512")
        self.merge()
        published = parameter_registry.PUBLISHED.read_bytes()
        (self.pilot / self.records[0]["module"]).write_bytes(b"changed after the evidence was recorded")
        with self.assertRaisesRegex(RuntimeError, "module differs from its evidence"):
            self.merge()
        self.assertEqual(parameter_registry.PUBLISHED.read_bytes(), published)

    def test_native_success_stays_separate_from_tls_field_and_certificate_limits(self) -> None:
        kem = self.add_base("example-kem-128")
        signature = self.add_base("example-signature-128", "signature")
        cases = (
            (kem, "kem-field-boundary", {"public_key_bytes": 65525, "ciphertext_bytes": 65527}, True),
            (kem, "kem-keyshare-key-overhead", {"public_key_bytes": 65526, "ciphertext_bytes": 1024}, False),
            (kem, "kem-keyshare-ciphertext-overhead", {"public_key_bytes": 1024, "ciphertext_bytes": 65528}, False),
            (kem, "kem-large-key", {"public_key_bytes": 65536, "ciphertext_bytes": 1024}, False),
            (kem, "kem-large-ciphertext", {"public_key_bytes": 1024, "ciphertext_bytes": 65536}, False),
            (signature, "sig-field-boundary", {"public_key_bytes": 4 * 1024 * 1024, "signature_bytes_max": 65535}, True),
            (signature, "sig-large-signature", {"public_key_bytes": 1024, "signature_bytes_max": 65536}, False),
            (signature, "sig-large-certificate", {"public_key_bytes": 4 * 1024 * 1024 + 1, "signature_bytes_max": 1024}, False),
        )
        for base, identity, sizes, _ in cases:
            self.add_record(base, identity, sizes=sizes)
        rows = {row["id"]: row for row in self.merge()["algorithms"]}
        for _, identity, _, eligible in cases:
            with self.subTest(parameter=identity):
                row = rows[identity]
                self.assertTrue(row["native_available"])
                self.assertEqual(row["build_status"], "pass")
                self.assertEqual(row["primitive_status"], "pass")
                self.assertEqual(row["tls_eligible"], eligible)
                self.assertEqual(row["evp_status"], "not_run")
                self.assertEqual(row["tls_status"], "not_run")
                if not eligible:
                    self.assertTrue(row["blocked_reason"])

    def test_diagnostic_failures_remain_retryable_but_never_bypass_wire_limits(self) -> None:
        base = self.add_base()
        for status in ("fail", "timeout", "blocked"):
            self.add_record(base, "retry-" + status, primitive_status=status)
        self.add_record(base, "retry-too-large", primitive_status="fail", sizes={"ciphertext_bytes": 65536})
        rows = {row["id"]: row for row in self.merge()["algorithms"]}
        for status in ("fail", "timeout", "blocked"):
            row = rows["retry-" + status]
            self.assertTrue(row["native_available"])
            self.assertTrue(row["allow_unverified_runtime"])
            self.assertTrue(row["tls_eligible"])
            self.assertEqual(row["primitive_status"], status)
            self.assertTrue(row["runtime_issue"])
            self.assertEqual(row["evp_status"], "not_run")
            self.assertEqual(row["tls_status"], "not_run")
        self.assertFalse(rows["retry-too-large"]["tls_eligible"])


if __name__ == "__main__":
    unittest.main()
