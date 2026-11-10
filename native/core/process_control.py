"""Internal lifecycle for child sessions created by the controlled runners."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from native.platform_support import IS_MACOS
from tools.contracts.errors import ContractError

_CALLBACK_SCOPE = ContextVar("pqfin_internal_process_callbacks", default=(None, None))


@contextmanager
def execution_scope(*, cancellation_check=None, process_observer=None):
    """Cover registration selftests as well as explicit Run operations."""
    token = _CALLBACK_SCOPE.set((cancellation_check, process_observer))
    try:
        yield
    finally:
        _CALLBACK_SCOPE.reset(token)


def execution_callbacks(cancellation_check=None, process_observer=None):
    inherited_check, inherited_observer = _CALLBACK_SCOPE.get()
    return (inherited_check if cancellation_check is None else cancellation_check, inherited_observer if process_observer is None else process_observer)


def _live_group(pgid: int) -> bool:
    if IS_MACOS:
        import psutil

        for process in psutil.process_iter(["pid", "status"]):
            try:
                if os.getpgid(process.pid) == pgid and process.info["status"] != psutil.STATUS_ZOMBIE:
                    return True
            except (ProcessLookupError, psutil.NoSuchProcess):
                continue
        return False
    # Zombies cannot write artifacts or continue executing. Reap the direct
    # child separately; orphan zombies belong to init, not a new Run lease.
    for item in Path("/proc").iterdir():
        if not item.name.isdecimal():
            continue
        try:
            raw = (item / "stat").read_text()
            fields = raw[raw.rfind(")") + 2 :].split()
            if int(fields[2]) == pgid and fields[0] != "Z":
                return True
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return False


def _notify(observer, process, kind, phase) -> None:
    if observer is not None:
        observer(dict(kind=kind, phase=phase, pid=process.pid, pgid=process.pid, monotonic_ns=time.monotonic_ns()))


def _child_exited(process: subprocess.Popen) -> bool:
    """Observe exit without reaping: its PID remains reserved during group cleanup."""
    if process.returncode is not None:
        return True
    if IS_MACOS and not hasattr(os, "waitid"):
        import psutil

        try:
            return psutil.Process(process.pid).status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess as error:
            raise ContractError("RECOVERY_REQUIRED", "Controlled child disappeared before reaping") from error
    try:
        status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        raise ContractError("RECOVERY_REQUIRED", "Controlled child was reaped outside its lifecycle") from None
    return status is not None and status.si_pid == process.pid


def stop_group(process: subprocess.Popen, *, kind="native", process_observer=None) -> int:
    """Only callers that created start_new_session children may use this API."""

    def notify(phase):
        try:
            _notify(process_observer, process, kind, phase)
        except Exception:
            pass  # Observer failure must never interrupt termination/reaping.

    if process.returncode is not None:
        # A reaped PID may belong to another process group. Never signal it.
        if _live_group(process.pid):
            raise ContractError("RECOVERY_REQUIRED", "Reaped child cannot authorize process-group signals")
        notify("reaped")
        return process.returncode
    _child_exited(process)  # Prove this direct child is still waitable/owned.

    if _live_group(process.pid):
        try:
            os.killpg(process.pid, signal.SIGTERM)
            notify("sigterm_sent")
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if not _live_group(process.pid):
                break
            time.sleep(0.05)
        if _live_group(process.pid):
            try:
                os.killpg(process.pid, signal.SIGKILL)
                notify("sigkill_sent")
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 5
    while _live_group(process.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _live_group(process.pid):
        raise ContractError("RECOVERY_REQUIRED", "Controlled process group is still executing")
    try:
        result = process.wait(timeout=5)
    except subprocess.TimeoutExpired as exc:
        raise ContractError("RECOVERY_REQUIRED", "Controlled child could not be reaped") from exc
    notify("reaped")
    return result


def wait_process(
    process: subprocess.Popen,
    timeout: float,
    *,
    kind="native",
    cancellation_check=None,
    process_observer=None,
    deadline_clock: Callable[[], float] | None = None,
) -> int:
    """Wait using the caller's internal timer domain; cleanup keeps MONOTONIC."""
    clock = time.monotonic if deadline_clock is None else deadline_clock
    if process.returncode is not None:
        return stop_group(process, kind=kind, process_observer=process_observer)
    try:
        exited = _child_exited(process)
        if not exited:
            if os.getpgid(process.pid) != process.pid:
                raise ContractError("RECOVERY_REQUIRED", "Child is not its own controlled process group")
            _notify(process_observer, process, kind, "started")
        deadline = clock() + timeout
        while not _child_exited(process):
            if cancellation_check is not None and cancellation_check():
                raise ContractError("CANCELLED", "Controlled execution was cancelled")
            if clock() >= deadline:
                raise subprocess.TimeoutExpired(process.args, timeout)
            time.sleep(0.05)
        if _live_group(process.pid):
            return stop_group(process, kind=kind, process_observer=process_observer)
        else:
            code = process.wait()
            _notify(process_observer, process, kind, "reaped")
        return code
    except BaseException:
        stop_group(process, kind=kind, process_observer=process_observer)
        raise
