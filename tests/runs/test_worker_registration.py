"""Unit coverage for exact fixed-worker process registration."""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from tests.runs import fixtures, gates

PID = 48123
FIXED_ARGV = ["fixed-worker", "--wait-for-input"]
EXPECTED_COMMAND_SHA256 = hashlib.sha256(b"\0".join(os.fsencode(value) for value in FIXED_ARGV) + b"\0").hexdigest()
EMPTY_COMMAND_SHA256 = hashlib.sha256(b"").hexdigest()
INHERITED_COMMAND_SHA256 = hashlib.sha256(b"launcher\0--inherited\0").hexdigest()
WRONG_COMMAND_SHA256 = hashlib.sha256(b"different\0fixed-command\0").hexdigest()


def _identity(**changes: Any) -> dict[str, Any]:
    identity = {
        "pid": PID,
        "pgid": PID,
        "start_time": "987654321",
        "uid": os.getuid(),
        "command_sha256": EXPECTED_COMMAND_SHA256,
    }
    identity.update(changes)
    return identity


@pytest.fixture
def isolated_worker_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]]:
    workers: dict[int, gates.OwnedWorker] = {}
    identities: list[dict[str, Any]] = []
    monkeypatch.setattr(gates, "_OWNED_WORKERS", workers)
    monkeypatch.setattr(gates, "_OWNED_WORKER_IDENTITIES", identities)
    return workers, identities


@pytest.fixture
def isolated_unregistered_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> dict[int, tuple[Any, str]]:
    workers: dict[int, tuple[Any, str]] = {}
    monkeypatch.setattr(gates, "_UNREGISTERED_WORKERS", workers)
    return workers


class _FakeStdin:
    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


class _FakeProcess:
    def __init__(self, *, returncode: int | None = None, wait_mode: str = "exit") -> None:
        self.pid = PID
        self.returncode = returncode
        self.stdin = _FakeStdin()
        self.wait_mode = wait_mode
        self.wait_calls = 0
        self.kill_calls = 0

    async def wait(self) -> int:
        self.wait_calls += 1
        if self.wait_mode == "timeout":
            raise asyncio.TimeoutError
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.kill_calls += 1


def _patch_cleanup_runtime_files(monkeypatch: pytest.MonkeyPatch, runs_path: Path) -> None:
    orchestration = ModuleType("app.business.pqc.orchestration")
    orchestration.runtime_files = SimpleNamespace(RUNS=runs_path)
    monkeypatch.setitem(sys.modules, "app.business.pqc.orchestration", orchestration)


async def _no_sleep(_: float) -> None:
    return None


def test_empty_and_inherited_command_hashes_wait_for_exact_fixed_argv(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, recorded = isolated_worker_registry
    observations = iter((
        _identity(command_sha256=EMPTY_COMMAND_SHA256),
        _identity(command_sha256=INHERITED_COMMAND_SHA256),
        _identity(),
        _identity(),
    ))
    registry_sizes: list[int] = []

    def safe_identity(pid: int) -> dict[str, Any]:
        assert pid == PID
        registry_sizes.append(len(workers))
        return next(observations)

    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", safe_identity)
    monkeypatch.setattr(gates.asyncio, "sleep", _no_sleep)
    process = SimpleNamespace(pid=PID, returncode=None)

    worker = asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert registry_sizes == [0, 0, 0, 0]
    assert worker.identity == _identity()
    assert workers == {PID: worker}
    assert recorded == [worker.identity]


def test_registration_retries_after_a_changed_second_identity_read(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, _ = isolated_worker_registry
    observations = iter((
        _identity(),
        _identity(command_sha256=WRONG_COMMAND_SHA256),
        _identity(),
        _identity(),
    ))
    registry_sizes: list[int] = []

    def safe_identity(pid: int) -> dict[str, Any]:
        assert pid == PID
        registry_sizes.append(len(workers))
        return next(observations)

    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", safe_identity)
    monkeypatch.setattr(gates.asyncio, "sleep", _no_sleep)
    process = SimpleNamespace(pid=PID, returncode=None)

    worker = asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert registry_sizes == [0, 0, 0, 0]
    assert workers == {PID: worker}


@pytest.mark.parametrize("field", ("pid", "pgid", "uid"))
def test_wrong_pid_group_or_uid_fails_closed_before_registration(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
    field: str,
) -> None:
    workers, recorded = isolated_worker_registry
    identity = _identity()
    if field == "pid":
        identity[field] += 1
    elif field == "pgid":
        identity[field] += 1
    else:
        identity[field] += 1

    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", lambda pid: dict(identity))
    process = SimpleNamespace(pid=PID, returncode=None)

    with pytest.raises(fixtures.GateSetupError) as caught:
        asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert caught.value.args == ("WORKER_PROCESS_IDENTITY",)
    assert workers == {}
    assert recorded == []


def test_start_time_change_between_identity_reads_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, recorded = isolated_worker_registry
    changed = _identity(start_time="changed-start-time")
    observations = iter((_identity(), changed, changed))
    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", lambda pid: next(observations))
    process = SimpleNamespace(pid=PID, returncode=None)

    with pytest.raises(fixtures.GateSetupError) as caught:
        asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert caught.value.args == ("WORKER_PROCESS_IDENTITY_CHANGED",)
    assert workers == {}
    assert recorded == []


def test_stable_wrong_command_hash_times_out_without_registration(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, recorded = isolated_worker_registry
    identity = _identity(command_sha256=WRONG_COMMAND_SHA256)
    samples = 0

    def safe_identity(pid: int) -> dict[str, Any]:
        nonlocal samples
        assert pid == PID
        samples += 1
        return dict(identity)

    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", safe_identity)
    monkeypatch.setattr(gates.asyncio, "sleep", _no_sleep)
    process = SimpleNamespace(pid=PID, returncode=None)

    with pytest.raises(fixtures.GateSetupError) as caught:
        asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert caught.value.args == ("WORKER_PROCESS_NOT_IDENTIFIED",)
    assert samples == 100
    assert workers == {}
    assert recorded == []


def test_already_exited_process_is_never_registered(
    monkeypatch: pytest.MonkeyPatch,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, recorded = isolated_worker_registry
    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", lambda pid: None)
    process = SimpleNamespace(pid=PID, returncode=0)

    with pytest.raises(fixtures.GateSetupError) as caught:
        asyncio.run(gates._register_fixed_worker(process, FIXED_ARGV))

    assert caught.value.args == ("WORKER_PROCESS_EXITED_BEFORE_IDENTITY",)
    assert workers == {}
    assert recorded == []


def test_registration_failure_closes_stdin_and_retains_expected_command_digest(
    monkeypatch: pytest.MonkeyPatch,
    isolated_unregistered_registry: dict[int, tuple[Any, str]],
) -> None:
    process = _FakeProcess()
    argv = ["fixed-worker", "--private-input"]
    failure = type("RegistrationAbort", (BaseException,), {})()

    async def reject_registration(actual_process: Any, actual_argv: list[str]) -> gates.OwnedWorker:
        assert actual_process is process
        assert actual_argv == argv
        raise failure

    monkeypatch.setattr(gates, "_register_fixed_worker", reject_registration)

    with pytest.raises(BaseException) as caught:
        asyncio.run(gates._register_launched_worker(process, argv))

    expected_sha = hashlib.sha256(b"\0".join(os.fsencode(value) for value in argv) + b"\0").hexdigest()
    assert caught.value is failure
    assert process.stdin.close_calls == 1
    assert isolated_unregistered_registry == {PID: (process, expected_sha)}


def test_cleanup_waits_for_unregistered_exit_then_removes_handle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
    isolated_unregistered_registry: dict[int, tuple[Any, str]],
) -> None:
    process = _FakeProcess()
    expected_sha = "a" * 64
    isolated_unregistered_registry[PID] = (process, expected_sha)
    waits: list[float] = []
    original_wait_for = asyncio.wait_for

    async def record_wait_for(awaitable: Any, *, timeout: float) -> Any:
        waits.append(timeout)
        return await original_wait_for(awaitable, timeout=timeout)

    monkeypatch.setattr(gates.asyncio, "wait_for", record_wait_for)
    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", lambda pid: None)
    _patch_cleanup_runtime_files(monkeypatch, tmp_path)
    checks = gates.Checks("P07-G05")

    asyncio.run(gates._cleanup_owned_workers(checks))

    assert waits == [5]
    assert process.wait_calls == 1
    assert process.returncode == 0
    assert process.kill_calls == 0
    assert isolated_unregistered_registry == {}
    assert checks.failures == []


def test_cleanup_blocks_on_live_unregistered_process_without_signaling_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
    isolated_unregistered_registry: dict[int, tuple[Any, str]],
) -> None:
    process = _FakeProcess(wait_mode="timeout")
    expected_sha = "b" * 64
    isolated_unregistered_registry[PID] = (process, expected_sha)
    waits: list[float] = []
    original_wait_for = asyncio.wait_for

    async def record_wait_for(awaitable: Any, *, timeout: float) -> Any:
        waits.append(timeout)
        return await original_wait_for(awaitable, timeout=timeout)

    monkeypatch.setattr(gates.asyncio, "wait_for", record_wait_for)
    monkeypatch.setattr(gates.fixtures, "safe_proc_identity", lambda pid: _identity())
    _patch_cleanup_runtime_files(monkeypatch, tmp_path)
    checks = gates.Checks("P07-G05")

    asyncio.run(gates._cleanup_owned_workers(checks))

    assert waits == [5]
    assert process.wait_calls == 1
    assert process.returncode is None
    assert process.kill_calls == 0
    assert isolated_unregistered_registry == {PID: (process, expected_sha)}
    assert checks.failures == ["P07-CLEANUP-BLOCKED owned-worker-cleanup"]


def test_real_stdin_blocked_linux_worker_is_registered_then_exits_on_eof(
    isolated_worker_registry: tuple[dict[int, gates.OwnedWorker], list[dict[str, Any]]],
) -> None:
    workers, recorded = isolated_worker_registry
    child_code = "import sys; sys.stdin.buffer.read()"
    argv = [sys.executable, "-B", "-c", child_code]

    async def exercise() -> None:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=Path(__file__).resolve().parents[2],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            worker = await gates._register_fixed_worker(process, argv)
            assert worker.process is process
            assert worker.identity["pid"] == process.pid
            assert worker.identity["pgid"] == process.pid
            assert worker.identity["uid"] == os.getuid()
            assert worker.identity["command_sha256"] == hashlib.sha256(b"\0".join(os.fsencode(value) for value in argv) + b"\0").hexdigest()
            assert workers == {process.pid: worker}
            assert recorded == [worker.identity]
            assert process.stdin is not None
            process.stdin.close()
            await process.stdin.wait_closed()
            assert await asyncio.wait_for(process.wait(), timeout=3) == 0
        finally:
            if process.stdin is not None and not process.stdin.is_closing():
                process.stdin.close()
                await process.stdin.wait_closed()
            if process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), timeout=3)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()

    asyncio.run(exercise())
