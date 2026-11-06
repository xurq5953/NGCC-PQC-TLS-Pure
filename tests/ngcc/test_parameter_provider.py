"""Run the locked OQS generator in isolation to check provider strength metadata."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from native.tls_reference import provider


class ParameterProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="ngcc-provider-strength-test-")
        self.addCleanup(directory.cleanup)
        stage = Path(directory.name)
        self.source = stage / "oqs-provider"
        self.oqs = stage / "liboqs"
        self.source.mkdir()
        lock = json.loads((provider.ROOT / ".plan/environment.lock.json").read_text(encoding="utf-8"))
        dependency = next(row for row in lock["dependencies"] if row["id"] == "oqs-provider")
        archive = provider.RUNTIME / "oqs-provider-source.tar"
        if archive.is_file():
            contents = archive.read_bytes()
        else:
            contents = subprocess.run(
                ["git", "-c", "core.autocrlf=false", "-C", str(provider.ROOT / dependency["source_directory"]), "archive", "--format=tar", dependency["commit"]],
                check=True,
                capture_output=True,
                timeout=30,
            ).stdout
        self.assertEqual(hashlib.sha256(contents).hexdigest(), dependency["source_archive_sha256"])
        with tarfile.open(fileobj=io.BytesIO(contents)) as package:
            package.extractall(self.source, filter="data")
        for kind in ("kem", "sig"):
            (self.oqs / "docs/algorithms" / kind).mkdir(parents=True)
        # The locked upstream OID-table generator unconditionally indexes Kyber's
        # datasheet, including when this test selects no Kyber algorithms.
        (self.oqs / "docs/algorithms/kem/kyber.yml").write_text(
            yaml.safe_dump({"name": "Kyber", "spec-version": "fixture", "nist-round": 3, "parameter-sets": []}),
            encoding="utf-8",
        )

    def row(self, kind: str, bits: int, index: int, *, nist_level: int | None = None) -> dict:
        name = f"ngcc_test_{kind}_{bits}"
        row = {
            "id": name,
            "kind": kind,
            "family": "Example NGCC",
            "parameter_set": str(bits),
            "tls_name": name,
            "archive_sha256": "b" * 64,
            "oqs_level": 1,
            "security_bits": bits,
            "experimental_oid": "2.25." + str(1000 + index),
            "code_point": 0xFE80 + index,
        }
        if nist_level is not None:
            parameter = {1: "512", 3: "768", 5: "1024"} if kind == "kem" else {2: "44", 3: "65", 5: "87"}
            name = ("mlkem" if kind == "kem" else "mldsa") + parameter[nist_level]
            row.update(
                id=name,
                canonical_id=("ke-nist-" if kind == "kem" else "auth-nist-") + name,
                family="ML-KEM" if kind == "kem" else "ML-DSA",
                parameter_set=parameter[nist_level],
                tls_name=name,
                oqs_level=nist_level,
                code_point=(0x0200 if kind == "kem" else 0x0904) + (nist_level - 1) // 2,
            )
        return row

    def generate(self, rows: list[dict]) -> None:
        isolated_runtime = self.source.parent / "runtime"

        def run_generator(command: list[str], label: str, *, cwd: Path, env: dict, runtime: Path) -> None:
            self.assertEqual(label, "provider-generate")
            self.assertEqual(command, [sys.executable, "oqs-template/generate.py"])
            self.assertEqual(cwd, self.source)
            self.assertEqual(runtime, isolated_runtime)
            self.assertEqual(env["LIBOQS_SRC_DIR"], str(self.oqs))
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])

        with patch.object(provider.bridge, "run", side_effect=run_generator) as run:
            provider.configure_provider(self.source, self.oqs, rows, runtime=isolated_runtime)
        run.assert_called_once()

    def assert_generated_bits(self, row: dict, expected: int) -> None:
        name = re.escape(row["tls_name"])
        kind = "SIG" if row["kind"] == "signature" else "KEM"
        keys = (self.source / "oqsprov/oqsprov_keys.c").read_text(encoding="utf-8")
        self.assertRegex(keys, rf'\{{\s*0,\s*"{name}",\s*OQS_{kind}_alg_{name},\s*KEY_TYPE_{kind},\s*{expected}\s*[,}}]')
        mgmt = (self.source / "oqsprov/oqs_kmgmt.c").read_text(encoding="utf-8")
        if kind == "KEM":
            self.assertRegex(mgmt, rf"MAKE_KEM_KEYMGMT_FUNCTIONS\({name},\s*OQS_KEM_alg_{name},\s*{expected}\)")
        else:
            self.assertRegex(mgmt, rf'oqsx_key_new\([^;]*OQS_SIG_alg_{name},\s*"{name}",\s*KEY_TYPE_SIG,\s*NULL,\s*{expected},')
        capabilities = (self.source / "oqsprov/oqsprov_capabilities.c").read_text(encoding="utf-8")
        code = row["code_point"]
        self.assertRegex(capabilities, rf"\{{\s*(?:{code}|{hex(code)}),\s*{expected},\s*TLS1_3_VERSION")
        table = "oqs-sig-info.md" if kind == "SIG" else "oqs-kem-info.md"
        table_text = (self.source / "oqs-template" / table).read_text(encoding="utf-8")
        table_rows = [[cell.strip() for cell in line.split("|")[1:-1]] for line in table_text.splitlines() if line.startswith("|")]
        name_column, level_column = (0, 3) if kind == "SIG" else (2, 4)
        matches = [cells for cells in table_rows if cells[name_column] == row["tls_name"]]
        self.assertTrue(matches, row["tls_name"] + " missing from generated OID table")
        expected_level = str({128: 1, 192: 3, 256: 5}[expected]) if row.get("canonical_id", "").startswith(("auth-nist-", "ke-nist-")) else ""
        self.assertTrue(all(cells[level_column] == expected_level for cells in matches))

    def test_ngcc_kem_original_160_384_512_reaches_evp_and_tls_metadata(self) -> None:
        rows = [self.row("kem", bits, index) for index, bits in enumerate((160, 384, 512))]
        self.generate(rows)
        for row in rows:
            with self.subTest(parameter=row["id"]):
                self.assert_generated_bits(row, row["security_bits"])

    def test_ngcc_signature_original_160_384_512_reaches_evp_and_tls_metadata(self) -> None:
        rows = [self.row("signature", bits, index) for index, bits in enumerate((160, 384, 512))]
        self.generate(rows)
        for row in rows:
            with self.subTest(parameter=row["id"]):
                self.assert_generated_bits(row, row["security_bits"])

    def test_native_only_parameters_keep_evp_registration_with_tls_disabled(self) -> None:
        module = self.source / "native-module-fixture"
        module.write_bytes(b"Reference module checksum fixture; this test runs no C code.")
        rows = [self.row("kem", 384, 0), self.row("signature", 512, 1)]
        for row in rows:
            row.update(
                implementation="official Reference C",
                primitive_status="pass",
                native_available=True,
                tls_eligible=False,
                module=str(module),
                module_sha256=hashlib.sha256(module.read_bytes()).hexdigest(),
            )
        with patch.object(provider.ngcc, "algorithms", return_value=rows), patch.object(provider.nist, "algorithms", return_value=[]):
            selected = provider.selected_algorithms()
        self.assertEqual([row["id"] for row in selected], [row["id"] for row in rows])
        self.generate(selected)
        operations = (self.source / "oqsprov/oqsprov.c").read_text(encoding="utf-8")
        capabilities = (self.source / "oqsprov/oqsprov_capabilities.c").read_text(encoding="utf-8")
        for row in rows:
            with self.subTest(parameter=row["id"]):
                name = re.escape(row["tls_name"])
                bits, code = row["security_bits"], row["code_point"]
                if row["kind"] == "kem":
                    self.assertRegex(operations, rf"KEMBASEALG\({name},\s*{bits}\)")
                    self.assertRegex(operations, rf"KEMKMALG\({name},\s*{bits}\)")
                    disabled = rf"\{{\s*(?:{code}|{hex(code)}),\s*{bits},\s*-1,\s*0,\s*-1,\s*0,\s*1\s*\}}"
                else:
                    self.assertRegex(operations, rf'SIGALG\("{name}",\s*{bits},\s*oqs_signature_functions\)')
                    self.assertRegex(operations, rf'SIGALG\("{name}",\s*{bits},\s*oqs_{name}_keymgmt_functions\)')
                    disabled = rf"\{{\s*(?:{code}|{hex(code)}),\s*{bits},\s*-1,\s*0\s*\}}"
                self.assertRegex(capabilities, disabled)
                self.assertNotRegex(capabilities, rf"\{{\s*(?:{code}|{hex(code)}),\s*{bits},\s*TLS1_3_VERSION")

    def test_nist_metadata_keeps_existing_level_to_bits_rules(self) -> None:
        # Deliberately supply an NGCC-style field to ensure canonical NIST rows
        # still derive their metadata exclusively from their original levels.
        selections = [("kem", 1), ("kem", 3), ("kem", 5), ("signature", 2), ("signature", 3), ("signature", 5)]
        rows = [self.row(kind, 512, index, nist_level=level) for index, (kind, level) in enumerate(selections)]
        self.generate(rows)
        for row in rows:
            with self.subTest(parameter=row["id"]):
                self.assert_generated_bits(row, {1: 128, 2: 128, 3: 192, 5: 256}[row["oqs_level"]])
        config = yaml.safe_load((self.source / "oqs-template/generate.yml").read_text(encoding="utf-8"))
        self.assertTrue(all("ngcc_native_strength" not in kem for kem in config["kems"]))
        self.assertTrue(all("ngcc_native_strength" not in variant for family in config["sigs"] for variant in family["variants"]))


if __name__ == "__main__":
    unittest.main()
