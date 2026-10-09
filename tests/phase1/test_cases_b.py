"""Focused unit sentinels for P09 lane-B recovery boundaries."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest

from tools.contracts.errors import ContractError
from worker.pqc import lease as worker_lease


def test_live_worker_record_refuses_recovery_after_own_flock_release(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A still-live recorded owner cannot be recovered merely because flock is free."""
    runtime_root = tmp_path / "private-runtime"
    runs_root = runtime_root / "runs"
    runtime_root.mkdir(mode=0o700)
    os.chmod(runtime_root, 0o700)
    monkeypatch.setattr(worker_lease.files, "RUNTIME", runtime_root)
    monkeypatch.setattr(worker_lease.files, "RUNS", runs_root)

    def forbidden_recovery(_saved: dict) -> None:
        pytest.fail("a live-worker refusal must happen before recovery discovery or cleanup")

    monkeypatch.setattr(worker_lease, "discover_prepared", forbidden_recovery)
    monkeypatch.setattr(worker_lease, "stop_previous_child", forbidden_recovery)
    monkeypatch.setattr(worker_lease, "cleanup_workspaces", forbidden_recovery)

    run_id = str(uuid4())
    owner = worker_lease.SingleWorkerLease()
    owner.__enter__()
    owner_identity = owner.owner
    owner.begin(run_id)
    active_path = runs_root / "active-worker.json"
    original = active_path.read_bytes()
    # Release just this test object's normal flock descriptor; deliberately do
    # not call clear(), so the authentic current PID remains in active metadata.
    owner.__exit__(None, None, None)

    contender = worker_lease.SingleWorkerLease()
    with pytest.raises(ContractError) as caught:
        contender.__enter__()

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert active_path.read_bytes() == original
    saved = worker_lease.files.load_json(original)
    assert saved == {
        "worker": owner_identity,
        "run_id": run_id,
        "children": [],
        "workspaces": [],
        "pending_launches": [],
    }
    assert worker_lease.identity(owner_identity["pid"]) == owner_identity
    assert owner.fd is None
    assert contender.fd is None
