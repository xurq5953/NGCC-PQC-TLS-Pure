"""Static pairing rejection complements, but never replaces, real TLS proofs."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark import catalog
from benchmark.types import parse_draft
from profiles.tls import benchmark_gateway as gateway
from tests.benchmark.test_f02_core import draft
from tools.contracts.errors import ContractError


class BindingTests(unittest.TestCase):
    def test_safe_status_uses_owned_listeners_during_registry_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary)
            (runtime / "owner.json").write_text("{}")
            offset = gateway.WSL_TLS_PORT_OFFSET if gateway.is_pure_wsl() else 0
            ports = [22443 + offset, 23443 + offset]
            configuration = "".join(f"listen 127.0.0.1:{port} ssl;\n" for port in ports).encode()
            owner = {
                "pid": os.getpid(),
                "pgid": os.getpid(),
                "session": os.getpid(),
                "exe": str((gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx").resolve()),
                "command": "nginx: master process -c " + str(runtime / "nginx.conf"),
            }
            socket = {"mode": 0o600}
            store = unittest.mock.Mock()
            store.read.return_value = configuration
            store.read_json.return_value = {"identity": owner, "configuration_sha256": hashlib.sha256(configuration).hexdigest(), "receiver_socket": socket, "ports": ports}
            with (
                patch.object(gateway, "RUNTIME", runtime),
                patch.object(gateway, "_store", return_value=store),
                patch.object(gateway.base, "_process_info", return_value=owner),
                patch.object(gateway, "_socket_facts", return_value=socket),
                patch.object(gateway, "registry", side_effect=AssertionError("Pending registry must not control safe status")),
            ):
                self.assertEqual(gateway.status()["ports"], ports)

    @patch.object(gateway, "reference_active", return_value=False)
    def test_four_exact_bindings(self, _reference) -> None:
        rows = [row for row in gateway.registry() if row["id"] in gateway.FIXED_BINDINGS]
        offset = gateway.WSL_TLS_PORT_OFFSET if gateway.is_pure_wsl() else 0
        self.assertEqual({row["port"] - offset for row in rows}, {22443, 23443, 24443, 25443})
        self.assertEqual(len({(row["key_establishment_id"], row["tls_authentication_id"]) for row in rows}), 4)
        self.assertTrue(all(row["server_name"] == "localhost" for row in rows))

    def test_unavailable_pair_cannot_be_dropped(self) -> None:
        auth_ids = ["auth-classic-ecdsa-p256", "auth-nist-mldsa65"]
        value = parse_draft({**draft(), "tls_authentication_ids": auth_ids})
        current = {
            "bindings": [
                {
                    "id": auth,
                    "tls_authentication_id": auth,
                    "key_establishment_id": value.key_establishment_ids[0],
                    "tls_backend_id": value.tls_backend_id,
                    "tls_mode": value.tls_mode,
                    "classical_group": value.classical_group,
                    "available": auth == auth_ids[0],
                    "profile": {},
                    "reason": "qualification missing",
                }
                for auth in auth_ids
            ],
            "network_profiles": [{"id": "local", "available": True}],
        }
        with self.assertRaises(ContractError) as failure:
            catalog.expand(value, current)
        self.assertEqual(failure.exception.code, "PROFILE_UNVERIFIED")

    def test_handshake_only_never_makes_public_binding_available(self) -> None:
        store = unittest.mock.Mock()
        facts = {"expected_group": "X25519"}
        from benchmark.types import digest

        store.read_json.side_effect = [{"profile_fingerprint": digest(facts), "ca_hostname_verified": True, "actual_group": "X25519"}, FileNotFoundError()]
        with patch.object(gateway, "profile_facts", return_value=facts), patch.object(gateway, "_store", return_value=store):
            with self.assertRaises(ContractError):
                gateway.resolve_profile("bench-ecdsa-x25519", require_full_chain=True)
