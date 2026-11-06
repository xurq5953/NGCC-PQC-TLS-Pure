"""The same signature can have independent certificate sets in two TLS libraries."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark.store import Store
from profiles.tls import reference_materials as materials
from profiles.tls.backends import reference, tongsuo
from profiles.tls.inspection import inspection


class BackendMaterialsTests(unittest.TestCase):
    def test_prepare_and_verify_keep_backend_credentials_and_cache_separate(self) -> None:
        identity = "auth-ngcc-fixture"
        backends = [reference, tongsuo]
        prefixes = {str(backend.prefix()): backend.BACKEND_ID for backend in backends}
        operations = {backend.BACKEND_ID: [] for backend in backends}

        def catalog(backend_id: str = reference.BACKEND_ID) -> list[dict]:
            return [
                {
                    "id": identity,
                    "kind": "signature",
                    "family": "Fixture",
                    "tls_name": "Fixture",
                    "available": True,
                    "label": backend_id,
                    "collection": "NGCC",
                    "module_sha256": "f" * 64,
                    "validation_status": "experimental",
                }
            ]

        def run(args: list[str], *, env: dict, **_kwargs: object) -> subprocess.CompletedProcess:
            prefix = Path(args[0]).parents[1]
            backend_id = prefixes[str(prefix)]
            self.assertEqual(env["LD_LIBRARY_PATH"], str(prefix / "lib"))
            self.assertEqual(env["OPENSSL_CONF"], str(prefix / "ssl/oqs-provider.cnf"))
            operations[backend_id].append(args[1])
            output = b""
            if "-out" in args:
                target = Path(args[args.index("-out") + 1])
                der = b"AA==" if backend_id == reference.BACKEND_ID else b"AQ=="
                target.write_bytes(b"-----BEGIN CERTIFICATE-----\n" + der + b"\n-----END CERTIFICATE-----\n")
            elif "-text" in args:
                output = b"Public Key Algorithm: Fixture\nSignature Algorithm: Fixture\nDNS:localhost, IP Address:127.0.0.1\nTLS Web Server Authentication Digital Signature CA:FALSE"
            return subprocess.CompletedProcess(args, 0, output, b"")

        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary))
            with (
                patch("benchmark.store.Store", return_value=store),
                patch.object(materials, "MATERIALS", store.root / "reference-certificates"),
                patch.object(materials, "algorithms", side_effect=catalog),
                patch("profiles.tls.reference_bindings.bindings", return_value=[{"tls_authentication_id": identity}]),
                patch.object(materials.subprocess, "run", side_effect=run),
                inspection(),
            ):
                oqs_cert = materials.prepare([identity])[identity]
                self.assertFalse(materials.experimental_ready(identity, tongsuo.BACKEND_ID))
                ts_cert = materials.prepare([identity], backend_id=tongsuo.BACKEND_ID)[identity]
                self.assertNotEqual(oqs_cert["ca_certificate_der_sha256"], ts_cert["ca_certificate_der_sha256"])
                self.assertNotEqual(materials.ca_file(identity).parent, materials.ca_file(identity, tongsuo.BACKEND_ID).parent)
                for backend in backends:
                    self.assertTrue(materials.experimental_ready(identity, backend.BACKEND_ID))
                    self.assertEqual(materials.certificate_metadata(identity, backend.BACKEND_ID)["authentication_label"], backend.BACKEND_ID)
                    self.assertIn("verify", operations[backend.BACKEND_ID])
                    self.assertIn("genpkey", operations[backend.BACKEND_ID])
