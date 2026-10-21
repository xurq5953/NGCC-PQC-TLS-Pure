"""Deadline clock isolation for owned child waits and the frozen curl caller."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import native.core.process_control as process_control
import tools.transport.curl as transport_client


def _fake_process(*, returncode: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        pid=43127,
        returncode=returncode,
        args=("controlled-child",),
        wait=Mock(return_value=0 if returncode is None else returncode),
    )


def _patch_wait_environment(
    monkeypatch: pytest.MonkeyPatch,
    process: SimpleNamespace,
    child_exited,
    *,
    monotonic,
    sleep=lambda _duration: None,
    live_group=lambda _pgid: False,
) -> None:
    monkeypatch.setattr(process_control, "_child_exited", child_exited)
    monkeypatch.setattr(process_control.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(process_control, "_live_group", live_group)
    # Replace the module reference instead of mutating the process-wide time
    # module used by pytest and unrelated tests.
    monkeypatch.setattr(
        process_control,
        "time",
        SimpleNamespace(monotonic=monotonic, monotonic_ns=lambda: 0, sleep=sleep),
    )


def test_wait_process_defaults_to_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    exited = iter((False, True))
    monotonic_calls: list[None] = []

    def monotonic() -> float:
        monotonic_calls.append(None)
        return 10.0

    _patch_wait_environment(monkeypatch, process, lambda _process: next(exited), monotonic=monotonic)

    assert process_control.wait_process(process, 4) == 0
    assert len(monotonic_calls) == 1
    process.wait.assert_called_once_with()


def test_injected_clock_drives_wait_deadline_without_calling_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    exited = iter((False, False, True))
    deadline_clock = Mock(side_effect=(30.0, 30.25))

    def unexpected_monotonic() -> float:
        raise AssertionError("wait_process consulted MONOTONIC despite an injected deadline clock")

    sleeps: list[float] = []
    _patch_wait_environment(
        monkeypatch,
        process,
        lambda _process: next(exited),
        monotonic=unexpected_monotonic,
        sleep=sleeps.append,
    )

    assert process_control.wait_process(process, 1, deadline_clock=deadline_clock) == 0
    assert deadline_clock.call_count == 2
    assert sleeps == [0.05]
    process.wait.assert_called_once_with()


def test_deadline_timeout_runs_owned_group_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    cleanup = Mock()
    deadline_clock = Mock(side_effect=(50.0, 51.0))

    def unexpected_monotonic() -> float:
        raise AssertionError("injected timeout should not consult the default clock")

    _patch_wait_environment(monkeypatch, process, lambda _process: False, monotonic=unexpected_monotonic)
    monkeypatch.setattr(process_control, "stop_group", cleanup)

    with pytest.raises(subprocess.TimeoutExpired) as caught:
        process_control.wait_process(process, 1, deadline_clock=deadline_clock)

    assert caught.value.timeout == 1
    cleanup.assert_called_once_with(process, kind="native", process_observer=None)
    process.wait.assert_not_called()


def test_deadline_clock_exception_runs_owned_group_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    cleanup = Mock()

    def broken_clock() -> float:
        raise RuntimeError("deadline clock unavailable")

    _patch_wait_environment(monkeypatch, process, lambda _process: False, monotonic=lambda: 0.0)
    monkeypatch.setattr(process_control, "stop_group", cleanup)

    with pytest.raises(RuntimeError, match="deadline clock unavailable"):
        process_control.wait_process(process, 1, deadline_clock=broken_clock)

    cleanup.assert_called_once_with(process, kind="native", process_observer=None)
    process.wait.assert_not_called()


def test_normal_exit_does_not_trigger_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    exited = iter((True, True))
    cleanup = Mock()
    deadline_clock = Mock(return_value=100.0)

    def unexpected_monotonic() -> float:
        raise AssertionError("injected normal-exit wait should not consult MONOTONIC")

    _patch_wait_environment(monkeypatch, process, lambda _process: next(exited), monotonic=unexpected_monotonic)
    monkeypatch.setattr(process_control, "stop_group", cleanup)

    assert process_control.wait_process(process, 1, deadline_clock=deadline_clock) == 0
    deadline_clock.assert_called_once_with()
    cleanup.assert_not_called()
    process.wait.assert_called_once_with()


def test_stop_group_retains_its_monotonic_cleanup_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _fake_process()
    monotonic_values = iter((10.0, 15.0, 20.0))
    monotonic_calls: list[float] = []
    group_states = iter((True, False, False, False))
    signals: list[tuple[int, int]] = []

    def monotonic() -> float:
        value = next(monotonic_values)
        monotonic_calls.append(value)
        return value

    monkeypatch.setattr(process_control, "_child_exited", lambda _process: False)
    monkeypatch.setattr(process_control, "_live_group", lambda _pgid: next(group_states))
    monkeypatch.setattr(process_control.os, "killpg", lambda pgid, sig: signals.append((pgid, sig)))
    monkeypatch.setattr(
        process_control,
        "time",
        SimpleNamespace(monotonic=monotonic, monotonic_ns=lambda: 0, sleep=lambda _duration: None),
    )

    assert process_control.stop_group(process) == 0
    assert monotonic_calls == [10.0, 15.0, 20.0]
    assert signals == [(process.pid, process_control.signal.SIGTERM)]
    process.wait.assert_called_once_with(timeout=5)


def test_curl_deadline_clock_reads_the_raw_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_clock_id = object()
    calls: list[object] = []

    def clock_gettime(clock_id: object) -> float:
        calls.append(clock_id)
        return 123.75

    monkeypatch.setattr(
        transport_client,
        "time",
        SimpleNamespace(clock_gettime=clock_gettime, CLOCK_MONOTONIC_RAW=raw_clock_id),
    )

    assert transport_client._curl_deadline_clock() == 123.75
    assert calls == [raw_clock_id]


def test_curl_deadline_clock_fails_closed_when_raw_clock_api_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    missing_api = SimpleNamespace(CLOCK_MONOTONIC_RAW=object())
    missing_constant = SimpleNamespace(clock_gettime=Mock(return_value=1.0))

    for time_module in (missing_api, missing_constant):
        monkeypatch.setattr(transport_client, "time", time_module)
        with pytest.raises(RuntimeError, match="deadline clock is unavailable"):
            transport_client._curl_deadline_clock()

    missing_constant.clock_gettime.assert_not_called()


def test_curl_deadline_clock_does_not_fallback_after_raw_clock_oserror(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_clock = Mock(side_effect=OSError("raw clock read failed"))
    fallback = Mock(side_effect=AssertionError("MONOTONIC fallback must not be used"))
    monkeypatch.setattr(
        transport_client,
        "time",
        SimpleNamespace(clock_gettime=raw_clock, CLOCK_MONOTONIC_RAW=77, monotonic=fallback),
    )

    with pytest.raises(OSError, match="raw clock read failed"):
        transport_client._curl_deadline_clock()

    raw_clock.assert_called_once_with(77)
    fallback.assert_not_called()


def _calls_named(tree: ast.AST, name: str) -> list[ast.Call]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name]


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)


def _module_assignment(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            return node.value
    raise AssertionError(f"module assignment {name} is missing")


def test_frozen_curl_uses_raw_deadline_and_keeps_120_125_second_bounds() -> None:
    root = Path(__file__).resolve().parents[2]
    client_tree = ast.parse((root / "app/business/pqc/transport/client.py").read_text(encoding="utf-8"))
    shared_tree = ast.parse((root / "tools/transport/curl.py").read_text(encoding="utf-8"))
    launcher_tree = ast.parse((root / "native/core/launcher.py").read_text(encoding="utf-8"))

    curl_clock = _function(shared_tree, "_curl_deadline_clock")
    return_value = next(node.value for node in ast.walk(curl_clock) if isinstance(node, ast.Return))
    assert isinstance(return_value, ast.Call)
    assert isinstance(return_value.func, ast.Attribute) and return_value.func.attr == "clock_gettime"
    assert isinstance(return_value.func.value, ast.Name) and return_value.func.value.id == "time"
    assert len(return_value.args) == 1
    raw_clock = return_value.args[0]
    assert isinstance(raw_clock, ast.Attribute) and raw_clock.attr == "CLOCK_MONOTONIC_RAW"
    assert isinstance(raw_clock.value, ast.Name) and raw_clock.value.id == "time"

    curl_waits = _calls_named(client_tree, "wait_process")
    native_waits = _calls_named(launcher_tree, "wait_process")
    assert len(curl_waits) == len(native_waits) == 1
    curl_wait = curl_waits[0]
    assert isinstance(curl_wait.args[1], ast.Name) and curl_wait.args[1].id == "_PROCESS_TIMEOUT_S"
    curl_clock_kw = next(keyword.value for keyword in curl_wait.keywords if keyword.arg == "deadline_clock")
    assert isinstance(curl_clock_kw, ast.Name) and curl_clock_kw.id == "_curl_deadline_clock"
    assert all(keyword.arg != "deadline_clock" for keyword in native_waits[0].keywords)

    curl_timeout = _module_assignment(client_tree, "_CURL_TIMEOUT_S")
    process_timeout = _module_assignment(client_tree, "_PROCESS_TIMEOUT_S")
    assert isinstance(curl_timeout, ast.Constant) and curl_timeout.value == 120
    assert isinstance(process_timeout, ast.BinOp) and isinstance(process_timeout.op, ast.Add)
    assert isinstance(process_timeout.left, ast.Name) and process_timeout.left.id == "_CURL_TIMEOUT_S"
    assert isinstance(process_timeout.right, ast.Constant) and process_timeout.right.value == 5

    argv_function = _function(client_tree, "_curl_argv")
    argv_return = next(node.value for node in ast.walk(argv_function) if isinstance(node, ast.Return) and isinstance(node.value, ast.List))
    argv_elements = argv_return.elts
    max_time_index = next(index for index, element in enumerate(argv_elements) if isinstance(element, ast.Constant) and element.value == "--max-time")
    max_time_value = argv_elements[max_time_index + 1]
    assert isinstance(max_time_value, ast.Call)
    assert isinstance(max_time_value.func, ast.Name) and max_time_value.func.id == "str"
    assert isinstance(max_time_value.args[0], ast.Name) and max_time_value.args[0].id == "_CURL_TIMEOUT_S"
