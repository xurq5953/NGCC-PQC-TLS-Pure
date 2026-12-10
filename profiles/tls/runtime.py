"""Private filesystem and process helpers shared by the TLS workbench."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from native.platform_support import IS_MACOS, data_root
from tools.transport import host

# Keep the persisted credential and worker-lock location for installed instances.
RUNTIME = data_root() / "tls-payments"


def _private_file(path: Path, expected_mode: int = 0o600, *, boundary: Path | None = None) -> os.stat_result:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private file path is symlinked or escapes its declared path")
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError("private file type or owner is invalid")
    if stat.S_IMODE(info.st_mode) != expected_mode or info.st_nlink != 1:
        raise RuntimeError("private file permissions or link count is invalid")
    if boundary is not None:
        try:
            path.relative_to(boundary)
        except ValueError as exc:
            raise RuntimeError("private file is outside its declared boundary") from exc
    return info


def _private_dir(path: Path, *, boundary: Path) -> None:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private directory is symlinked or resolves outside its declared path")
    try:
        path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("private directory is outside its declared boundary") from exc
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("private directory owner or permissions are invalid")


def _ensure_private_tree(path: Path, *, boundary: Path) -> None:
    try:
        relative = path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("runtime path is outside its private root") from exc
    _private_dir(boundary, boundary=boundary.parent)
    current = boundary
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise RuntimeError("refusing symlink in the private runtime path")
        if not current.exists():
            current.mkdir(mode=0o700)
        _private_dir(current, boundary=boundary)


def credential_files() -> tuple[Path, Path]:
    """Return the owned client and internal gateway credential paths."""
    _private_dir(RUNTIME, boundary=RUNTIME.parent)
    directory = RUNTIME / "credentials"
    _private_dir(directory, boundary=RUNTIME)
    client_path = directory / "client.headers"
    internal_path = directory / "internal.token"
    _private_file(client_path, boundary=directory)
    _private_file(internal_path, boundary=directory)
    if not re.fullmatch(r"Authorization: Bearer [A-Za-z0-9_-]{40,100}\n", client_path.read_text(encoding="ascii")) or not re.fullmatch(
        r"[A-Za-z0-9_-]{40,100}", internal_path.read_text(encoding="ascii")
    ):
        raise RuntimeError("private gateway credential files are malformed")
    return client_path, internal_path


def _process_info(pid: int) -> dict[str, Any]:
    if IS_MACOS:
        return host.gateway_info(pid)
    proc = Path("/proc") / str(pid)
    fields = (proc / "stat").read_text(encoding="ascii").rpartition(")")[2].split()
    return {
        "pid": pid,
        "starttime": fields[19],
        "pgid": int(fields[2]),
        "session": int(fields[3]),
        "exe": str((proc / "exe").resolve()),
        "command": (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8"),
    }
