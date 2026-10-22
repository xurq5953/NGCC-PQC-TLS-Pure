"""P10 startup regressions: long private paths and accepted UI build provenance."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deploy.phase1 import acceptance, assets, manager, provision, recovery


@pytest.mark.parametrize("reply,expected", [((200, {"status": "ok"}), "ready"), ((503, {}), "http_503"), ((200, {"code": "4290"}), "unexpected_health_response")])
def test_readiness_requires_exact_health_reply(monkeypatch: pytest.MonkeyPatch, reply: tuple, expected: str) -> None:
    def request(method: str, route: str, *, timeout: float) -> tuple:
        assert (method, route, timeout) == ("GET", "/health", 2.5)
        return reply

    monkeypatch.setattr(acceptance, "_api_request", request)
    assert manager._api_readiness_probe(2.5) == expected


@pytest.mark.parametrize(
    "cause,expected",
    [
        (TimeoutError("private"), "request_timeout"),
        (urllib.error.URLError(ConnectionRefusedError("private")), "connection_refused"),
        (ValueError("private"), "transport_or_invalid_response"),
    ],
)
def test_readiness_classifies_without_exposing_details(monkeypatch: pytest.MonkeyPatch, cause: Exception, expected: str) -> None:
    def request(*args: object, **kwargs: object) -> tuple:
        raise acceptance.AcceptanceBlocked("private") from cause

    monkeypatch.setattr(acceptance, "_api_request", request)
    assert manager._api_readiness_probe(1) == expected


def test_api_retries_readiness_timeout_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api = manager.Api()
    monkeypatch.setattr(api, "_path", lambda config: tmp_path / "absent")
    start_once = Mock(side_effect=[manager._ApiReadinessTimeout("timed out after rollback"), {"status": "running"}])
    monkeypatch.setattr(api, "_start_once", start_once)
    assert api.start(Mock()) == {"status": "running"}
    assert start_once.call_count == 2


@pytest.mark.parametrize("error", [RuntimeError("ownership mismatch"), RuntimeError("cleanup blocked"), OSError("port occupied")])
def test_api_does_not_retry_non_readiness_failures(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception) -> None:
    api = manager.Api()
    monkeypatch.setattr(api, "_path", lambda config: tmp_path / "absent")
    start_once = Mock(side_effect=error)
    monkeypatch.setattr(api, "_start_once", start_once)
    with pytest.raises(type(error), match=str(error)):
        api.start(Mock())
    assert start_once.call_count == 1


def test_api_retry_is_bounded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api = manager.Api()
    monkeypatch.setattr(api, "_path", lambda config: tmp_path / "absent")
    start_once = Mock(side_effect=manager._ApiReadinessTimeout("request_timeout"))
    monkeypatch.setattr(api, "_start_once", start_once)
    with pytest.raises(manager._ApiReadinessTimeout, match="request_timeout"):
        api.start(Mock())
    assert start_once.call_count == 2
    assert manager.MANAGER_START_TIMEOUT > manager.API_START_ATTEMPTS * manager.API_START_TIMEOUT


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_real_api_attempt_rolls_back_before_retry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cleanup_fails: bool) -> None:
    config = SimpleNamespace(service_root=tmp_path, application_root=tmp_path / "application", profile="main")
    config.application_root.mkdir()
    api = manager.Api()
    children = []
    reaped = []
    clock = iter([0, 91, 100, 191])
    monkeypatch.setattr(manager, "_raw_now", lambda: next(clock))
    monkeypatch.setattr(manager, "_child_environment", lambda profile: {})
    monkeypatch.setattr(manager, "_DIRECT_CHILDREN", {})
    monkeypatch.setattr(manager.life, "_assert_port_free", lambda port: None)
    config.python_binary = Path("/test/python")

    def spawn(*args: object, **kwargs: object) -> Mock:
        assert api.process is None
        assert not manager._DIRECT_CHILDREN
        assert all(child.returncode == 0 for child in children)
        child = Mock(pid=1000 + len(children), returncode=None)
        children.append(child)
        return child

    def reap(child: Mock, *, kind: str) -> None:
        assert kind == "p10-api"
        if cleanup_fails:
            raise RuntimeError("cleanup blocked")
        child.returncode = 0
        reaped.append(child.pid)

    monkeypatch.setattr(manager.subprocess, "Popen", spawn)
    monkeypatch.setattr(manager, "_wait_or_stop_child", reap)
    with pytest.raises(RuntimeError, match="cleanup blocked" if cleanup_fails else "readiness deadline expired"):
        api.start(config)
    assert len(children) == (1 if cleanup_fails else 2)
    if not cleanup_fails:
        assert reaped == [1000, 1001]
        assert api.process is None
        assert not manager._DIRECT_CHILDREN
        assert not api._path(config).exists()


def test_long_control_path_uses_same_private_socket(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    control = tmp_path / ("a" * 80) / "p10-control"
    control.mkdir(parents=True, mode=0o700)
    path = control / "ipc.sock"
    monkeypatch.setattr(manager, "CONTROL", control)
    monkeypatch.setattr(manager, "SOCKET", path)
    assert len(os.fsencode(path)) > 107
    server, identity = manager._new_control_server()
    try:
        assert path.exists()
        assert path.stat().st_mode & 0o777 == 0o600
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            with manager._control_socket_address() as address:
                client.connect(address)
            connection, _ = server.accept()
            with connection:
                client.sendall(b"owned")
                assert connection.recv(5) == b"owned"
        with pytest.raises(RuntimeError, match="kernel endpoint"):
            recovery._assert_socket_endpoint_absent()
    finally:
        server.close()
        manager._unlink_owned_socket(identity)
    assert not path.exists()


@pytest.mark.parametrize(
    "method,suffix,allowed",
    [
        ("GET", "?page=1&page_size=100", True),
        ("GET", "?page=2&page_size=100", True),
        ("GET", "?page=0&page_size=100", False),
        ("POST", "?page=1&page_size=100", False),
        ("GET", "/00000000-0000-0000-0000-000000000001", True),
        ("POST", "/00000000-0000-0000-0000-000000000001/cancel", True),
        ("GET", "/00000000-0000-0000-0000-000000000001/cancel", False),
        ("DELETE", "/00000000-0000-0000-0000-000000000001", False),
        ("GET", "/../actor.json", False),
    ],
)
def test_safe_stop_experiment_routes_are_closed(method: str, suffix: str, allowed: bool) -> None:
    assert acceptance._allowed_route(method, "/api/v1/business/pqc/v1/experiments" + suffix) is allowed


def test_control_address_refuses_public_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tmp_path.chmod(0o755)
    monkeypatch.setattr(manager, "CONTROL", tmp_path)
    with pytest.raises(RuntimeError, match="private IPC"), manager._control_socket_address():
        pytest.fail("unsafe control directory was accepted")


def test_existing_socket_is_preserved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "ipc.sock"
    path.write_bytes(b"retained")
    monkeypatch.setattr(manager, "SOCKET", path)
    with pytest.raises(RuntimeError, match="pre-existing"):
        manager._new_control_server()
    assert path.read_bytes() == b"retained"


@pytest.fixture
def accepted_sources(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "web/src/views/pqc/example.vue"
    source.parent.mkdir(parents=True)
    source.write_text("accepted")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(
        json.dumps({
            "plan_id": "EXPERIMENT-SETTINGS-01",
            "status": "PASS",
            "gates": [{"id": f"G{number:02}", "status": "PASS"} for number in range(1, 11)],
            "source_snapshot": {"files": [{"path": source.relative_to(tmp_path).as_posix(), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]},
        })
    )
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    monkeypatch.setattr(assets, "EXPERIMENT_EVIDENCE", evidence)
    return source, evidence


def test_current_increment_acceptance_is_explicit(accepted_sources: tuple[Path, Path]) -> None:
    assert assets._ui_source_snapshot()[3] == "EXPERIMENT-SETTINGS-01"


def test_changed_accepted_source_is_blocked(accepted_sources: tuple[Path, Path]) -> None:
    accepted_sources[0].write_text("changed")
    with pytest.raises(RuntimeError, match="production source changed"):
        assets._ui_source_snapshot()


def test_unrecorded_source_is_blocked(accepted_sources: tuple[Path, Path]) -> None:
    accepted_sources[0].with_name("extra.vue").write_text("new")
    with pytest.raises(RuntimeError, match="inventory is incomplete"):
        assets._ui_source_snapshot()


def test_failed_increment_never_falls_back_to_historic_pass(accepted_sources: tuple[Path, Path]) -> None:
    evidence = accepted_sources[1]
    value = json.loads(evidence.read_text())
    value["status"] = "FAIL"
    evidence.write_text(json.dumps(value))
    with pytest.raises(RuntimeError, match="must pass"):
        assets._ui_source_snapshot()


def test_sqlite_upgrade_backup_is_consistent_and_private(tmp_path: Path) -> None:
    database = tmp_path / "application.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE sentinel(value TEXT)")
        connection.execute("INSERT INTO sentinel VALUES ('preserved')")
    database.chmod(0o600)
    destination = provision._backup_upgrade_database({"database": database, "application": tmp_path, "profile_id": "main"})
    assert destination.stat().st_mode & 0o777 == 0o600
    assert destination.parent.stat().st_mode & 0o777 == 0o700
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT value FROM sentinel").fetchall() == [("preserved",)]
        assert connection.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    record = json.loads(destination.with_suffix(".json").read_text())
    assert record["sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert database.exists()


@pytest.fixture
def stopped_assets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    control = tmp_path / "p10-control"
    control.mkdir(mode=0o700)
    old = tmp_path / "p10-assets"
    old.mkdir(mode=0o700)
    (old / "manifest.json").write_text('{"build_inputs":{"version":"old"}}')
    monkeypatch.setattr(manager, "CONTROL", control)
    monkeypatch.setattr(manager, "MARKER", tmp_path / "active.json")
    monkeypatch.setattr(manager, "SOCKET", control / "ipc.sock")
    monkeypatch.setattr(manager, "_private_control", lambda: None)
    monkeypatch.setattr(assets, "RUNTIME", tmp_path)
    monkeypatch.setattr(assets, "ASSETS", old)
    monkeypatch.setattr(assets, "_expected_build_inputs", lambda release_id="legacy": {"version": "new"})
    monkeypatch.setattr(assets, "_manifest_at", lambda path, inputs: json.loads((path / "manifest.json").read_text()))
    return old


def test_failed_asset_rebuild_restores_retained_build(monkeypatch: pytest.MonkeyPatch, stopped_assets: Path) -> None:
    def fail_build(release_id: str = "legacy") -> None:
        assert not stopped_assets.exists()
        assert len(list(stopped_assets.parent.glob("p10-assets-retained-*"))) == 1
        raise RuntimeError("build failed")

    monkeypatch.setattr(assets, "prepare", fail_build)
    with pytest.raises(RuntimeError, match="build failed"):
        assets.refresh()
    assert json.loads((stopped_assets / "manifest.json").read_text())["build_inputs"] == {"version": "old"}
    assert not list(stopped_assets.parent.glob("p10-assets-retained-*"))


def test_asset_refresh_refuses_manager_marker(stopped_assets: Path) -> None:
    manager.MARKER.write_text("retain")
    with pytest.raises(RuntimeError, match="Stop and recover"):
        assets.refresh()
    assert (stopped_assets / "manifest.json").exists()


def test_explicit_rebuild_retains_even_matching_build(monkeypatch: pytest.MonkeyPatch, stopped_assets: Path) -> None:
    monkeypatch.setattr(assets, "_expected_build_inputs", lambda release_id="legacy": {"version": "old"})
    assert assets.refresh()["reused"] is True

    def rebuild(release_id: str = "legacy") -> dict:
        assert not stopped_assets.exists()
        assert len(list(stopped_assets.parent.glob("p10-assets-retained-*"))) == 1
        return {"reused": False}

    monkeypatch.setattr(assets, "prepare", rebuild)
    assert assets.refresh(force=True) == {"reused": False}


def test_benchmark_build_registration_retains_legacy_evidence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = tmp_path / "web/src/features/benchmark/SettingsPage.vue"
    source.parent.mkdir(parents=True)
    source.write_text("first")
    evidence = tmp_path / ".plan/evidence/experiment-settings-01.json"
    evidence.parent.mkdir(parents=True)
    evidence.write_text('{"status":"PASS","old":true}')
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    first = assets._benchmark_source_inputs()
    assert first["release_id"] == "benchmark-1"
    assert first["experimental_validation"] == "NOT_VERIFIED"
    assert "ui_evidence_sha256" not in first
    source.write_text("second")
    assert assets._benchmark_source_inputs()["ui_source_snapshot_sha256"] != first["ui_source_snapshot_sha256"]
    assert evidence.read_text() == '{"status":"PASS","old":true}'
    with pytest.raises(RuntimeError, match="Unregistered"):
        assets._expected_build_inputs("arbitrary")


def test_stop_validates_running_artifact_after_working_tree_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    running = {"build_inputs": {"release_id": "benchmark-1", "frontend_source_sha256": "old"}}
    monkeypatch.setattr(assets, "_load_json", lambda *args, **kwargs: (running, b"{}"))
    monkeypatch.setattr(assets, "_expected_build_inputs", lambda release_id: {"frontend_source_sha256": "new"})

    def validate_artifact(path: Path, inputs: dict) -> dict:
        if inputs != running["build_inputs"]:
            raise RuntimeError("source changed")
        return running

    monkeypatch.setattr(assets, "_manifest_at", validate_artifact)
    with pytest.raises(RuntimeError, match="source changed"):
        assets._read_manifest()
    assert assets._read_manifest(require_current_sources=False) == running

    def refuse_artifact(path: Path, inputs: dict) -> dict:
        raise RuntimeError("artifact damaged")

    monkeypatch.setattr(assets, "_manifest_at", refuse_artifact)
    with pytest.raises(RuntimeError, match="artifact damaged"):
        assets._read_manifest(require_current_sources=False)
