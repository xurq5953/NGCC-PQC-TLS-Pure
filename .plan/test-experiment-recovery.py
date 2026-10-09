"""Isolated filesystem tests for P10 stale-owner recovery.

Run only through the project's WSL/uv test entrypoint. Each recovery fixture is
created below the private project DATA root in its own mode-0700 temporary
directory; no production owner record or service is opened or modified.
"""

from __future__ import annotations

import fcntl
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.phase1 import lifecycle as life
from deploy.phase1 import manager, recovery
from profiles.tls import gateway


class RecoveryFixtureTest(unittest.TestCase):
    def setUp(self) -> None:
        # gateway.RUNTIME is bound to <private DATA root>/tls-payments.
        self.private_data_root = gateway.RUNTIME.parent
        if (
            not self.private_data_root.is_dir()
            or self.private_data_root.is_symlink()
            or stat.S_IMODE(self.private_data_root.stat().st_mode) != 0o700
        ):
            self.fail("the bound private DATA root must exist with mode 0700")

        self.temporary = tempfile.TemporaryDirectory(
            prefix="p10-recovery-test-",
            dir=self.private_data_root,
        )
        self.addCleanup(self.temporary.cleanup)
        isolated_root = Path(self.temporary.name)
        os.chmod(isolated_root, 0o700)
        self.runtime = isolated_root / "tls-payments"
        self.runtime.mkdir(mode=0o700)
        self.control = self.runtime / "p10-control"
        self.control.mkdir(mode=0o700)
        self.marker = self.runtime / "p10-active-profile.json"
        self.socket = self.control / "ipc.sock"
        self.deployment_lock = self.control / "deployment.lock"

        self.python = Path(sys.executable)
        self.config = life.InstanceConfig(
            repo_root=Path(manager.ROOT).resolve(strict=True),
            data_root=isolated_root,
            runtime_root=self.runtime,
            profile="main",
            instance_root=self.runtime / "p10-main",
            dist_sha256="0" * 64,
            iconify_collections=(),
            nginx_binary=self.python,
            nginx_sha256="0" * 64,
            python_binary=self.python,
        )

        self._patchers = [
            patch.object(recovery.gateway, "RUNTIME", self.runtime),
            patch.object(recovery.manager, "CONTROL", self.control),
            patch.object(recovery.manager, "MARKER", self.marker),
            patch.object(recovery.manager, "SOCKET", self.socket),
            patch.object(recovery, "_fixed_config", return_value=self.config),
        ]
        for active_patch in self._patchers:
            active_patch.start()
        self.addCleanup(self._stop_patches)

    def _stop_patches(self) -> None:
        for active_patch in reversed(self._patchers):
            active_patch.stop()

    def _dead_pid(self) -> int:
        pid_max = int(Path("/proc/sys/kernel/pid_max").read_text(encoding="ascii").strip())
        return pid_max + 100

    def _marker_bytes(
        self,
        *,
        profile_id: str = "main",
        bad_command_hash: bool = False,
    ) -> bytes:
        argv = (
            str(self.config.python_binary),
            "-B",
            "-m",
            "deploy.phase1.manager",
            "__serve",
            "--profile",
            "main",
        )
        command_hash = recovery._argv_hash(argv)
        if bad_command_hash:
            command_hash = "0" * 64 if command_hash != "0" * 64 else "1" * 64
        dead_pid = self._dead_pid()
        value = {
            "schema_version": "1.0.0",
            "project_id": life.PROJECT_ID,
            "profile_id": profile_id,
            "owner_identity": {
                "pid": dead_pid,
                "start_time": "1",
                "pgid": dead_pid,
                "command_sha256": command_hash,
                "executable": str(self.config.python_binary.resolve(strict=True)),
                "cwd": str(self.config.repo_root),
                "uid": os.getuid(),
            },
        }
        return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")

    def _write_private(self, path: Path, content: bytes) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

    def _write_manager_marker(self, **kwargs: object) -> bytes:
        raw = self._marker_bytes(**kwargs)
        self._write_private(self.marker, raw)
        return raw

    def _create_deployment_lock(self) -> tuple[bytes, int]:
        raw = b"isolated deployment lock sentinel\n"
        self._write_private(self.deployment_lock, raw)
        info = self.deployment_lock.stat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        return raw, info.st_ino

    def _archive_root(self) -> Path:
        return self.runtime / "p10-recovery-private"

    def test_archives_only_dead_manager_and_preserves_lock_and_database(self) -> None:
        marker_bytes = self._write_manager_marker()
        lock_bytes, lock_inode = self._create_deployment_lock()
        database = self.runtime / "application-p10-main" / "application.sqlite3"
        self._write_private(database, b"isolated synthetic database sentinel\n")
        database_before = (database.read_bytes(), database.stat().st_ino)

        # The real process-group and port probes are exercised by lifecycle
        # checks; this fixture isolates the record/lock/rename transaction.
        with (
            patch.object(recovery, "_assert_no_live_groups"),
            patch.object(recovery, "_assert_ports_free"),
        ):
            result = recovery.recover_stale_main()

        self.assertEqual(result.get("status"), "EXACT_DEAD_OWNER_RECORDS_RETAINED")
        archive = self.runtime / str(result["archive_relative_to_runtime"])
        self.assertEqual((archive / "p10-active-profile.json").read_bytes(), marker_bytes)
        self.assertFalse(self.marker.exists())
        self.assertEqual((self.deployment_lock.read_bytes(), self.deployment_lock.stat().st_ino), (lock_bytes, lock_inode))
        self.assertEqual((database.read_bytes(), database.stat().st_ino), database_before)

    def test_active_deployment_flock_blocks_without_moving_records(self) -> None:
        marker_bytes = self._write_manager_marker()
        lock_bytes, lock_inode = self._create_deployment_lock()
        descriptor = os.open(self.deployment_lock, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = recovery.recover_stale_main()
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

        self.assertEqual(result.get("status"), "BLOCKED")
        self.assertEqual(self.marker.read_bytes(), marker_bytes)
        self.assertFalse(self._archive_root().exists())
        self.assertEqual((self.deployment_lock.read_bytes(), self.deployment_lock.stat().st_ino), (lock_bytes, lock_inode))

    def test_active_worker_recovery_marker_blocks_without_moving_owner(self) -> None:
        marker_bytes = self._write_manager_marker()
        self._create_deployment_lock()
        active_worker = self.runtime / "runs-p10-main" / "active-worker.json"
        active_bytes = b"isolated active-worker recovery sentinel\n"
        self._write_private(active_worker, active_bytes)

        result = recovery.recover_stale_main()

        self.assertEqual(result.get("status"), "BLOCKED")
        self.assertEqual(self.marker.read_bytes(), marker_bytes)
        self.assertEqual(active_worker.read_bytes(), active_bytes)
        self.assertFalse(self._archive_root().exists())

    def test_unknown_profile_and_wrong_command_hash_are_rejected(self) -> None:
        self._create_deployment_lock()
        for options in (
            {"profile_id": "clean"},
            {"bad_command_hash": True},
        ):
            with self.subTest(options=options):
                if self.marker.exists():
                    self.marker.unlink()
                raw = self._write_manager_marker(**options)
                result = recovery.recover_stale_main()
                self.assertEqual(result.get("status"), "BLOCKED")
                self.assertEqual(self.marker.read_bytes(), raw)
                self.assertFalse(self._archive_root().exists())

    def test_live_pid_is_rejected_by_proc_absence_check(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "live"):
            recovery._pid_is_absent(os.getpid())


if __name__ == "__main__":
    unittest.main()
