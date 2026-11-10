"""Shared existing exact-identity process recovery; no application imports."""

from __future__ import annotations

import hashlib
import os
import signal
import time
from pathlib import Path

from native.core.process_control import _live_group
from native.platform_support import IS_MACOS
from tools.contracts.errors import ContractError

from .host import info


def identity(pid: int) -> dict | None:
    if IS_MACOS:
        try:
            value = info(pid)
            return {"pid": pid, "pgid": value["pgid"], "start_time": value["starttime"], "uid": value["uid"], "command_sha256": value["command_sha256"]}
        except (OSError, ValueError):
            return None
    root = Path("/proc") / str(pid)
    try:
        raw = (root / "stat").read_text()
        fields = raw[raw.rfind(")") + 2 :].split()
        if fields[0] == "Z":
            return None
        return dict(pid=pid, pgid=int(fields[2]), start_time=fields[19], uid=root.stat().st_uid, command_sha256=hashlib.sha256((root / "cmdline").read_bytes()).hexdigest())
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, IndexError):
        return None


def stop_previous_child(child: dict) -> None:
    """Only an exact recorded child leader may authorize group termination."""
    saved = child["identity"]
    pgid = saved["pgid"]
    if not _live_group(pgid):
        return
    if saved["pid"] != pgid or saved["uid"] != os.getuid() or identity(saved["pid"]) != saved:
        raise ContractError("RECOVERY_REQUIRED", "Live previous group lacks its recorded owned leader identity")
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 5
    while _live_group(pgid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _live_group(pgid):
        # The same group remains allocated while any original member lives.
        # If its leader survives, it must still have the recorded identity.
        live_leader = identity(saved["pid"])
        if live_leader is not None and live_leader != saved:
            raise ContractError("RECOVERY_REQUIRED", "Previous group leader identity changed during shutdown")
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            return
    deadline = time.monotonic() + 5
    while _live_group(pgid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _live_group(pgid):
        raise ContractError("RECOVERY_REQUIRED", "Owned previous group remains executing after bounded shutdown")
