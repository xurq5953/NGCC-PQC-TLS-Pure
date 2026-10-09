"""Fixed G05 worker that pauses only its marked 1000-item native sign child."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from tools.contracts.errors import ContractError

MARKER_NAME = "gate-native-stop.json"
MARKER_POLICY = "stop-first-sign-start-v1"
ITEM_COUNT = 1000
MAX_TARGET_REQUEST_BYTES = 4096
ACTIVE_RUN_STATES = ("PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")
_IDENTITY_KEYS = {"pid", "pgid", "start_time", "uid", "command_sha256"}
_TASK_KEYS = {
    "schema_version",
    "task_id",
    "operation",
    "algorithm_id",
    "parameter_set_id",
    "implementation_id",
    "key_ref",
    "message_refs",
    "signature_refs",
    "ciphertext_ref",
    "output_refs",
    "iterations",
}
_WORKSPACE_KEYS = {"kind", "path"}


def _parse_target_request(raw: bytes) -> tuple[str, int]:
    if type(raw) is not bytes or len(raw) > MAX_TARGET_REQUEST_BYTES:
        raise ContractError("LIMIT_EXCEEDED", "Native test request exceeds its fixed bound")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ContractError("INVALID_ID", "Native test request contains a duplicate member")
            result[key] = value
        return result

    try:
        document = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON number")),
        )
    except ContractError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ContractError("INVALID_ID", "Native test request is not strict UTF-8 JSON") from exc
    if type(document) is not dict or set(document) != {"run_id", "owner_id"}:
        raise ContractError("INVALID_ID", "Native test request has an invalid shape")
    run_id = _canonical_run_id(document.get("run_id"))
    owner_id = document.get("owner_id")
    if type(owner_id) is not int or owner_id <= 0:
        raise ContractError("INVALID_ID", "Native test request requires a positive integer owner ID")
    return run_id, owner_id


def _canonical_run_id(value: object) -> str:
    if type(value) is not str:
        raise ContractError("INVALID_ID", "Native test marker requires a canonical Run ID")
    try:
        parsed = str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ContractError("INVALID_ID", "Native test marker requires a canonical Run ID") from exc
    if parsed != value:
        raise ContractError("INVALID_ID", "Native test marker requires a canonical Run ID")
    return value


def _read_marker(run_id: str) -> dict[str, Any] | None:
    from app.business.pqc.orchestration import runtime_files
    from tests.runs.fixtures import _strict_json

    path = runtime_files.run_directory(run_id) / MARKER_NAME
    try:
        raw = runtime_files.read(path, 4096)
    except FileNotFoundError:
        return None
    try:
        marker = _strict_json(raw)
    except Exception as exc:
        raise ContractError("CONTENT_CONFLICT", "Native test marker is invalid") from exc
    if not isinstance(marker, dict) or marker != {"run_id": run_id, "policy": MARKER_POLICY}:
        raise ContractError("CONTENT_CONFLICT", "Native test marker does not match its owned Run")
    return marker


def _read_child_task(child: dict[str, Any]) -> dict[str, Any]:
    from native.core.launcher import PRIVATE_ROOT
    from tests.runs.fixtures import _private_directory, _private_file, _strict_json

    workspace_value = child.get("workspace")
    if not isinstance(workspace_value, dict) or set(workspace_value) != _WORKSPACE_KEYS:
        raise ContractError("RECOVERY_REQUIRED", "Native test child workspace is malformed")
    if workspace_value.get("kind") != "native" or type(workspace_value.get("path")) is not str:
        raise ContractError("RECOVERY_REQUIRED", "Native test child workspace is not controlled")
    workspace = Path(workspace_value["path"])
    if not workspace.is_absolute() or workspace.is_symlink() or workspace.resolve(strict=True) != workspace or workspace.parent != PRIVATE_ROOT:
        raise ContractError("RECOVERY_REQUIRED", "Native test child workspace escaped its fixed root")
    _private_directory(workspace, PRIVATE_ROOT)
    task_files = sorted(workspace.glob("task-*.json"))
    if len(task_files) != 1:
        raise ContractError("RECOVERY_REQUIRED", "Native test workspace must contain one task file")
    raw = _private_file(task_files[0], PRIVATE_ROOT, maximum=1024 * 1024)
    try:
        task = _strict_json(raw)
    except Exception as exc:
        raise ContractError("RECOVERY_REQUIRED", "Native test task file is invalid") from exc
    if not isinstance(task, dict) or set(task) != _TASK_KEYS:
        raise ContractError("RECOVERY_REQUIRED", "Native test task shape is invalid")
    task_id = task.get("task_id")
    try:
        canonical_task_id = str(UUID(task_id)) if type(task_id) is str else None
    except (ValueError, TypeError, AttributeError):
        canonical_task_id = None
    if canonical_task_id is None or type(task_id) is not str or canonical_task_id != task_id or task_files[0].name != f"task-{task_id}.json":
        raise ContractError("RECOVERY_REQUIRED", "Native test task ID differs from its private file")
    return task


def _current_identity(pid: int) -> dict[str, Any] | None:
    from worker.pqc.lease import identity

    return identity(pid)


def _current_uid() -> int:
    return os.getuid()


def _send_stop(pid: int) -> None:
    os.kill(pid, signal.SIGSTOP)


def _recorded_child(lease: Any, event: dict[str, Any]) -> dict[str, Any] | None:
    record = getattr(lease, "record", None)
    if not isinstance(record, dict):
        raise ContractError("RECOVERY_REQUIRED", "Native test observer has no active Run lease")
    event_pid = event.get("pid")
    event_pgid = event.get("pgid")
    if type(event_pid) is not int or event_pid <= 0 or type(event_pgid) is not int or event_pgid <= 0:
        raise ContractError("RECOVERY_REQUIRED", "Native test observer has an invalid child PID")
    children = record.get("children")
    if not isinstance(children, list):
        raise ContractError("RECOVERY_REQUIRED", "Native test observer has no durable child list")
    matches = [child for child in children if isinstance(child, dict) and isinstance(child.get("identity"), dict) and child["identity"].get("pid") == event_pid]
    if not matches:
        # A very short native child may exit before started_child can durably
        # register it. This is ordinary for bootstrap selftests; it cannot be
        # the gate's stopped target because there is no live owned PID to stop.
        if _current_identity(event_pid) is None:
            return None
        raise ContractError("RECOVERY_REQUIRED", "Live native child has no durable lease record")
    if len(matches) != 1 or set(matches[0]) != {"identity", "workspace"}:
        raise ContractError("RECOVERY_REQUIRED", "Native test child was not recorded exactly once")
    child = matches[0]
    saved = child.get("identity")
    if not isinstance(saved, dict) or set(saved) != _IDENTITY_KEYS:
        raise ContractError("RECOVERY_REQUIRED", "Native test child identity is incomplete")
    if (
        type(saved.get("pid")) is not int
        or type(saved.get("pgid")) is not int
        or type(saved.get("uid")) is not int
        or type(saved.get("start_time")) is not str
        or type(saved.get("command_sha256")) is not str
        or saved["pid"] != event_pid
        or saved["pgid"] != event_pgid
        or saved["pid"] != saved["pgid"]
        or saved["uid"] != _current_uid()
    ):
        raise ContractError("RECOVERY_REQUIRED", "Native test child identity is not owned")
    current = _current_identity(saved["pid"])
    if current is None:
        return None
    if current != saved:
        raise ContractError("RECOVERY_REQUIRED", "Native test child identity changed")
    return child


def _is_target_sign_task(task: dict[str, Any]) -> bool:
    if task.get("operation") != "sign_batch":
        return False

    messages = task.get("message_refs")
    outputs = task.get("output_refs")
    if not isinstance(messages, list) or not isinstance(outputs, list):
        return False
    if len(messages) != ITEM_COUNT or len(outputs) != ITEM_COUNT:
        return False
    return all(type(ref) is str and bool(ref) for ref in (*messages, *outputs))


def _maybe_stop_target_child(
    lease: Any,
    event: dict[str, Any],
    triggered_runs: set[str],
    *,
    target_run_id: str,
) -> bool:
    if event.get("kind") != "native" or event.get("phase") != "started":
        return False

    record = getattr(lease, "record", None)
    if not isinstance(record, dict):
        raise ContractError("RECOVERY_REQUIRED", "Native test observer has no active Run lease")
    run_id = _canonical_run_id(record.get("run_id"))
    fixed_run_id = _canonical_run_id(target_run_id)
    if run_id != fixed_run_id:
        return False
    marker = _read_marker(run_id)
    if marker is None:
        return False
    if marker != {"run_id": run_id, "policy": MARKER_POLICY}:
        raise ContractError("CONTENT_CONFLICT", "Native test marker does not match its owned Run")
    if run_id in triggered_runs:
        return False

    child = _recorded_child(lease, event)
    if child is None:
        return False
    task = _read_child_task(child)
    # Registry cold-start selftests and the per-Run keygen are real child
    # processes too. Only the marked Run's exact 1000-message sign task is a
    # target; other legitimate operations continue normally.
    if not _is_target_sign_task(task):
        return False

    identity = child["identity"]
    current = _current_identity(identity["pid"])
    if current is None:
        return False
    if current != identity:
        raise ContractError("RECOVERY_REQUIRED", "Native test child identity changed before SIGSTOP")
    triggered_runs.add(run_id)
    try:
        _send_stop(identity["pid"])
    except OSError as exc:
        raise ContractError("RECOVERY_REQUIRED", "Could not stop the exact marked native child") from exc
    return True


def make_observer(
    original_observe: Callable[[Any, dict[str, Any]], None],
    *,
    target_run_id: str,
) -> tuple[Callable[[Any, dict[str, Any]], None], set[str]]:
    """Wrap the real observer, inspecting only the fixed target Run."""
    fixed_run_id = _canonical_run_id(target_run_id)
    triggered_runs: set[str] = set()

    def observe(lease: Any, event: dict[str, Any]) -> None:
        original_observe(lease, event)
        record = getattr(lease, "record", None)
        if isinstance(record, dict) and record.get("run_id") == fixed_run_id:
            _maybe_stop_target_child(lease, event, triggered_runs, target_run_id=fixed_run_id)

    return observe, triggered_runs


def _no_recovery_lease_type(base_lease: type) -> type:
    """Use the original lease methods but never recover another worker's record."""

    class NoRecoveryLease(base_lease):
        def __enter__(self) -> Any:
            import fcntl

            from app.business.pqc.orchestration import runtime_files

            runtime_files.directory(runtime_files.RUNS)
            lock_path = runtime_files.RUNS / "worker.lock"
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                    raise ContractError("KEY_REF_INVALID", "Worker lease file is not owned private storage")
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                raise ContractError("INVALID_STATE_TRANSITION", "Another worker owns the single execution slot") from None
            except BaseException:
                os.close(fd)
                raise
            self.fd = fd
            try:
                if os.path.lexists(self.active_path):
                    raise ContractError("RECOVERY_REQUIRED", "Existing worker record requires recovery before this fixed test Run")
                return self
            except BaseException:
                self.__exit__(None, None, None)
                raise

    return NoRecoveryLease


@dataclass(frozen=True)
class _ExecutionComponents:
    tortoise: Any
    app_settings: Any
    run_metadata: Any
    repository: Any
    execute: Callable[[Any, str, threading.Event], Any]
    lease_type: type


def _load_execution_components() -> _ExecutionComponents:
    from worker.pqc import engine
    from worker.pqc.lease import SingleWorkerLease

    return _ExecutionComponents(
        tortoise=engine.Tortoise,
        app_settings=engine.APP_SETTINGS,
        run_metadata=engine.RunMetadata,
        repository=engine.repository,
        execute=engine.execute,
        lease_type=_no_recovery_lease_type(SingleWorkerLease),
    )


async def _run_once(run_id: str, owner_id: int) -> set[str]:
    fixed_run_id = _canonical_run_id(run_id)
    if type(owner_id) is not int or owner_id <= 0:
        raise ContractError("INVALID_ID", "Native test request requires a positive integer owner ID")
    components = _load_execution_components()
    triggered_runs: set[str] = set()
    try:
        await components.tortoise.init(config=components.app_settings.TORTOISE_ORM)
        with components.lease_type() as lease:
            if lease.previous is not None or lease.record is not None:
                raise ContractError("RECOVERY_REQUIRED", "Existing worker record requires explicit recovery")
            if await components.run_metadata.filter(state__in=ACTIVE_RUN_STATES).exists():
                raise ContractError("RECOVERY_REQUIRED", "Another active Run requires recovery before this fixed Run")
            rows = (
                await components.run_metadata
                .filter(
                    run_id=UUID(fixed_run_id),
                    owner_id=str(owner_id),
                    state="QUEUED",
                )
                .limit(1)
                .values("run_id", "state", "owner_id")
            )
            if (
                not isinstance(rows, list)
                or len(rows) != 1
                or not isinstance(rows[0], dict)
                or set(rows[0]) != {"run_id", "state", "owner_id"}
                or str(rows[0]["run_id"]) != fixed_run_id
                or rows[0]["state"] != "QUEUED"
                or rows[0]["owner_id"] != str(owner_id)
            ):
                raise ContractError("RECOVERY_REQUIRED", "Fixed target Run is not queued for this owner")
            marker = _read_marker(fixed_run_id)
            if marker != {"run_id": fixed_run_id, "policy": MARKER_POLICY}:
                raise ContractError("CONTENT_CONFLICT", "Native test marker does not match its fixed target Run")

            original_observe = components.lease_type.observe
            observer, triggered_runs = make_observer(original_observe, target_run_id=fixed_run_id)
            components.lease_type.observe = observer
            try:
                await components.repository.set_state(fixed_run_id, "PREFLIGHT")
                await components.execute(lease, fixed_run_id, threading.Event())
            finally:
                components.lease_type.observe = original_observe
        return triggered_runs
    finally:
        await components.tortoise.close_connections()


def main() -> int:
    if len(sys.argv) != 1:
        return 2
    try:
        request = sys.stdin.buffer.read(MAX_TARGET_REQUEST_BYTES + 1)
        run_id, owner_id = _parse_target_request(request)
    except ContractError:
        return 2
    triggered_runs = asyncio.run(_run_once(run_id, owner_id))
    return 0 if run_id in triggered_runs else 3


if __name__ == "__main__":
    raise SystemExit(main())
