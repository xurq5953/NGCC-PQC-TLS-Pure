"""Pure checks for the worker lease's post-exec child identity handshake."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from tools.contracts.errors import ContractError
from worker.pqc import lease

PID = 4242
START_TIME = "987654"
COMMAND = b"/usr/bin/curl\0--output\0/home/test/call-0123456789abcdef0123456789abcdef/body.bin\0"
COMMAND_SHA256 = hashlib.sha256(COMMAND).hexdigest()
WORKSPACE = {
    "kind": "curl",
    "path": "/home/test/call-0123456789abcdef0123456789abcdef",
}
EVENT = {"kind": "curl", "pid": PID}
PENDING = [{"workspace": WORKSPACE, "command_sha256": COMMAND_SHA256}]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _identity(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "pid": PID,
        "pgid": PID,
        "start_time": START_TIME,
        "uid": os.getuid(),
        "command_sha256": COMMAND_SHA256,
    }
    value.update(changes)
    return value


def _set_clock(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    monkeypatch.setattr(lease.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(lease.time, "sleep", clock.sleep)


def test_started_child_waits_for_exec_and_returns_exact_prepared_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    _set_clock(monkeypatch, clock)
    identities = iter((_identity(command_sha256=hashlib.sha256(b"").hexdigest()), _identity(), _identity()))
    monkeypatch.setattr(lease, "identity", lambda pid: next(identities))
    observed_events: list[dict[str, Any]] = []

    def workspace(event: dict[str, Any]) -> dict[str, str]:
        observed_events.append(event)
        return dict(WORKSPACE)

    monkeypatch.setattr(lease, "process_workspace", workspace)

    result = lease.started_child(EVENT, PENDING)

    assert result == (_identity(), WORKSPACE)
    assert observed_events == [EVENT]
    assert clock.sleeps == [0.01]


def test_started_child_skips_a_child_that_is_gone_or_zombie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lease, "identity", lambda pid: None)
    monkeypatch.setattr(lease, "process_workspace", lambda event: pytest.fail("gone child has no workspace read"))

    assert lease.started_child(EVENT, PENDING) is None


@pytest.mark.parametrize(
    "identity_value",
    (
        _identity(uid=os.getuid() + 1),
        _identity(pgid=PID + 1),
        _identity(pid=PID + 1),
    ),
)
def test_started_child_rejects_wrong_process_identity(
    monkeypatch: pytest.MonkeyPatch,
    identity_value: dict[str, Any],
) -> None:
    monkeypatch.setattr(lease, "identity", lambda pid: dict(identity_value))
    monkeypatch.setattr(lease, "process_workspace", lambda event: pytest.fail("identity must be checked first"))

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_started_child_rejects_identity_change_while_cmdline_appears(monkeypatch: pytest.MonkeyPatch) -> None:
    identities = iter((_identity(command_sha256=hashlib.sha256(b"").hexdigest()), _identity(start_time="changed")))
    monkeypatch.setattr(lease, "identity", lambda pid: next(identities))
    monkeypatch.setattr(lease, "process_workspace", lambda event: pytest.fail("identity changed before argv validation"))

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_started_child_fails_closed_when_empty_cmdline_exceeds_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    _set_clock(monkeypatch, clock)
    empty = hashlib.sha256(b"").hexdigest()
    monkeypatch.setattr(lease, "identity", lambda pid: _identity(command_sha256=empty))

    def reach_deadline(seconds: float) -> None:
        clock.sleeps.append(seconds)
        clock.now = 5.0

    monkeypatch.setattr(lease.time, "sleep", reach_deadline)
    monkeypatch.setattr(lease, "process_workspace", lambda event: pytest.fail("empty cmdline cannot select a workspace"))

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"
    assert clock.sleeps == [0.01]


def test_started_child_rejects_nonempty_unprepared_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lease, "identity", lambda pid: _identity(command_sha256=hashlib.sha256(b"other argv").hexdigest()))
    monkeypatch.setattr(lease, "process_workspace", lambda event: pytest.fail("unprepared argv cannot select a workspace"))

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_started_child_rejects_workspace_different_from_prepared_descriptor(monkeypatch: pytest.MonkeyPatch) -> None:
    identities = iter((_identity(), _identity()))
    monkeypatch.setattr(lease, "identity", lambda pid: next(identities))
    monkeypatch.setattr(lease, "process_workspace", lambda event: {"kind": "curl", "path": str(Path(WORKSPACE["path"]).parent / "other-call")})

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"


def test_started_child_skips_process_that_exits_during_workspace_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    identities = iter((_identity(), None))
    monkeypatch.setattr(lease, "identity", lambda pid: next(identities))

    def vanished_workspace(event: dict[str, Any]) -> dict[str, str]:
        raise FileNotFoundError

    monkeypatch.setattr(lease, "process_workspace", vanished_workspace)

    assert lease.started_child(EVENT, PENDING) is None


def test_started_child_rejects_identity_change_after_workspace_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    identities = iter((_identity(), _identity(command_sha256=hashlib.sha256(b"changed argv").hexdigest())))
    monkeypatch.setattr(lease, "identity", lambda pid: next(identities))
    monkeypatch.setattr(lease, "process_workspace", lambda event: dict(WORKSPACE))

    with pytest.raises(ContractError) as caught:
        lease.started_child(EVENT, PENDING)

    assert caught.value.code == "RECOVERY_REQUIRED"
