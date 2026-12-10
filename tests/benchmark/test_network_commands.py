"""Exercise the unprivileged half of the reviewed namespace command launcher."""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from benchmark.network import HELPER, NamespaceLease, wait_client_ready
from benchmark.store import Store
from native.core.process_control import stop_group
from native.platform_support import is_pure_wsl
from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError
from tools.transport import host
from tools.transport.curl import _new_call_dir


class NetworkCommandTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "The TLS gateway runs in WSL/Linux")
    def test_relay_and_selected_loopback_gateway_have_separate_listeners(self) -> None:
        if not gateway.reference_active():
            self.skipTest("Reference TLS runtime is not installed")
        profile = next(
            (row for row in gateway.registry() if row["expected_group"] == "X25519MLKEM768" and row.get("signature_scheme") == "ecdsa_secp256r1_sha256"),
            None,
        )
        if profile is None or not all(path.is_file() for path in gateway.reference_materials.paths(profile["tls_authentication_id"])):
            self.skipTest("Reference baseline certificate is not installed")
        with tempfile.TemporaryDirectory() as temporary, socket.socket() as reservation:
            store = Store(Path(temporary))
            relay = store.path("gateway")
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
            reservation.close()
            selected = {**profile, "port": port}
            other = {**profile, "id": "unselected", "port": 1}
            group_id = str(uuid4())
            lease = NamespaceLease(group_id, store, namespaced=False)
            store.write_json(store.group_path(group_id) / "config.json", {"cases": [{"tls_profile_id": selected["id"]}]})
            with patch.object(gateway, "_store", return_value=store), patch.object(gateway, "RUNTIME", relay), patch.object(gateway, "registry", return_value=[selected, other]):
                try:
                    self.assertEqual(gateway.start(relay_only=True)["ports"], [])
                    self.assertEqual(gateway.status()["ports"], [])
                    self.assertNotIn(b"ssl_certificate ", store.read(relay / "nginx.conf"))
                    lease.start()
                    config = store.read(lease.root / "nginx.conf")
                    self.assertIn(f"listen 127.0.0.1:{port} ssl;".encode(), config)
                    self.assertNotIn(b"unselected", config)
                    proof = lease.verify_profile(selected["id"])
                    self.assertEqual(gateway.resolve_profile(selected["id"], group_id=group_id)["probe"], proof)
                finally:
                    lease.close()
                    gateway.stop()
            with socket.socket() as listener:
                listener.settimeout(0.2)
                self.assertNotEqual(listener.connect_ex(("127.0.0.1", port)), 0)

    def test_actual_queue_parameters_must_match_the_preset_after_switching(self) -> None:
        lease = NamespaceLease(str(uuid4()), Store())
        baseline = {
            "group_id": lease.group_id,
            "preset": "local",
            "namespaces": [],
            "mtu": 1500,
            "queue_limit_packets": 1000,
            "topology": "namespaces-v1",
            "qdiscs": [{"dev": dev, "kind": "netem", "root": True, "options": {"limit": 1000}} for dev in ("r0", "r1")],
        }
        with patch("benchmark.network.call", return_value=baseline):
            self.assertEqual(lease.apply("local")["preset"], "local")
        for stale in ({"rate": {"rate": 1250000}}, {"delay": {"delay": 0.05}}, {"loss-random": {"loss": 0.01}}):
            facts = deepcopy(baseline)
            facts["qdiscs"][1]["options"].update(stale)
            with self.subTest(stale=stale), patch("benchmark.network.call", return_value=facts), self.assertRaises(ContractError):
                lease.apply("local")

    @unittest.skipUnless(os.name == "posix", "The TLS launcher runs in WSL/Linux")
    def test_unprivileged_exec_preserves_exact_curl_arguments_and_process_identity(self) -> None:
        binary = gateway.runtime_binary("bin/curl")
        if not binary.is_file():
            self.skipTest("Build the locked TLS transport before the live launcher check")
        helper = HELPER.with_name("helper.sh") if is_pure_wsl() else gateway.ROOT / "scripts/network_lab/helper.sh"
        if not helper.is_file():
            self.skipTest("The bound WSL network helper is not installed")
        store = Store()
        call = _new_call_dir(store.root)
        process = None
        try:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                port = listener.getsockname()[1]
                profile = "bench-ref-s0-k0-v0"
                argv = [
                    str(binary),
                    "--disable",
                    "--silent",
                    "--show-error",
                    "--no-sessionid",
                    "--proxy",
                    "",
                    "--noproxy",
                    "*",
                    "--resolve",
                    f"localhost:{port}:127.0.0.1",
                    "--tlsv1.3",
                    "--tls-max",
                    "1.3",
                    "--max-time",
                    "2",
                    "--header",
                    "X-Audit: spaces and 'quotes'",
                    "--write-out",
                    'audit={"empty":"","line":"value"}\n',
                    f"https://localhost:{port}/",
                ]
                store.write_json(call / "namespace-command.json", {"profile_id": profile, "argv": argv})
                process = subprocess.Popen(
                    ["/bin/bash", str(helper), "exec-curl", str(uuid4()), call.name, profile],
                    env=gateway.process_environment(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                )
                wait_client_ready(process, argv)
                self.assertIsNone(process.poll(), "The launcher must still be the actual curl process")
                self.assertEqual(Path(host.info(process.pid)["exe"]).resolve(), binary.resolve())
                self.assertEqual(host.command_bytes(process.pid), b"\0".join(os.fsencode(arg) for arg in argv) + b"\0")
                output, _ = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 28, "The local TCP fixture intentionally never responds to TLS")
                self.assertEqual(output, b'audit={"empty":"","line":"value"}\n')
        finally:
            if process is not None and process.poll() is None:
                stop_group(process, kind="network-command-test")
            (call / "namespace-command.json").unlink(missing_ok=True)
            call.rmdir()


if __name__ == "__main__":
    unittest.main()
