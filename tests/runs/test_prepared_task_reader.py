"""Focused coverage for reading a prepared native keygen task at G05."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from native.core import launcher as native_launcher
from tests.runs import sign_crash_worker
from tools.contracts.errors import ContractError


def _private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _keygen_task() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "task_id": str(uuid4()),
        "operation": "keygen",
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "implementation_id": "openssl-auto",
        "key_ref": None,
        "message_refs": [],
        "signature_refs": [],
        "ciphertext_ref": None,
        "output_refs": ["public-key-output", "private-key-output"],
        "iterations": None,
    }


def _write_prepared_task(workspace: Path, task: dict[str, Any]) -> Path:
    path = workspace / f"task-{task['task_id']}.json"
    path.write_bytes(json.dumps(task, separators=(",", ":")).encode("ascii"))
    os.chmod(path, 0o600)
    return path


def _prepared_child(workspace: Path) -> dict[str, Any]:
    return {
        "workspace": {"kind": "native", "path": str(workspace)},
        "command_sha256": "a" * 64,
    }


def test_prepared_keygen_task_reads_from_controlled_native_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    native_root = tmp_path / "runtime" / "native"
    _private_directory(native_root)
    monkeypatch.setattr(native_launcher, "PRIVATE_ROOT", native_root)
    workspace = native_root / f"task-{uuid4().hex}"
    _private_directory(workspace)
    task = _keygen_task()
    task_path = _write_prepared_task(workspace, task)

    assert native_root.stat().st_mode & 0o777 == 0o700
    assert workspace.stat().st_mode & 0o777 == 0o700
    assert task_path.stat().st_mode & 0o777 == 0o600
    assert sign_crash_worker._read_child_task(_prepared_child(workspace)) == task


def test_prepared_keygen_task_rejects_tls_call_workspace_even_with_private_modes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runtime = tmp_path / "runtime"
    native_root = runtime / "native"
    call_root = runtime / "tls-payments" / "transport" / "calls"
    _private_directory(native_root)
    _private_directory(call_root)
    monkeypatch.setattr(native_launcher, "PRIVATE_ROOT", native_root)
    workspace = call_root / f"{uuid4().hex}"
    _private_directory(workspace)
    task = _keygen_task()
    task_path = _write_prepared_task(workspace, task)
    prepared = _prepared_child(workspace)

    assert workspace.stat().st_mode & 0o777 == 0o700
    assert task_path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ContractError) as caught:
        sign_crash_worker._read_child_task(prepared)

    assert caught.value.code == "RECOVERY_REQUIRED"
