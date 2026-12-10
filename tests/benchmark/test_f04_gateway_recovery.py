"""Dead sidecars are retained; live or changed resources are never removed."""

from __future__ import annotations

import hashlib
import os
import socket
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from benchmark import network
from benchmark.store import Store
from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError


class GatewayRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        root.chmod(0o700)
        self.store = Store(root)
        self.runtime = self.store.root / "gateway"
        self.store.directory(self.runtime)
        port = 28000 + (gateway.WSL_TLS_PORT_OFFSET if gateway.is_pure_wsl() else 0)
        self.configuration = f"server {{ listen 127.0.0.1:{port} ssl; }}\n".encode()
        self.store.write(self.runtime / "nginx.conf", self.configuration)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(self.runtime / "receiver.sock"))
        (self.runtime / "receiver.sock").chmod(0o600)
        self.addCleanup(self.server.close)
        self.addCleanup(patch.stopall)
        patch.object(gateway, "RUNTIME", self.runtime).start()
        patch.object(gateway, "_store", return_value=self.store).start()
        self.record = {
            "identity": {
                "pid": 1000000000,
                "pgid": 1000000000,
                "session": 1000000000,
                "starttime": "1",
                "exe": str((gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx").resolve()),
                "command": "nginx: master process -c " + str(self.runtime / "nginx.conf"),
            },
            "configuration_sha256": hashlib.sha256(self.configuration).hexdigest(),
            "receiver_socket": gateway._socket_facts(),
            "ports": [port],
        }
        self.save()

    def save(self) -> None:
        self.store.write_json(self.runtime / "owner.json", self.record)

    def test_dead_socket_and_owner_are_archived_together(self) -> None:
        self.server.close()
        with patch.object(gateway, "_require_dead_gateway") as proof:
            result = gateway.recover_dead_owner()
        self.assertGreaterEqual(proof.call_count, 3)
        archive = self.store.root / result["archive_relative_to_benchmark"]
        self.assertEqual(result["status"], "EXACT_DEAD_GATEWAY_RECORDS_RETAINED")
        self.assertEqual(self.store.read_json(archive / "owner.json"), self.record)
        self.assertTrue((archive / "receiver.sock").is_socket())
        self.assertFalse((self.runtime / "owner.json").exists())
        self.assertFalse(result["processes_signalled"])
        self.assertEqual(self.store.read(self.runtime / "nginx.conf"), self.configuration)

    def test_live_kernel_endpoint_blocks_recovery(self) -> None:
        self.server.listen()
        with self.assertRaises(ContractError):
            gateway.recover_dead_owner()
        self.assertTrue((self.runtime / "owner.json").exists())
        self.assertTrue((self.runtime / "receiver.sock").exists())

    def test_reused_or_live_pid_is_preserved(self) -> None:
        self.record["identity"].update(pid=os.getpid(), pgid=os.getpid(), session=os.getpid())
        self.save()
        self.assertEqual(gateway.recover_dead_owner(), {"status": "unchanged"})
        self.assertEqual(self.store.read_json(self.runtime / "owner.json"), self.record)

    def test_changed_configuration_is_preserved(self) -> None:
        self.server.close()
        self.store.write(self.runtime / "nginx.conf", self.configuration + b"# changed\n")
        with self.assertRaises(ContractError):
            gateway.recover_dead_owner()
        self.assertTrue((self.runtime / "owner.json").exists())

    def test_changed_socket_is_preserved(self) -> None:
        self.server.close()
        self.record["receiver_socket"]["inode"] += 1
        self.save()
        with self.assertRaises(ContractError):
            gateway.recover_dead_owner()
        self.assertTrue((self.runtime / "receiver.sock").exists())

    def test_dead_owner_without_socket_is_retained(self) -> None:
        self.server.close()
        (self.runtime / "receiver.sock").unlink()
        with patch.object(gateway, "_require_dead_gateway"):
            result = gateway.recover_dead_owner()
        archive = self.store.root / result["archive_relative_to_benchmark"]
        self.assertEqual(result["retained"], ["owner.json"])
        self.assertEqual(self.store.read_json(archive / "owner.json"), self.record)

    def test_live_tcp_listener_blocks_dead_process_proof(self) -> None:
        self.server.close()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with self.assertRaises(ContractError):
                gateway._require_dead_gateway(self.record["identity"], [listener.getsockname()[1]])


class NetworkRuntimePreparationTests(unittest.TestCase):
    def test_experiment_check_restores_missing_boot_state(self) -> None:
        ready = b'{"available":true,"topology":"namespaces-v1","helper_version":"network-lab-3"}'
        with patch.object(network, "HELPER") as helper, patch.object(network.subprocess, "Popen") as popen:
            helper.stat.return_value = SimpleNamespace(st_mode=stat.S_IFREG | 0o4750, st_uid=0, st_gid=os.getgid(), st_nlink=1)
            helper.resolve.return_value = helper
            missing = popen.return_value
            missing.returncode = 2
            missing.communicate.return_value = (b"", b'{"error":"STATE_UNAVAILABLE"}\n')

            facts = network.capability()
            self.assertEqual(facts["reason"], "STATE_UNAVAILABLE")
            self.assertFalse(facts["available"])
            popen.assert_called_once()

            restored = SimpleNamespace(returncode=0, communicate=lambda **_: (ready, b""))
            popen.reset_mock()
            popen.side_effect = [missing, restored]
            self.assertTrue(network.capability(restore_runtime=True)["available"])
            self.assertEqual([entry.args[0][1] for entry in popen.call_args_list], ["capabilities", "prepare-runtime"])

    def test_start_restores_only_the_fixed_runtime(self) -> None:
        with patch("benchmark.network.call", return_value={"available": True, "topology": "namespaces-v1"}) as call:
            self.assertTrue(network.prepare_runtime()["available"])
        call.assert_called_once_with("prepare-runtime")

    def test_incomplete_restoration_is_rejected(self) -> None:
        for facts in ({"available": False, "topology": "namespaces-v1"}, {"available": True, "topology": "loopback-v1"}):
            with self.subTest(facts=facts), patch("benchmark.network.call", return_value=facts), self.assertRaises(ContractError):
                network.prepare_runtime()
