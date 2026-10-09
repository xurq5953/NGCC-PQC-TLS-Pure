"""Fixed lifecycle entrypoint for the P07 bank response-delay gate.

This helper is intentionally limited to starting the test ASGI wrapper,
restoring the production P07 entrypoint, and reading the owned bank status.
It has no migration, stop, URL, or executable override operation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, BinaryIO

from native.core.process_control import stop_group
from worker.pqc import runtime as p07_runtime

bank = p07_runtime.bank
ROOT = p07_runtime.ROOT
APPLICATION = bank.APPLICATION
PROCESS_FILE = APPLICATION / "process.json"
RECOVERY_FILE = APPLICATION / "bank-fault-startup-recovery.json"
LOG_FILE = APPLICATION / "backend.log"
MIGRATION_SOURCE = ROOT / "app/business/pqc/business/migrations/0002_pqc_business.py"
MIGRATION_STAGED = APPLICATION / "migrations/app_system/0002_pqc_business.py"
HOST = "127.0.0.1"
PORT = 20999
READY_TIMEOUT_SECONDS = 20
MAX_LOG_BYTES = 16 * 1024 * 1024
PROCESS_IDENTITY_FIELDS = {
    "pid",
    "start_time",
    "pgid",
    "command_sha256",
    "executable",
    "cwd",
    "uid",
}


def _argv() -> list[str]:
    return [
        str(bank.FRAMEWORK / "venv/bin/python"),
        "-B",
        "-m",
        "granian",
        "--interface",
        "asgi",
        "--host",
        HOST,
        "--port",
        str(PORT),
        "--workers",
        "1",
        "tests.runs.bank_fault_entrypoint:app",
    ]


def _expected_command_sha256(argv: list[str]) -> str:
    command = b"\0".join(os.fsencode(part) for part in argv) + b"\0"
    return hashlib.sha256(command).hexdigest()


def _recorded_identity() -> dict[str, Any]:
    value = json.loads(bank.read(PROCESS_FILE))
    if not isinstance(value, dict) or set(value) != PROCESS_IDENTITY_FIELDS:
        raise RuntimeError("Owned bank process identity is malformed")
    if (
        type(value["pid"]) is not int
        or value["pid"] <= 1
        or type(value["pgid"]) is not int
        or type(value["uid"]) is not int
        or any(type(value[name]) is not str for name in ("start_time", "command_sha256", "executable", "cwd"))
    ):
        raise RuntimeError("Owned bank process identity has an invalid PID")
    return value


def _require_stopped_and_clear_stale() -> None:
    """Fail closed for a live bank, removing only an identity proven stale."""
    if RECOVERY_FILE.exists() or RECOVERY_FILE.is_symlink():
        raise RuntimeError("Test bank startup requires an explicit recovery audit before any new start or restore")
    for _ in range(2):
        current = bank.status()
        if current["status"] != "stopped":
            raise RuntimeError("Stop the owned bank explicitly before this lifecycle action")

        if PROCESS_FILE.is_symlink():
            raise RuntimeError("Refusing to replace a symlinked bank process identity")
        if not PROCESS_FILE.exists():
            return
        if not current.get("stale_identity"):
            raise RuntimeError("Bank process identity changed during the stopped check")

        recorded = _recorded_identity()
        try:
            bank.identity(recorded["pid"])
        except (FileNotFoundError, ProcessLookupError):
            if Path("/proc", str(recorded["pid"])).exists():
                raise RuntimeError("Old bank PID is present but its full identity cannot be verified") from None
        else:
            raise RuntimeError("Old bank PID is still live; refusing to replace its identity")

        if _recorded_identity() != recorded:
            raise RuntimeError("Bank process identity changed while clearing stale state")
        PROCESS_FILE.unlink()
        return

    raise RuntimeError("Bank process state kept changing during the stopped check")


def _require_staged_p06_migration() -> None:
    if MIGRATION_SOURCE.is_symlink() or not MIGRATION_SOURCE.is_file():
        raise RuntimeError("P06 business migration source is unavailable")
    if MIGRATION_STAGED.is_symlink() or not MIGRATION_STAGED.is_file():
        raise RuntimeError("Stage the reviewed P06 0002 migration before starting the test bank")
    if bank.read(MIGRATION_STAGED, 1024 * 1024) != MIGRATION_SOURCE.read_bytes():
        raise RuntimeError("Staged P06 0002 differs from the reviewed migration source")


def _require_port_free() -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((HOST, PORT))
    except OSError as error:
        raise RuntimeError(f"Refusing test bank start: {HOST}:{PORT} is already occupied") from error


def _open_private_log() -> BinaryIO:
    if LOG_FILE.exists():
        bank.read(LOG_FILE, MAX_LOG_BYTES)
    else:
        bank.write(LOG_FILE, b"")

    fd = os.open(LOG_FILE, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_LOG_BYTES:
        os.close(fd)
        raise RuntimeError("Private bank log must be an owned regular 0600 file within its size bound")
    return os.fdopen(fd, "ab", buffering=0)


def _capture_identity(process: subprocess.Popen, argv: list[str]) -> dict[str, Any]:
    value = bank.identity(process.pid)
    if value["pid"] != process.pid or value["pgid"] != process.pid or value["uid"] != os.getuid() or value["cwd"] != str(APPLICATION) or value["command_sha256"] != _expected_command_sha256(argv):
        raise RuntimeError("New bank process does not match the fixed owned launch identity")
    return value


def _persist_identity(value: dict[str, Any]) -> None:
    if PROCESS_FILE.exists():
        if _recorded_identity() != value:
            raise RuntimeError("Bank process identity file changed during startup")
        return
    bank.write(PROCESS_FILE, json.dumps(value, separators=(",", ":")).encode("ascii"))


def _remove_identity_after_clean_stop(value: dict[str, Any]) -> None:
    if not PROCESS_FILE.exists():
        return
    if _recorded_identity() != value:
        raise RuntimeError("Stopped test process no longer owns the bank identity file")
    PROCESS_FILE.unlink()


def _cleanup_failed_start(
    process: subprocess.Popen,
    argv: list[str],
    known_identity: dict[str, Any] | None,
) -> None:
    value = known_identity
    identity_error: Exception | None = None
    if value is None:
        try:
            value = _capture_identity(process, argv)
        except Exception as error:
            identity_error = error

    if value is not None:
        try:
            _persist_identity(value)
        except Exception as error:
            identity_error = error

    try:
        # This Popen was created with start_new_session=True; stop_group sends
        # signals only to its own process group and has bounded waits/escalation.
        stop_group(process, kind="bank_fault_test")
    except BaseException as stop_error:
        if value is None:
            try:
                value = _capture_identity(process, argv)
                _persist_identity(value)
            except Exception as error:
                identity_error = error
        recovery = {
            "manual_recovery_required": True,
            "pid": process.pid,
            "pgid": process.pid,
            "expected_command_sha256": _expected_command_sha256(argv),
            "identity": value,
            "error_type": type(stop_error).__name__,
        }
        if not RECOVERY_FILE.exists():
            bank.write(RECOVERY_FILE, json.dumps(recovery, separators=(",", ":")).encode("ascii"))
        detail = "owned process identity was retained for recovery"
        if identity_error is not None:
            detail = f"could not confirm/persist the full process identity ({identity_error})"
        raise RuntimeError(f"Test bank startup failed and its owned process group may remain; {detail}") from stop_error

    if value is not None:
        _remove_identity_after_clean_stop(value)


def _wait_ready(process: subprocess.Popen, value: dict[str, Any], argv: list[str]) -> dict[str, Any]:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Test bank exited before readiness; inspect its private log")
        if bank.identity(process.pid) != value:
            raise RuntimeError("Test bank process identity changed during startup")
        try:
            with socket.create_connection((HOST, PORT), timeout=0.2):
                if _capture_identity(process, argv) != value:
                    raise RuntimeError("Test bank identity changed at readiness")
                status = bank.status()
                if status.get("status") != "running" or status.get("pid") != process.pid:
                    raise RuntimeError("Test bank stopped before readiness was confirmed")
                return status
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Test bank startup exceeded the fixed readiness timeout")


def start() -> dict[str, Any]:
    """Start only the fixed test bank after P07 private setup is already staged."""
    p07_runtime.configure()
    _require_stopped_and_clear_stale()
    _require_staged_p06_migration()
    _require_port_free()

    argv = _argv()
    if not Path(argv[0]).is_file() or not os.access(argv[0], os.X_OK):
        raise RuntimeError("The frozen Granian executable is unavailable")

    process = None
    identity_value = None
    try:
        with _open_private_log() as output:
            process = subprocess.Popen(
                argv,
                cwd=APPLICATION,
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
        identity_value = _capture_identity(process, argv)
        _persist_identity(identity_value)
        return _wait_ready(process, identity_value, argv)
    except BaseException:
        if process is not None:
            _cleanup_failed_start(process, argv, identity_value)
        raise


def restore() -> dict[str, Any]:
    """Restore the production P07 entrypoint after confirming it is stopped."""
    _require_stopped_and_clear_stale()
    return p07_runtime.start()


def status() -> dict[str, Any]:
    """Read only the complete identity-backed bank status."""
    return bank.status()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "restore", "status"))
    args = parser.parse_args()
    result = {"start": start, "restore": restore, "status": status}[args.action]()
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
