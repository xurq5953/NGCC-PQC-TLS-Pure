"""Real child-session cancellation, escalation and observer failure checks."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import native.core.process_control as process_control
from native.core.process_control import _child_exited, _live_group, stop_group, wait_process
from tools.contracts.errors import ContractError


def child(code: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def test_cancel_terminates_the_entire_owned_group() -> None:
    process = child("import os,time; os.fork(); time.sleep(120)")
    time.sleep(0.15)
    events = []
    with pytest.raises(ContractError) as caught:
        wait_process(process, 30, cancellation_check=lambda: True, process_observer=events.append)
    assert caught.value.code == "CANCELLED"
    assert process.returncode is not None
    assert not _live_group(process.pid)
    assert [e["phase"] for e in events] == ["started", "sigterm_sent", "reaped"]


def test_timeout_allows_five_seconds_then_escalates() -> None:
    process = child("import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(120)")
    time.sleep(0.15)
    events = []
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        wait_process(process, 0.1, process_observer=events.append)
    elapsed = time.monotonic() - start
    assert 5 <= elapsed < 12
    assert process.returncode == -signal.SIGKILL
    assert not _live_group(process.pid)
    assert [e["phase"] for e in events] == ["started", "sigterm_sent", "sigkill_sent", "reaped"]


def test_observer_failure_cannot_leave_the_child_executing() -> None:
    process = child("import time; time.sleep(120)")

    def fail(_):
        raise RuntimeError("controlled observer failure")

    with pytest.raises(RuntimeError):
        wait_process(process, 30, process_observer=fail)
    assert process.returncode is not None
    assert not _live_group(process.pid)


def test_normal_exit_is_reaped() -> None:
    process = child("raise SystemExit(2)")
    assert wait_process(process, 5) == 2
    assert not _live_group(process.pid)


def wait_until_waitable(process: subprocess.Popen, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if status is not None and status.si_pid == process.pid:
            return
        time.sleep(0.01)
    raise AssertionError("child did not become waitable before the test deadline")


@pytest.mark.parametrize("operation", [stop_group, lambda process, **kwargs: wait_process(process, 5, **kwargs)])
def test_reaped_child_cannot_authorize_signalling_a_reused_process_group(monkeypatch: pytest.MonkeyPatch, operation) -> None:
    process = SimpleNamespace(pid=43127, returncode=0)
    kill_calls: list[tuple[int, int]] = []
    monkeypatch.setattr(process_control, "_live_group", lambda _pgid: True)
    monkeypatch.setattr(process_control.os, "killpg", lambda pgid, sig: kill_calls.append((pgid, sig)))

    with pytest.raises(ContractError) as caught:
        operation(process, process_observer=lambda _event: None)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert kill_calls == []


def test_waitable_short_lived_child_is_not_reported_as_started() -> None:
    process = child("raise SystemExit(0)")
    events = []
    try:
        wait_until_waitable(process)
        assert process.returncode is None
        assert wait_process(process, 5, process_observer=events.append) == 0
        assert [event["phase"] for event in events] == ["reaped"]
    finally:
        if process.returncode is None or _live_group(process.pid):
            stop_group(process)


def test_waitid_observes_exit_without_reaping_the_owned_child() -> None:
    process = child("raise SystemExit(0)")
    try:
        wait_until_waitable(process)
        assert process.returncode is None
        assert _child_exited(process)
        assert process.returncode is None
        status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        assert status is not None and status.si_pid == process.pid
        assert wait_process(process, 5) == 0
    finally:
        if process.returncode is None or _live_group(process.pid):
            stop_group(process)


def test_exited_parent_keeps_forked_child_in_owned_group_until_cleanup() -> None:
    process = child("import os,time\npid=os.fork()\nif pid:\n os._exit(0)\ntime.sleep(120)")
    events = []
    try:
        wait_until_waitable(process)
        assert process.returncode is None
        assert _live_group(process.pid)
        assert wait_process(process, 5, process_observer=events.append) == 0
        assert not _live_group(process.pid)
        assert "sigterm_sent" in [event["phase"] for event in events]
        assert [event["phase"] for event in events][-1] == "reaped"
    finally:
        if process.returncode is None or _live_group(process.pid):
            stop_group(process)
