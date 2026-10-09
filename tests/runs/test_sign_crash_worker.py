"""Focused unit coverage for the fixed native-child crash stimulus."""

from __future__ import annotations

import asyncio
import json
import os
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from native.core import launcher as native_launcher
from tests.runs import sign_crash_worker as crash_worker
from tests.runs.fixtures import GateSetupError
from tools.contracts.errors import ContractError
from worker.pqc import lease as worker_lease

RUN_ID = str(uuid4())
PID = 4242
UID = os.getuid()
PROCESS_IDENTITY = {
    "pid": PID,
    "pgid": PID,
    "start_time": "987654",
    "uid": UID,
    "command_sha256": "a" * 64,
}
WORKSPACE = {"kind": "native", "path": "/private/tasks/task-test"}
EVENT = {"kind": "native", "phase": "started", "pid": PID, "pgid": PID, "monotonic_ns": 123}
VALID_MARKER = {"run_id": RUN_ID, "policy": crash_worker.MARKER_POLICY}


def _target_task() -> dict[str, Any]:
    return {
        "operation": "sign_batch",
        "message_refs": [f"message-{index}" for index in range(crash_worker.ITEM_COUNT)],
        "output_refs": [f"signature-{index}" for index in range(crash_worker.ITEM_COUNT)],
    }


def _native_task(task_id: str | None = None) -> dict[str, Any]:
    actual_task_id = str(uuid4()) if task_id is None else task_id
    return {
        "schema_version": "1.0.0",
        "task_id": actual_task_id,
        "operation": "sign_batch",
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "implementation_id": "openssl-auto",
        "key_ref": "private-key",
        "message_refs": ["message-0"],
        "signature_refs": [],
        "ciphertext_ref": None,
        "output_refs": ["signature-0"],
        "iterations": None,
    }


def _native_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "native-private"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    monkeypatch.setattr(native_launcher, "PRIVATE_ROOT", root)
    return root


def _native_workspace(root: Path, *, name: str | None = None) -> Path:
    workspace_name = f"task-{uuid4().hex}" if name is None else name
    workspace = root / workspace_name
    workspace.mkdir(mode=0o700)
    os.chmod(workspace, 0o700)
    return workspace


def _write_native_task(
    workspace: Path,
    task: dict[str, Any],
    *,
    filename_task_id: str | None = None,
    raw: bytes | None = None,
) -> Path:
    task_id = task["task_id"]
    file_task_id = task_id if filename_task_id is None else filename_task_id
    path = workspace / f"task-{file_task_id}.json"
    contents = json.dumps(task, separators=(",", ":")).encode("ascii") if raw is None else raw
    path.write_bytes(contents)
    os.chmod(path, 0o600)
    return path


def _native_child(workspace: Path, *, kind: str = "native") -> dict[str, Any]:
    return {"workspace": {"kind": kind, "path": str(workspace)}}


def test_read_child_task_reads_complete_task_from_private_native_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    task = _native_task()
    workspace = _native_workspace(root)
    task_path = _write_native_task(workspace, task)

    assert os.stat(root).st_mode & 0o777 == 0o700
    assert os.stat(workspace).st_mode & 0o777 == 0o700
    assert os.stat(task_path).st_mode & 0o777 == 0o600
    assert crash_worker._read_child_task(_native_child(workspace)) == task


def test_read_child_task_rejects_workspace_outside_private_native_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _native_root(monkeypatch, tmp_path)
    outside = tmp_path / "outside-native-root"
    outside.mkdir(mode=0o700)
    os.chmod(outside, 0o700)
    workspace = _native_workspace(outside)
    task = _native_task()
    _write_native_task(workspace, task)

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_non_native_workspace_kind(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    _write_native_task(workspace, _native_task())

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace, kind="tls-payments"))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_symlink_workspace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    target = _native_workspace(root, name="real-workspace")
    _write_native_task(target, _native_task())
    link = root / "task-symlink"
    link.symlink_to(target, target_is_directory=True)

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(link))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_workspace_with_non_private_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    _write_native_task(workspace, _native_task())
    os.chmod(workspace, 0o750)

    with pytest.raises(GateSetupError, match="PRIVATE_DIRECTORY_MODE"):
        crash_worker._read_child_task(_native_child(workspace))


def test_read_child_task_rejects_symlink_task_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task = _native_task()
    target = tmp_path / "task-target.json"
    target.write_bytes(json.dumps(task, separators=(",", ":")).encode("ascii"))
    os.chmod(target, 0o600)
    (workspace / f"task-{task['task_id']}.json").symlink_to(target)

    with pytest.raises(GateSetupError, match="PRIVATE_FILE_PATH"):
        crash_worker._read_child_task(_native_child(workspace))


def test_read_child_task_rejects_task_file_with_non_private_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task_path = _write_native_task(workspace, _native_task())
    os.chmod(task_path, 0o640)

    with pytest.raises(GateSetupError, match="PRIVATE_FILE_MODE"):
        crash_worker._read_child_task(_native_child(workspace))


def test_read_child_task_rejects_hardlinked_task_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task_path = _write_native_task(workspace, _native_task())
    os.link(task_path, workspace / "hardlink-alias.json")

    with pytest.raises(GateSetupError, match="PRIVATE_FILE_MODE"):
        crash_worker._read_child_task(_native_child(workspace))


def test_read_child_task_rejects_task_file_above_one_mibibyte(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task = _native_task()
    task_path = _write_native_task(workspace, task, raw=b"x" * (1024 * 1024 + 1))

    with pytest.raises(GateSetupError, match="PRIVATE_FILE_MODE"):
        crash_worker._read_child_task(_native_child(workspace))

    assert task_path.stat().st_size == 1024 * 1024 + 1


def test_read_child_task_rejects_duplicate_json_members(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task = _native_task()
    raw = json.dumps(task, separators=(",", ":")).encode("ascii")[:-1]
    raw += b',"task_id":"' + task["task_id"].encode("ascii") + b'"}'
    _write_native_task(workspace, task, raw=raw)

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_task_id_that_differs_from_filename_uuid(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    task = _native_task()
    other_task_id = str(uuid4())
    _write_native_task(workspace, task, filename_task_id=other_task_id)

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_multiple_task_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)
    _write_native_task(workspace, _native_task())
    _write_native_task(workspace, _native_task())

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace))

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_read_child_task_rejects_missing_task_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _native_root(monkeypatch, tmp_path)
    workspace = _native_workspace(root)

    with pytest.raises(ContractError) as caught:
        crash_worker._read_child_task(_native_child(workspace))

    assert caught.value.code == "RECOVERY_REQUIRED"


def _lease(*, identity: dict[str, Any] | None = None) -> Any:
    saved = deepcopy(PROCESS_IDENTITY if identity is None else identity)
    return type(
        "Lease",
        (),
        {
            "record": {
                "run_id": RUN_ID,
                "children": [{"identity": saved, "workspace": dict(WORKSPACE)}],
            }
        },
    )()


def _patch_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    *,
    marker: dict[str, Any] | None = VALID_MARKER,
    task: dict[str, Any] | None = None,
) -> list[int]:
    actual_task = _target_task() if task is None else task
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: marker)
    monkeypatch.setattr(crash_worker, "_read_child_task", lambda child: actual_task)
    monkeypatch.setattr(crash_worker, "_current_uid", lambda: UID)
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: deepcopy(PROCESS_IDENTITY))
    stopped: list[int] = []
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)
    return stopped


def test_exact_marked_1000_item_native_sign_child_is_stopped_once_after_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[int] = []
    call_order: list[str] = []
    lease = _lease()
    lease.record["children"] = []

    def original_observe(actual_lease: Any, event: dict[str, Any]) -> None:
        call_order.append("original")
        actual_lease.record["children"].append({"identity": deepcopy(PROCESS_IDENTITY), "workspace": dict(WORKSPACE)})

    def marker(run_id: str) -> dict[str, Any]:
        call_order.append("marker")
        assert run_id == RUN_ID
        assert lease.record["children"] == [{"identity": PROCESS_IDENTITY, "workspace": WORKSPACE}]
        return dict(VALID_MARKER)

    def task(child: dict[str, Any]) -> dict[str, Any]:
        call_order.append("task")
        assert child["identity"] == PROCESS_IDENTITY
        return _target_task()

    def stop(pid: int) -> None:
        call_order.append("stop")
        assert lease.record["children"] == [{"identity": PROCESS_IDENTITY, "workspace": WORKSPACE}]
        stopped.append(pid)

    monkeypatch.setattr(crash_worker, "_read_marker", marker)
    monkeypatch.setattr(crash_worker, "_read_child_task", task)
    monkeypatch.setattr(crash_worker, "_current_uid", lambda: UID)
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: deepcopy(PROCESS_IDENTITY))
    monkeypatch.setattr(crash_worker, "_send_stop", stop)
    observer, triggered = crash_worker.make_observer(original_observe, target_run_id=RUN_ID)

    observer(lease, dict(EVENT))

    assert call_order == ["original", "marker", "task", "stop"]
    assert stopped == [PID]
    assert triggered == {RUN_ID}


def test_unmarked_run_is_not_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch, marker=None)

    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID) is False
    assert stopped == []


def test_invalid_marker_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch, marker={"run_id": RUN_ID, "policy": "other-policy"})

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID)

    assert caught.value.code == "CONTENT_CONFLICT"
    assert stopped == []


@pytest.mark.parametrize(
    "event_change",
    (
        {"kind": "curl"},
        {"phase": "prepared"},
        {"phase": "reaped"},
    ),
)
def test_non_started_native_events_do_not_read_marker_or_signal(
    monkeypatch: pytest.MonkeyPatch,
    event_change: dict[str, str],
) -> None:
    stopped: list[int] = []
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: pytest.fail("irrelevant event must not inspect marker"))
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)
    event = dict(EVENT, **event_change)

    assert crash_worker._maybe_stop_target_child(_lease(), event, set(), target_run_id=RUN_ID) is False
    assert stopped == []


def test_unrelated_operation_and_small_cold_selftest_are_not_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    keygen = {"operation": "keygen", "message_refs": [], "output_refs": ["public-key", "private-key"]}
    one_item_selftest = {
        "operation": "sign_batch",
        "message_refs": ["selftest-message"],
        "output_refs": ["selftest-signature"],
    }
    for task in (keygen, one_item_selftest):
        with monkeypatch.context() as context:
            stopped = _patch_boundaries(context, task=task)
            assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID) is False
            assert stopped == []


@pytest.mark.parametrize(
    "task",
    (
        {"operation": "sign_batch", "message_refs": ["message"] * 999, "output_refs": ["signature"] * 1000},
        {"operation": "sign_batch", "message_refs": ["message"] * 1000, "output_refs": ["signature"] * 1001},
        {"operation": "sign_batch", "message_refs": "x" * 1000, "output_refs": ["signature"] * 1000},
        {"operation": "sign_batch", "message_refs": [""] * 1000, "output_refs": ["signature"] * 1000},
    ),
)
def test_sign_task_with_wrong_or_malformed_reference_arrays_is_not_a_target(
    monkeypatch: pytest.MonkeyPatch,
    task: dict[str, Any],
) -> None:
    stopped = _patch_boundaries(monkeypatch, task=task)

    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID) is False
    assert stopped == []


def test_event_pid_must_match_the_single_durable_child(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    event = dict(EVENT, pid=PID + 1, pgid=PID + 1)

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(_lease(), event, set(), target_run_id=RUN_ID)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert stopped == []


def test_original_observer_may_omit_an_already_exited_short_selftest(monkeypatch: pytest.MonkeyPatch) -> None:
    lease = _lease()
    lease.record["children"] = []
    stopped: list[int] = []
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: None)
    monkeypatch.setattr(crash_worker, "_read_child_task", lambda child: pytest.fail("an exited unrecorded child has no task to inspect"))
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)
    observer, triggered = crash_worker.make_observer(lambda actual_lease, event: None, target_run_id=RUN_ID)

    observer(lease, dict(EVENT))

    assert lease.record["children"] == []
    assert triggered == set()
    assert stopped == []


def test_live_child_without_durable_record_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    lease = _lease()
    lease.record["children"] = []
    stopped: list[int] = []
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: deepcopy(PROCESS_IDENTITY))
    monkeypatch.setattr(crash_worker, "_read_child_task", lambda child: pytest.fail("unregistered child cannot authorize a task read"))
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(lease, dict(EVENT), set(), target_run_id=RUN_ID)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert stopped == []


def test_exited_candidate_sign_child_is_never_counted_as_triggered(monkeypatch: pytest.MonkeyPatch) -> None:
    lease = _lease()
    lease.record["children"] = []
    stopped: list[int] = []
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: None)
    monkeypatch.setattr(crash_worker, "_read_child_task", lambda child: pytest.fail("no live process means no target task read"))
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)
    triggered: set[str] = set()

    assert crash_worker._maybe_stop_target_child(lease, dict(EVENT), triggered, target_run_id=RUN_ID) is False
    assert triggered == set()
    assert stopped == []


def test_target_that_exits_after_task_read_is_not_stopped_or_triggered(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    identities = iter((deepcopy(PROCESS_IDENTITY), None))
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: next(identities))
    triggered: set[str] = set()

    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), triggered, target_run_id=RUN_ID) is False
    assert triggered == set()
    assert stopped == []


def test_non_target_selftest_that_exits_during_task_read_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    running = True
    stopped: list[int] = []
    selftest = {"operation": "sign_batch", "message_refs": ["selftest-message"], "output_refs": ["selftest-signature"]}

    def current_identity(pid: int) -> dict[str, Any] | None:
        return deepcopy(PROCESS_IDENTITY) if running else None

    def read_selftest(child: dict[str, Any]) -> dict[str, Any]:
        nonlocal running
        running = False
        return selftest

    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))
    monkeypatch.setattr(crash_worker, "_read_child_task", read_selftest)
    monkeypatch.setattr(crash_worker, "_current_uid", lambda: UID)
    monkeypatch.setattr(crash_worker, "_current_identity", current_identity)
    monkeypatch.setattr(crash_worker, "_send_stop", stopped.append)

    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID) is False
    assert stopped == []


@pytest.mark.parametrize(
    "identity,event_change",
    (
        ({**PROCESS_IDENTITY, "uid": UID + 1}, {}),
        ({**PROCESS_IDENTITY, "pgid": PID + 1}, {}),
        (PROCESS_IDENTITY, {"pgid": PID + 1}),
    ),
)
def test_wrong_uid_or_process_group_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    identity: dict[str, Any],
    event_change: dict[str, int],
) -> None:
    stopped = _patch_boundaries(monkeypatch)
    if identity["uid"] != UID:
        monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: pytest.fail("foreign UID is rejected first"))
    event = dict(EVENT, **event_change)

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(_lease(identity=identity), event, set(), target_run_id=RUN_ID)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert stopped == []


def test_current_identity_must_match_recorded_full_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: {**PROCESS_IDENTITY, "start_time": "changed"})

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert stopped == []


def test_identity_is_rechecked_after_task_inspection_before_sigstop(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    identities = iter((deepcopy(PROCESS_IDENTITY), {**PROCESS_IDENTITY, "command_sha256": "b" * 64}))
    monkeypatch.setattr(crash_worker, "_current_identity", lambda pid: next(identities))

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), set(), target_run_id=RUN_ID)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert stopped == []


def test_one_shot_guard_prevents_a_second_child_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    triggered: set[str] = set()

    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), triggered, target_run_id=RUN_ID) is True
    assert crash_worker._maybe_stop_target_child(_lease(), dict(EVENT), triggered, target_run_id=RUN_ID) is False
    assert triggered == {RUN_ID}
    assert stopped == [PID]


def test_noncanonical_run_id_is_rejected_before_marker_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _patch_boundaries(monkeypatch)
    lease = _lease()
    lease.record["run_id"] = "{" + RUN_ID + "}"
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: pytest.fail("noncanonical ID must be rejected first"))

    with pytest.raises(ContractError) as caught:
        crash_worker._maybe_stop_target_child(lease, dict(EVENT), set(), target_run_id=RUN_ID)

    assert caught.value.code == "INVALID_ID"
    assert stopped == []


def test_strict_stdin_request_parser_accepts_only_canonical_target_and_positive_owner() -> None:
    raw = crash_worker.json.dumps({"run_id": RUN_ID, "owner_id": 321}, separators=(",", ":")).encode()

    assert crash_worker._parse_target_request(raw) == (RUN_ID, 321)


def test_main_reads_only_the_fixed_bounded_stdin_request(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import sys

    sizes: list[int] = []
    calls: list[tuple[str, int]] = []
    request = json.dumps({"run_id": RUN_ID, "owner_id": 321}, separators=(",", ":")).encode()

    class InputBuffer:
        def read(self, size: int) -> bytes:
            sizes.append(size)
            return request

    class StandardInput:
        buffer = InputBuffer()

    async def run_target(run_id: str, owner_id: int) -> set[str]:
        calls.append((run_id, owner_id))
        return {run_id}

    monkeypatch.setattr(sys, "stdin", StandardInput())
    monkeypatch.setattr(sys, "argv", ["sign_crash_worker"])
    monkeypatch.setattr(crash_worker, "_run_once", run_target)

    assert crash_worker.main() == 0
    assert sizes == [crash_worker.MAX_TARGET_REQUEST_BYTES + 1]
    assert calls == [(RUN_ID, 321)]


def test_main_rejects_all_cli_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setattr(sys, "argv", ["sign_crash_worker", "--run-id", RUN_ID])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda size: pytest.fail("CLI override must stop before stdin"))))

    assert crash_worker.main() == 2


@pytest.mark.parametrize(
    "raw",
    (
        b"[]",
        b'{"run_id":"' + RUN_ID.encode() + b'"}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":321,"extra":true}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":321,"owner_id":322}',
        b'{"run_id":"{' + RUN_ID.encode() + b'}","owner_id":321}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":true}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":0}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":-1}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":"321"}',
        b'{"run_id":"' + RUN_ID.encode() + b'","owner_id":NaN}',
        b"\xff",
        b" " * (crash_worker.MAX_TARGET_REQUEST_BYTES + 1),
    ),
)
def test_strict_stdin_request_parser_rejects_ambiguous_or_unbounded_input(raw: bytes) -> None:
    with pytest.raises(ContractError):
        crash_worker._parse_target_request(raw)


def test_observer_never_inspects_another_runs_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    lease = _lease()
    lease.record["run_id"] = str(uuid4())
    original_calls: list[str] = []
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: pytest.fail("other Run marker must not be read"))
    observer, triggered = crash_worker.make_observer(
        lambda actual_lease, event: original_calls.append("original"),
        target_run_id=RUN_ID,
    )

    observer(lease, dict(EVENT))

    assert original_calls == ["original"]
    assert triggered == set()


def _private_run_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    runs = tmp_path / "runs"
    runs.mkdir(mode=0o700)
    os.chmod(runs, 0o700)

    def ensure_private_directory(path: Path) -> None:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)

    monkeypatch.setattr(worker_lease.files, "RUNS", runs)
    monkeypatch.setattr(worker_lease.files, "directory", ensure_private_directory)
    return runs


def test_no_recovery_lease_refuses_existing_active_record_without_reading_or_removing_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runs = _private_run_directory(monkeypatch, tmp_path)
    active_path = runs / "active-worker.json"
    active_path.write_bytes(b"preserve existing worker record")
    lease_type = crash_worker._no_recovery_lease_type(worker_lease.SingleWorkerLease)
    lease = lease_type()

    with pytest.raises(ContractError) as caught:
        with lease:
            pytest.fail("existing worker record must block entry")

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert active_path.read_bytes() == b"preserve existing worker record"
    assert lease.fd is None


def test_no_recovery_lease_refuses_a_busy_owned_worker_lock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import fcntl

    runs = _private_run_directory(monkeypatch, tmp_path)
    lock_path = runs / "worker.lock"
    lock_path.touch(mode=0o600)
    os.chmod(lock_path, 0o600)
    held = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lease_type = crash_worker._no_recovery_lease_type(worker_lease.SingleWorkerLease)
    lease = lease_type()
    try:
        with pytest.raises(ContractError) as caught:
            with lease:
                pytest.fail("a busy worker lock must block entry")
        assert caught.value.code == "INVALID_STATE_TRANSITION"
        assert lease.fd is None
    finally:
        fcntl.flock(held, fcntl.LOCK_UN)
        os.close(held)


class _FakeQuery:
    def __init__(self, filters: dict[str, Any], rows: list[dict[str, Any]], events: list[Any]):
        self.filters = filters
        self.rows = rows
        self.events = events

    async def exists(self) -> bool:
        self.events.append(("active-exists", self.filters))
        return False

    def limit(self, count: int) -> _FakeQuery:
        self.events.append(("limit", count))
        return self

    async def values(self, *fields: str) -> list[dict[str, Any]]:
        self.events.append(("values", fields, self.filters))
        if self.filters.get("state__in"):
            return []
        return self.rows


def test_fixed_worker_executes_only_exact_owner_run_without_global_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    other_run = str(uuid4())
    events: list[Any] = []
    queued = [
        {"run_id": UUID(RUN_ID), "state": "QUEUED", "owner_id": "321"},
        {"run_id": UUID(other_run), "state": "QUEUED", "owner_id": "999"},
    ]

    class FakeRunMetadata:
        @staticmethod
        def filter(**filters: Any) -> _FakeQuery:
            events.append(("filter", filters))
            if filters.get("state__in"):
                return _FakeQuery(filters, [], events)
            exact = [row for row in queued if row["run_id"] == filters.get("run_id") and row["owner_id"] == filters.get("owner_id") and row["state"] == filters.get("state")]
            return _FakeQuery(filters, exact[:1], events)

    class FakeLease:
        previous = None
        record = None

        def __enter__(self) -> FakeLease:
            events.append("lease-enter")
            return self

        def __exit__(self, *args: Any) -> None:
            events.append("lease-exit")

        def observe(self, event: dict[str, Any]) -> None:
            events.append("original-observe")

    class FakeTortoise:
        @staticmethod
        async def init(*, config: Any) -> None:
            events.append(("db-init", config))

        @staticmethod
        async def close_connections() -> None:
            events.append("db-close")

    class FakeRepository:
        @staticmethod
        async def set_state(run_id: str, state: str) -> None:
            events.append(("set-state", run_id, state))

        @staticmethod
        async def claim_next(lease: Any) -> None:
            pytest.fail("fixed crash worker must never claim the global FIFO")

    async def execute(lease: Any, run_id: str, stop: Any) -> None:
        events.append(("execute", run_id, lease, stop.is_set()))

    components = crash_worker._ExecutionComponents(
        tortoise=FakeTortoise,
        app_settings=SimpleNamespace(TORTOISE_ORM={"connection": "owned"}),
        run_metadata=FakeRunMetadata,
        repository=FakeRepository,
        execute=execute,
        lease_type=FakeLease,
    )
    monkeypatch.setattr(crash_worker, "_load_execution_components", lambda: components)
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))

    triggered = asyncio.run(crash_worker._run_once(RUN_ID, 321))

    assert triggered == set()
    assert ("set-state", RUN_ID, "PREFLIGHT") in events
    assert any(event[0] == "execute" and event[1] == RUN_ID for event in events if isinstance(event, tuple))
    assert ("filter", {"run_id": UUID(RUN_ID), "owner_id": "321", "state": "QUEUED"}) in events
    assert ("limit", 1) in events
    assert "db-close" in events


def test_active_run_blocks_fixed_target_before_queue_lookup_or_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[Any] = []

    class ActiveQuery:
        async def exists(self) -> bool:
            events.append("active-exists")
            return True

        def limit(self, count: int) -> ActiveQuery:
            pytest.fail("active Run must stop before target lookup")

    class FakeRunMetadata:
        @staticmethod
        def filter(**filters: Any) -> ActiveQuery:
            assert filters == {"state__in": crash_worker.ACTIVE_RUN_STATES}
            events.append("active-filter")
            return ActiveQuery()

    class FakeLease:
        previous = None
        record = None

        def __enter__(self) -> FakeLease:
            events.append("lease-enter")
            return self

        def __exit__(self, *args: Any) -> None:
            events.append("lease-exit")

        def observe(self, event: dict[str, Any]) -> None:
            return None

    class FakeTortoise:
        @staticmethod
        async def init(*, config: Any) -> None:
            events.append("db-init")

        @staticmethod
        async def close_connections() -> None:
            events.append("db-close")

    components = crash_worker._ExecutionComponents(
        tortoise=FakeTortoise,
        app_settings=SimpleNamespace(TORTOISE_ORM={}),
        run_metadata=FakeRunMetadata,
        repository=SimpleNamespace(set_state=lambda *args: pytest.fail("active Run cannot transition target")),
        execute=lambda *args: pytest.fail("active Run cannot execute target"),
        lease_type=FakeLease,
    )
    monkeypatch.setattr(crash_worker, "_load_execution_components", lambda: components)
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: pytest.fail("active Run must stop before marker"))

    with pytest.raises(ContractError) as caught:
        asyncio.run(crash_worker._run_once(RUN_ID, 321))

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert events == ["db-init", "lease-enter", "active-filter", "active-exists", "lease-exit", "db-close"]


@pytest.mark.parametrize("lease_field", ("previous", "record"))
def test_in_memory_lease_state_blocks_target_before_database_claim(
    monkeypatch: pytest.MonkeyPatch,
    lease_field: str,
) -> None:
    events: list[str] = []

    class FakeLease:
        def __init__(self) -> None:
            self.previous = object() if lease_field == "previous" else None
            self.record = object() if lease_field == "record" else None

        def __enter__(self) -> FakeLease:
            return self

        def __exit__(self, *args: Any) -> None:
            events.append("lease-exit")

        def observe(self, event: dict[str, Any]) -> None:
            return None

    class FakeTortoise:
        @staticmethod
        async def init(*, config: Any) -> None:
            events.append("db-init")

        @staticmethod
        async def close_connections() -> None:
            events.append("db-close")

    class NoDatabaseClaim:
        @staticmethod
        def filter(**filters: Any) -> Any:
            pytest.fail("lease state must be checked before active-Run or target queries")

    components = crash_worker._ExecutionComponents(
        tortoise=FakeTortoise,
        app_settings=SimpleNamespace(TORTOISE_ORM={}),
        run_metadata=NoDatabaseClaim,
        repository=SimpleNamespace(set_state=lambda *args: pytest.fail("lease state forbids state change")),
        execute=lambda *args: pytest.fail("lease state forbids execution"),
        lease_type=FakeLease,
    )
    monkeypatch.setattr(crash_worker, "_load_execution_components", lambda: components)

    with pytest.raises(ContractError) as caught:
        asyncio.run(crash_worker._run_once(RUN_ID, 321))

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert events == ["db-init", "lease-exit", "db-close"]


@pytest.mark.parametrize(
    "row",
    (
        {"run_id": UUID(str(uuid4())), "state": "QUEUED", "owner_id": "321"},
        {"run_id": UUID(RUN_ID), "state": "QUEUED", "owner_id": "999"},
        {"run_id": UUID(RUN_ID), "state": "RUNNING", "owner_id": "321"},
    ),
)
def test_target_metadata_mismatch_never_changes_state_or_executes(monkeypatch: pytest.MonkeyPatch, row: dict[str, Any]) -> None:
    events: list[Any] = []

    class FakeRunMetadata:
        @staticmethod
        def filter(**filters: Any) -> _FakeQuery:
            return _FakeQuery(filters, [] if filters.get("state__in") else [row], events)

    class FakeLease:
        previous = None
        record = None

        def __enter__(self) -> FakeLease:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def observe(self, event: dict[str, Any]) -> None:
            return None

    class FakeTortoise:
        @staticmethod
        async def init(*, config: Any) -> None:
            return None

        @staticmethod
        async def close_connections() -> None:
            events.append("db-close")

    class FakeRepository:
        @staticmethod
        async def set_state(run_id: str, state: str) -> None:
            events.append(("state", state))

    async def execute(*args: Any) -> None:
        events.append("execute")

    components = crash_worker._ExecutionComponents(
        tortoise=FakeTortoise,
        app_settings=SimpleNamespace(TORTOISE_ORM={}),
        run_metadata=FakeRunMetadata,
        repository=FakeRepository,
        execute=execute,
        lease_type=FakeLease,
    )
    monkeypatch.setattr(crash_worker, "_load_execution_components", lambda: components)
    monkeypatch.setattr(crash_worker, "_read_marker", lambda run_id: dict(VALID_MARKER))

    with pytest.raises(ContractError) as caught:
        asyncio.run(crash_worker._run_once(RUN_ID, 321))

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert "db-close" in events
    assert not any(isinstance(event, tuple) and event[0] == "state" for event in events)
    assert "execute" not in events
