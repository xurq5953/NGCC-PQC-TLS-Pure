"""Process observations with the same identity fields on Linux and macOS."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from native.platform_support import IS_MACOS


def pids() -> list[int]:
    if IS_MACOS:
        import psutil

        return psutil.pids()
    return [int(item.name) for item in Path("/proc").iterdir() if item.name.isdecimal()]


def exists(pid: int) -> bool:
    if IS_MACOS:
        import psutil

        return psutil.pid_exists(pid)
    return Path(f"/proc/{pid}").exists()


def command_bytes(pid: int) -> bytes:
    if IS_MACOS:
        import psutil

        try:
            return b"\0".join(os.fsencode(arg) for arg in psutil.Process(pid).cmdline()) + b"\0"
        except psutil.NoSuchProcess as error:
            raise ProcessLookupError(pid) from error
        except psutil.AccessDenied as error:
            raise PermissionError(pid) from error
    return Path(f"/proc/{pid}/cmdline").read_bytes()


def info(pid: int) -> dict:
    if IS_MACOS:
        import psutil

        try:
            process = psutil.Process(pid)
            with process.oneshot():
                if process.status() == psutil.STATUS_ZOMBIE:
                    raise ProcessLookupError(pid)
                command = command_bytes(pid)
                return dict(
                    pid=pid,
                    pgid=os.getpgid(pid),
                    session=os.getsid(pid),
                    starttime=str(round(process.create_time() * 1_000_000)),
                    uid=process.uids().real,
                    exe=process.exe(),
                    cwd=process.cwd(),
                    command=command.replace(b"\0", b" ").decode("utf-8"),
                    command_sha256=hashlib.sha256(command).hexdigest(),
                )
        except psutil.NoSuchProcess as error:
            raise ProcessLookupError(pid) from error
        except psutil.AccessDenied as error:
            raise PermissionError(pid) from error
    proc = Path("/proc") / str(pid)
    fields = (proc / "stat").read_text().rpartition(")")[2].split()
    if fields[0] == "Z":
        raise ProcessLookupError(pid)
    command = command_bytes(pid)
    return dict(
        pid=pid,
        pgid=int(fields[2]),
        session=int(fields[3]),
        starttime=fields[19],
        uid=proc.stat().st_uid,
        exe=str((proc / "exe").resolve()),
        cwd=str((proc / "cwd").resolve()),
        command=command.replace(b"\0", b" ").decode("utf-8"),
        command_sha256=hashlib.sha256(command).hexdigest(),
    )


def gateway_info(pid: int) -> dict:
    value = info(pid)
    return {key: value[key] for key in ("pid", "starttime", "pgid", "session", "exe", "command")}


def require_no_listeners(socket_path: Path, ports: list[int]) -> None:
    """macOS lsof is read-only; absence must be proved, never inferred on error."""
    import subprocess

    for arguments in (["-nP", "-a", "-U", "--", str(socket_path)], *(["-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN"] for port in ports)):
        result = subprocess.run(["/usr/sbin/lsof", *arguments], capture_output=True, text=True, check=False)
        if result.returncode != 1 or result.stdout.strip() or result.stderr.strip():
            raise RuntimeError("Cannot prove the old gateway endpoints are unused")
