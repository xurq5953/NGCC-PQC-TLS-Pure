"""Private, closed Run storage. Public reads use explicit artifact names only."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from uuid import UUID, uuid4

from profiles.tls.gateway import RUNTIME
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError

RUNS = RUNTIME / "runs"


def canonical_run_id(value: str) -> str:
    try:
        if str(UUID(value)) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError) as exc:
        raise ContractError("INVALID_ID", "Run ID must be a canonical UUID") from exc
    return value


def directory(path: Path) -> None:
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(RUNTIME):
        raise ContractError("KEY_REF_INVALID", "Run storage escaped its private boundary")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "Run directory must be owned mode0700")


def run_directory(run_id: str, *, create: bool = False) -> Path:
    path = RUNS / canonical_run_id(run_id)
    if create:
        directory(path)
        directory(path / "secrets")
    elif path.is_symlink() or path.resolve() != path or not path.is_dir():
        raise ContractError("RUN_NOT_FOUND", "Run storage is unavailable")
    return path


def read(path: Path, maximum: int = 16 * 1024 * 1024) -> bytes:
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(RUNTIME):
        raise ContractError("KEY_REF_INVALID", "File escaped Run storage")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise ContractError("KEY_REF_INVALID", "Run file type, ownership, mode or size is invalid")
        data = source.read(maximum + 1)
    if len(data) > maximum:
        raise ContractError("LIMIT_EXCEEDED", "Run artifact exceeds its bound")
    return data


def write_once(path: Path, content: bytes) -> None:
    directory(path.parent)
    if not isinstance(content, bytes) or len(content) > 64 * 1024 * 1024:
        raise ContractError("LIMIT_EXCEEDED", "Run file exceeds its bound")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as target:
        target.write(content)
        target.flush()
        os.fsync(target.fileno())


def json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def publish_json(path: Path, value: object) -> None:
    """Replace only an already owned private file, using an exclusive temporary."""
    directory(path.parent)
    if path.exists():
        read(path)
    temporary = path.with_name(path.name + ".tmp-" + uuid4().hex)
    write_once(temporary, json_bytes(value))
    try:
        temporary.replace(path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary.exists():
            temporary.unlink()


def policy(run_id: str) -> dict:
    return load_json(read(run_directory(run_id) / "experiment.json", 65536))


def cancelled(run_id: str) -> bool:
    path = run_directory(run_id) / "cancel.json"
    if not path.exists():
        return False
    if load_json(read(path, 4096)) != {"run_id": run_id, "cancel_requested": True}:
        raise ContractError("CONTENT_CONFLICT", "Run cancellation marker is invalid")
    return True


def request_cancel(run_id: str) -> None:
    path = run_directory(run_id) / "cancel.json"
    try:
        write_once(path, json_bytes({"run_id": run_id, "cancel_requested": True}))
    except FileExistsError:
        cancelled(run_id)
