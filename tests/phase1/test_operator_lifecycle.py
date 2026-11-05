"""Operator retries, credential output, partial startup and disconnected clients."""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from benchmark import network
from benchmark.store import Store
from deploy.phase1 import acceptance, config, manager, operator, provision
from deploy.phase1 import lifecycle as life
from profiles.tls import benchmark_gateway


@pytest.mark.parametrize("action,visible", [("start", True), ("restart", True), ("status", False), ("stop", False)])
def test_credentials_only_follow_successful_start(action: str, visible: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    actor = {"username": "exampleuser12345", "password": "test-password-only-" * 2}
    read = Mock(return_value=actor)
    monkeypatch.setattr(provision, "_read_actor", read)
    operator._print_result(action, {"status": "stopped" if action == "stop" else "running"})
    output = capsys.readouterr().out
    assert (actor["password"] in output) is visible
    assert (actor["username"] in output) is visible
    assert read.call_count == int(visible)


def test_invalid_credentials_never_print_partial_secret(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(provision, "_read_actor", lambda *a, **k: {"username": "test", "password": "x" * 32 + "\n"})
    with pytest.raises(RuntimeError, match="终端字符"):
        operator._print_result("start", {"status": "running"})
    assert capsys.readouterr().out == ""


def test_status_configuration_uses_deployed_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    read = Mock(side_effect=RuntimeError("inspection sentinel"))
    monkeypatch.setattr(operator.assets, "_read_manifest", read)
    with pytest.raises(RuntimeError, match="inspection sentinel"):
        operator._config()
    read.assert_called_once_with(require_current_sources=False)


def test_healthy_start_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operator, "_recover_if_dead", lambda: None)
    monkeypatch.setattr(operator, "_just", Mock())
    monkeypatch.setattr(operator, "_owner_present", lambda: True)
    monkeypatch.setattr(operator, "status", lambda: {"status": "running"})
    spawn = Mock()
    monkeypatch.setattr(manager, "start", spawn)
    assert operator.start()["status"] == "running"
    spawn.assert_not_called()


def test_partial_start_safely_stops_before_one_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    events = []
    monkeypatch.setattr(operator, "_recover_if_dead", lambda: None)
    monkeypatch.setattr(operator, "_owner_present", lambda: True)
    monkeypatch.setattr(operator, "_exists", lambda p: True)
    monkeypatch.setattr(operator, "_just", Mock())
    monkeypatch.setattr(operator, "status", Mock(side_effect=[RuntimeError("partial"), {"status": "running"}]))
    monkeypatch.setattr(operator, "stop", lambda: events.append("stop"))
    prepare_network = Mock()
    monkeypatch.setattr(network, "prepare_runtime", prepare_network)
    monkeypatch.setattr(operator.assets, "_read_manifest", lambda: {})
    monkeypatch.setattr(life, "_assert_port_free", lambda p: None)
    spawn = Mock(side_effect=lambda *a, **kw: events.append("start"))
    monkeypatch.setattr(manager, "start", spawn)
    assert operator.start()["status"] == "running"
    spawn.assert_called_once_with("main", report_progress=True)
    assert events == ["stop", "start"]
    prepare_network.assert_not_called()


def test_failed_stop_prevents_restart_and_credentials(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr("sys.argv", ["experiment", "restart"])
    monkeypatch.setattr(operator, "_command_lock", nullcontext)
    monkeypatch.setattr(operator, "stop", Mock(side_effect=RuntimeError("active group remains")))
    start = Mock()
    monkeypatch.setattr(operator, "start", start)
    assert operator.main() == 1
    start.assert_not_called()
    assert "登录密码" not in capsys.readouterr().out


@pytest.mark.parametrize("flags", [(False, False, False), (True, False, False), (False, True, False), (False, False, True)])
def test_absent_api_requires_all_legacy_work_terminal(flags: tuple[bool, bool, bool], monkeypatch: pytest.MonkeyPatch) -> None:
    from tortoise import Tortoise

    from app.business.pqc.domain.models import ExperimentCase, RunMetadata
    from app.business.pqc.experiments import admission

    monkeypatch.setattr(Tortoise, "init", AsyncMock())
    closed = AsyncMock()
    monkeypatch.setattr(Tortoise, "close_connections", closed)
    close_admission = AsyncMock()
    monkeypatch.setattr(admission, "set_accepting", close_admission)
    for model, method, value in [(RunMetadata, "exclude", flags[0]), (ExperimentCase, "exclude", flags[1]), (ExperimentCase, "filter", flags[2])]:
        monkeypatch.setattr(model, method, Mock(return_value=SimpleNamespace(exists=AsyncMock(return_value=value))))
    if any(flags):
        with pytest.raises(acceptance.AcceptanceBlocked, match="not terminal"):
            acceptance._prove_idle_without_api()
    else:
        acceptance._prove_idle_without_api()
    close_admission.assert_awaited_once_with(False)
    closed.assert_awaited_once()


@pytest.mark.parametrize("exited", [True, False])
def test_stop_recovers_only_a_verified_exited_worker(exited: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "worker.json"
    path.write_text("{}")
    monkeypatch.setattr(life, "_PROCESSES", {("main", "serial-worker"): object()})
    monkeypatch.setattr(life, "_owner_path", lambda *a: path)
    monkeypatch.setattr(life, "_private_file", lambda p: b'{"process":{"pid":123}}')
    def reap(process: object, record: dict) -> bool:
        assert record == {"pid": 123}
        return exited
    monkeypatch.setattr(life, "reap_exited_child", reap)
    stop, start = Mock(), Mock()
    monkeypatch.setattr(life, "stop_owned", stop)
    monkeypatch.setattr(life, "start_serial_worker", start)
    manager._restore_exited_worker_for_stop(SimpleNamespace(profile="main"))
    assert stop.call_count == start.call_count == int(exited)


@pytest.mark.parametrize("for_stop,occupied", [(False, False), (True, False), (True, True)])
def test_stopped_tls_is_allowed_only_for_stop_with_free_ports(for_stop: bool, occupied: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tls = Mock()
    tls.RUNTIME = tls._TLS_BASE = tmp_path
    tls.status.return_value = {"status": "stopped"}
    free = Mock(side_effect=RuntimeError("occupied") if occupied else None)
    monkeypatch.setattr(life, "_assert_port_free", free)
    if not for_stop or occupied:
        with pytest.raises(RuntimeError):
            config._preflight_tls(tls, for_stop=for_stop)
    else:
        config._preflight_tls(tls, for_stop=True)
        assert [call.args[0] for call in free.call_args_list] == [20443, 21443]
        tls.credential_files.assert_called_once()
        tls.ca_certificate_file.assert_called_once()
        assert tls._private_file.call_count == 5
    tls.init.assert_not_called()


def test_new_start_failure_safely_reclaims_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operator, "_recover_if_dead", lambda: None)
    monkeypatch.setattr(operator, "_owner_present", Mock(side_effect=[False, True]))
    monkeypatch.setattr(operator, "_exists", lambda p: True)
    monkeypatch.setattr(operator, "_just", Mock())
    monkeypatch.setattr(network, "prepare_runtime", Mock())
    monkeypatch.setattr(operator.assets, "_read_manifest", lambda: {})
    monkeypatch.setattr(life, "_assert_port_free", lambda p: None)
    monkeypatch.setattr(manager, "start", Mock())
    monkeypatch.setattr(operator, "status", Mock(side_effect=RuntimeError("not ready")))
    stop = Mock()
    monkeypatch.setattr(operator, "stop", stop)
    with pytest.raises(RuntimeError, match="not ready"):
        operator.start()
    stop.assert_called_once()


@pytest.mark.parametrize("borrowed", [False, True])
def test_failed_relay_start_rolls_back_only_new_gateways(borrowed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = manager.Gateway()
    monkeypatch.setattr(adapter, "status", Mock(side_effect=[{"status": "running" if borrowed else "stopped"}, {"status": "running", "pid": 123}]))
    monkeypatch.setattr(manager.gateway, "start", Mock())
    monkeypatch.setattr(benchmark_gateway, "_PROCESS", None)
    def fail_relay(*, relay_only: bool) -> dict:
        assert relay_only is True
        benchmark_gateway._PROCESS = object()
        raise RuntimeError("relay failed")

    monkeypatch.setattr(benchmark_gateway, "start", fail_relay)
    probe = Mock()
    monkeypatch.setattr(benchmark_gateway, "probe", probe)
    bench_stop = Mock(side_effect=lambda: setattr(benchmark_gateway, "_PROCESS", None))
    monkeypatch.setattr(benchmark_gateway, "stop", bench_stop)
    stop = Mock()
    monkeypatch.setattr(adapter, "stop", stop)
    with pytest.raises(RuntimeError, match="relay failed"):
        adapter.start(None)
    bench_stop.assert_called_once()
    probe.assert_not_called()
    assert stop.call_count == int(not borrowed)


def test_client_disconnect_does_not_end_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    phase = {"closing": False, "stopped": False}
    connection = Mock()
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    connection.getsockopt.return_value = struct.pack("3i", os.getpid(), os.getuid(), os.getgid())
    connection.sendall.side_effect = BrokenPipeError()
    server = Mock()
    def accept() -> tuple:
        if server.accept.call_count == 1:
            return connection, None
        phase["closing"] = True
        raise socket.timeout()
    server.accept.side_effect = accept
    monkeypatch.setattr(manager, "_receive_request", lambda c: json.dumps({"action": "status", "yes_test_data": False}).encode())
    monkeypatch.setattr(manager, "_service_state", lambda *a, **k: {"status": "running"})
    assert manager._serve_loop("main", None, None, None, server, tls_created=False, phase=phase) is False
    connection.sendall.assert_called_once()
    assert server.accept.call_count == 2


def test_stale_worker_readiness_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(life, "_verify_owned", lambda *a: ({}, SimpleNamespace(pid=123)))
    monkeypatch.setattr("tools.transport.process.identity", lambda pid: {"pid": pid, "start_time": "new"})
    monkeypatch.setattr(Store, "read_json", lambda *a: {"worker": {"pid": 123, "start_time": "old"}})
    with pytest.raises(RuntimeError, match="lease"):
        manager.require_worker_ready(None)


@pytest.mark.parametrize("changed", [False, True])
def test_exited_direct_child_requires_exact_identity(changed: bool) -> None:
    process = subprocess.Popen(["/usr/bin/sleep", "0.1"], start_new_session=True)
    try:
        record = asdict(life._identity(process.pid))
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
        if changed:
            record["start_time"] = "wrong"
            with pytest.raises(RuntimeError, match="identity changed"):
                life.reap_exited_child(process, record)
        else:
            assert life.reap_exited_child(process, record)
            assert process.returncode == 0
    finally:
        process.wait()


def test_live_child_is_not_reaped() -> None:
    process = subprocess.Popen(["/usr/bin/sleep", "60"], start_new_session=True)
    try:
        assert life.reap_exited_child(process, asdict(life._identity(process.pid))) is False
        assert process.returncode is None
    finally:
        process.terminate()
        process.wait()


def test_readiness_failure_keeps_admission_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(life, "_verify_owned", lambda *a: None)
    monkeypatch.setattr(manager, "require_worker_ready", Mock(side_effect=RuntimeError("not ready")))
    monkeypatch.setattr(manager, "_raw_now", Mock(side_effect=[0, 31]))
    admission = Mock()
    monkeypatch.setattr(manager, "_set_admission", admission)
    with pytest.raises(RuntimeError, match="deadline"):
        manager._open_admission_when_ready(None)
    admission.assert_not_called()


def test_component_failure_is_visible_without_hiding_other_states(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SimpleNamespace(status=Mock(side_effect=RuntimeError("internal detail")))
    tls = SimpleNamespace(status=Mock(return_value={"status": "running"}))
    monkeypatch.setattr(benchmark_gateway, "status", lambda: {"status": "running", "ports": [22443]})
    monkeypatch.setattr(life, "_verify_owned", lambda *a: None)
    monkeypatch.setattr(manager, "require_worker_ready", lambda *a: None)
    state = manager._service_state(SimpleNamespace(profile="main"), api, tls, recovering=False)
    assert state["status"] == "BLOCKED"
    assert state["components"]["api"] == "unavailable:RuntimeError"
    assert state["components"]["tls"] == "running"
    assert "internal detail" not in json.dumps(state)
