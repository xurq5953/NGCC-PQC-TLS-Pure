"""Recoverable public inputs. Linux atomic no-replace publication, no secret repair."""

from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
from uuid import uuid4

from app.business.pqc.domain.models import ExperimentCase
from app.business.pqc.orchestration import runtime_files as files
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError

from .matrix import canonical_bytes


def ensure_json(path: Path, value: object) -> None:
    files.directory(path.parent)
    temporary = path.with_name(path.name + ".projection-" + uuid4().hex)
    files.write_once(temporary, canonical_bytes(value))
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        # renameat2(RENAME_NOREPLACE) is atomic on the bound Linux filesystem;
        # a crash cannot leave an extra hardlink that invalidates owned reads.
        result = libc.renameat2(-100, os.fsencode(temporary), -100, os.fsencode(path), 1)
        if result != 0 and ctypes.get_errno() != errno.EEXIST:
            raise OSError(ctypes.get_errno(), "public input publication failed")
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary.exists():
            temporary.unlink()
    try:
        actual = load_json(files.read(path))
    except (OSError, ValueError) as error:
        raise ContractError("CONTENT_CONFLICT", "Saved public input is invalid; preserved for inspection") from error
    if canonical_bytes(actual) != canonical_bytes(value):
        raise ContractError("CONTENT_CONFLICT", "Saved public input differs from the database snapshot; preserved for inspection")


def ensure_case_inputs(case: ExperimentCase) -> None:
    root = files.run_directory(str(case.planned_run_id), create=True)
    ensure_json(root / "config.json", case.run_config_snapshot)
    ensure_json(root / "experiment.json", case.execution_metadata_snapshot)
