"""Fixed persistent owner for the isolated P10 release profiles."""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import signal
import socket
import stat
import struct
import subprocess
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from deploy.phase1 import assets
from deploy.phase1 import lifecycle as life
from profiles.tls import gateway

ROOT = gateway.ROOT
CONTROL = gateway.RUNTIME / "p10-control"
SOCKET = CONTROL / "ipc.sock"
MARKER = gateway.RUNTIME / "p10-active-profile.json"
FIELDS = ("pid", "start_time", "pgid", "command_sha256", "executable", "cwd", "uid")
ACTIONS = frozenset({
    "status",
    "health-check",
    "prepare-stop",
    "demo",
    "reset-demo",
    "stop-demo",
    "demo-audit",
    "reset-sentinel-seed",
    "reset-boundary-probes",
    "reset-sentinel-audit",
})
_MANAGERS: dict[int, subprocess.Popen] = {}
_DIRECT_CHILDREN: dict[int, tuple[str, str, subprocess.Popen]] = {}
_ACTIVE_ACTIONS: set[int] = set()
API_START_TIMEOUT = 90
API_START_ATTEMPTS = 2
# Two API attempts plus owned-child cleanup and the remaining services.
MANAGER_START_TIMEOUT = API_START_TIMEOUT * API_START_ATTEMPTS + 60


class _ApiReadinessTimeout(RuntimeError):
    """Retryable only after the API adapter has completed its normal rollback."""


class _ManagerShutdown(BaseException):
    """Interrupt startup/action work so its local finally can reap the child."""


class _ShutdownBlocked(RuntimeError):
    """Keep the marker and manager lock when safety cannot be established."""


def _track_child(profile: str, role: str, process: subprocess.Popen) -> None:
    _DIRECT_CHILDREN[process.pid] = (profile, role, process)


def _forget_child(process: subprocess.Popen) -> None:
    if process.returncode is None:
        raise RuntimeError("P10 cannot forget a child before it has been waited")
    current = _DIRECT_CHILDREN.get(process.pid)
    if current is not None and current[2] is process:
        _DIRECT_CHILDREN.pop(process.pid, None)


def _wait_or_stop_child(process: subprocess.Popen, *, kind: str) -> None:
    from native.core.process_control import stop_group

    if process.returncode is None:
        stop_group(process, kind=kind)
    else:
        process.wait()
    if process.returncode is None:
        process.wait()
    if process.returncode is None:
        raise RuntimeError(f"P10 {kind} child has not been reaped")


def _socket_identity() -> tuple[int, int, int, int, int]:
    info = SOCKET.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("P10 control socket is not owned private IPC")
    return info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode), info.st_nlink


def _unlink_owned_socket(identity: tuple[int, int, int, int, int] | None) -> None:
    if identity is None:
        return
    try:
        current = _socket_identity()
    except FileNotFoundError:
        return
    if current != identity:
        raise RuntimeError("P10 control socket changed identity; preserving it for recovery")
    SOCKET.unlink()


def _unlink_owned_marker(original: bytes | None) -> None:
    if original is None:
        return
    current = life._private_file(MARKER, maximum=65536)
    if current != original:
        raise RuntimeError("P10 active marker bytes changed; preserving it for recovery")
    MARKER.unlink()


def _has_application_children(profile: str, config: life.InstanceConfig) -> bool:
    if any(key[0] == profile for key in life._PROCESSES):
        return True
    if any(value[0] == profile and value[1] in {"p07-api", "serial-worker", "static-ui"} for value in _DIRECT_CHILDREN.values()):
        return True
    api_owner = config.service_root / "api.owner.json"
    app_owner = config.application_root / "process.json"
    if api_owner.exists() or api_owner.is_symlink() or app_owner.exists() or app_owner.is_symlink():
        return True
    if any(life._owner_path(config, role).exists() or life._owner_path(config, role).is_symlink() for role in ("serial-worker", "static-ui")):
        return True
    return False


def _reap_direct_children(profile: str, config: life.InstanceConfig) -> None:
    """Reap every direct child this manager registered, including partial starts."""
    from native.core.process_control import stop_group

    candidates: dict[int, tuple[str, subprocess.Popen]] = {}
    for pid, (child_profile, role, process) in list(_DIRECT_CHILDREN.items()):
        if child_profile == profile:
            candidates[pid] = (role, process)
    for (child_profile, role), process in list(life._PROCESSES.items()):
        if child_profile == profile:
            candidates[process.pid] = (role, process)

    for pid, (role, process) in candidates.items():
        if process.returncode is None:
            stop_group(process, kind=f"p10-{role}")
        else:
            process.wait()
        if process.returncode is None:
            process.wait()
        if process.returncode is None:
            raise RuntimeError(f"P10 {role} child {pid} remains unreaped")
        _forget_child(process)
        key = (profile, role)
        if life._PROCESSES.get(key) is process:
            life._PROCESSES.pop(key, None)


def _stop_application_safely(config: life.InstanceConfig, api: "Api", tls: "Gateway") -> dict:
    """Require the real P07 stop proof before terminating any application child."""
    from profiles.tls import benchmark_gateway

    has_children = _has_application_children(config.profile, config)
    try:
        tls.retire_exited()
        api.retire_exited(config)
        api_state = api.status(config)
    except BaseException as error:
        raise _ShutdownBlocked(f"P10 API ownership could not be verified: {type(error).__name__}") from None
    if has_children:
        try:
            decision = api.prepare_stop(config)
        except BaseException as error:
            raise _ShutdownBlocked(f"P07 prepare-stop could not establish safety: {type(error).__name__}") from None
        if decision.get("safe_to_stop") is not True:
            raise _ShutdownBlocked("P07 prepare-stop did not prove a safe terminal/recovered boundary")

    if api_state.get("status") == "running":
        # lifecycle repeats the P07 proof before its ordered UI/worker/API/TLS stop.
        # If that second proof fails, restore this manager's service set below.
        try:
            result = life.stop_release_services(config, api=api, gateway=tls)
        except BaseException:
            try:
                tls.start(config)
                life.start_release_services(config, api=api, gateway=tls, nginx_environment={})
                _open_admission_when_ready(config)
            except BaseException as restore_error:
                raise _ShutdownBlocked(f"P10 stop was partial and service restoration failed: {type(restore_error).__name__}") from None
            raise
        if result.get("status") != "stopped":
            raise _ShutdownBlocked("P10 lifecycle did not confirm the application stopped")
    else:
        # A worker/UI can exist during a partial startup even without an API
        # process.json. The proof above is still required before direct-child reap.
        app_owner = config.application_root / "process.json"
        if app_owner.exists() or app_owner.is_symlink():
            raise _ShutdownBlocked("P10 API application owner exists without a validated API sidecar")
        for role in ("static-ui", "serial-worker"):
            path = life._owner_path(config, role)
            if path.exists() or path.is_symlink():
                life.stop_owned(config, role)
        if api.status(config).get("status") != "stopped":
            raise _ShutdownBlocked("P10 partial API process remains registered")

    try:
        _reap_direct_children(config.profile, config)
        # The legacy lifecycle sees only the original gateway. If it exited
        # first, its still-live benchmark sibling must also be stopped.
        if benchmark_gateway._PROCESS is not None:
            tls.stop(config)
    except BaseException as error:
        raise _ShutdownBlocked(f"P10 stop could not reap a direct child: {type(error).__name__}") from None
    return {"status": "stopped"}


def _raw_now() -> float:
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def _api_readiness_probe(timeout: float) -> str:
    """Classify only fixed health results; never log bodies or credentials."""
    from . import acceptance

    try:
        status, body = acceptance._api_request("GET", "/health", timeout=timeout)
    except acceptance.AcceptanceBlocked as error:
        cause = error.__cause__
        # urllib wraps connection errors in URLError.reason.
        cause = getattr(cause, "reason", cause)
        if isinstance(cause, TimeoutError):
            return "request_timeout"
        if isinstance(cause, ConnectionRefusedError):
            return "connection_refused"
        return "transport_or_invalid_response"
    if status != 200:
        return f"http_{status}"
    return "ready" if body == {"status": "ok"} else "unexpected_health_response"


def _private_control() -> None:
    gateway._private_dir(gateway.RUNTIME, boundary=gateway.RUNTIME.parent)
    life._private_tree(CONTROL, boundary=gateway.RUNTIME)


def _socket_owned() -> None:
    info = SOCKET.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("P10 control socket is not owned private IPC")


def _child_environment(profile: str) -> dict[str, str]:
    framework = gateway.RUNTIME.parent / "framework"
    environment = {
        "HOME": os.environ["HOME"],
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PATH": f"{ROOT}/.runtime/tools:/usr/local/bin:/usr/bin:/bin",
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "UV_PROJECT_ENVIRONMENT": str(framework / "venv"),
        "UV_NO_SYNC": "1",
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "PQFIN_DEMO_PROFILE": profile,
        "DEMO_MODE": "true",
    }
    if "WSL_INTEROP" in os.environ:
        environment["WSL_INTEROP"] = os.environ["WSL_INTEROP"]
    for name in ("PQC_PAYMENT_ENABLED", "PQC_LEGACY_HISTORY_ENABLED"):
        value = os.environ.get(name, "true")
        if value not in {"true", "false"}:
            raise RuntimeError("Optional assembly flags must be explicit booleans")
        environment[name] = value
    return environment


def _run_action(config: life.InstanceConfig, action: str) -> dict:
    child_actions = {
        "demo-audit",
        "reset-sentinel-seed",
        "reset-boundary-probes",
        "reset-sentinel-audit",
    }
    if action not in {"provision", "health-check", "prepare-stop", "demo", "reset-demo", *child_actions}:
        raise RuntimeError("P10 subprocess action is outside the fixed set")
    if action in child_actions and config.profile != "clean":
        raise RuntimeError("P10 audit and reset sentinel actions are bound to the clean profile")
    module = {
        "provision": "deploy.phase1.provision",
        "reset-demo": "deploy.phase1.acceptance",
        **{name: "deploy.phase1.acceptance_actions" for name in child_actions},
    }.get(action, "deploy.phase1.acceptance")
    argv = [str(config.python_binary), "-B", "-m", module]
    if action == "reset-demo":
        argv.extend(("reset-demo", "--yes-test-data"))
    elif action in child_actions:
        argv.append(action)
    elif action != "provision":
        argv.append(action)
    # Only the child emits a whitelisted summary. Its private diagnostics stay
    # in profile storage; credentials, HTTP bodies and tokens are never returned.
    from uuid import uuid4

    from native.core.process_control import wait_process

    log = config.service_root / f"action-{action}-{uuid4().hex}.log"
    process = None
    code = None
    try:
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            process = subprocess.Popen(argv, cwd=ROOT, env=_child_environment(config.profile), stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, umask=0o077)
            _track_child(config.profile, f"action-{action}", process)
            _ACTIVE_ACTIONS.add(process.pid)
        if process is None:
            raise RuntimeError("P10 child spawn returned no process handle")
        budget = {
            "demo": 2500,
            "demo-audit": 120,
            "health-check": 700,
            "prepare-stop": 660,
            "reset-demo": 1200,
            "reset-sentinel-seed": 30,
            "reset-boundary-probes": 30,
            "reset-sentinel-audit": 30,
        }.get(action, 600)
        code = wait_process(process, budget, kind=f"p10-{action}", deadline_clock=_raw_now)
    finally:
        if process is not None:
            try:
                _wait_or_stop_child(process, kind=f"p10-{action}")
            finally:
                _ACTIVE_ACTIONS.discard(process.pid)
                if process.returncode is not None:
                    _forget_child(process)
    if process is None or code is None:
        raise RuntimeError("P10 child action did not produce a completed wait result")
    if code:
        raise RuntimeError(f"P10 fixed child {action} failed with exit {code}; inspect private action log")
    raw = life._private_file(log, maximum=16 * 1024 * 1024)
    lines = raw.splitlines()
    if not lines or len(lines[-1]) > 65536:
        raise RuntimeError("P10 child summary exceeds its bound")
    value = json.loads(lines[-1])
    if not isinstance(value, dict) or value.get("status") not in {
        "PASS",
        "provisioned",
        "initialized",
        "already_provisioned",
        "upgraded",
        "reset",
        "RESET",
        "SAFE",
        "OBSERVED",
    }:
        raise RuntimeError("P10 child did not return a valid bounded status")
    if value["status"] == "upgraded" and action != "provision":
        raise RuntimeError("Only explicit provision may report a migration upgrade")
    if action in child_actions and (
        value.get("status") != "SAFE"
        or type(value.get("assertions")) is not int
        or value["assertions"] <= 0
        or value.get("profile_id") != "clean"
        or value.get("observations_only") is not True
        or value.get("formal_p10_pass") is not False
        or value.get("private_values_emitted") is not False
    ):
        raise RuntimeError("P10 audit/sentinel summary is not the fixed non-PASS observation envelope")
    return value


def _restore_exited_worker_for_stop(config: life.InstanceConfig) -> None:
    """Let a replacement lease recover unfinished work with admission closed."""
    process = life._PROCESSES.get((config.profile, "serial-worker"))
    path = life._owner_path(config, "serial-worker")
    if process is None or not path.exists():
        return
    recorded = json.loads(life._private_file(path))
    if life.reap_exited_child(process, recorded["process"]):
        life.stop_owned(config, "serial-worker")
        life.start_serial_worker(config)


class Api:
    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None

    def _path(self, config: life.InstanceConfig) -> Path:
        return config.service_root / "api.owner.json"

    def retire_exited(self, config: life.InstanceConfig) -> None:
        path = self._path(config)
        if self.process is None or not path.exists():
            return
        raw = life._private_file(path)
        recorded = json.loads(raw)
        app_path = config.application_root / "process.json"
        app_raw = life._private_file(app_path)
        if json.loads(app_raw) != {key: recorded[key] for key in FIELDS}:
            raise RuntimeError("Exited API sidecars disagree; preserving both")
        if life.reap_exited_child(self.process, recorded):
            life.retain_exited_record(app_path, app_raw)
            life.retain_exited_record(path, raw)
            _forget_child(self.process)
            self.process = None

    def status(self, config: life.InstanceConfig) -> dict:
        path = self._path(config)
        if not path.exists():
            return {"status": "stopped"}
        recorded = json.loads(life._private_file(path))
        identity = life.validate_p07_api_record(recorded, config)
        return {"status": "running", "identity": asdict(identity)}

    def start(self, config: life.InstanceConfig) -> dict:
        if self._path(config).exists():
            return self.status(config)
        for attempt in range(1, API_START_ATTEMPTS + 1):
            try:
                return self._start_once(config)
            except _ApiReadinessTimeout as error:
                if attempt == API_START_ATTEMPTS:
                    raise
                # _start_once has reaped this exact child and removed only its
                # own partial registration. Cleanup/identity errors never retry.
                logging.getLogger(__name__).warning("%s; owned child safely reaped; retrying once", error)
        raise RuntimeError("P10 API startup attempts exhausted")

    def _start_once(self, config: life.InstanceConfig) -> dict:
        life._assert_port_free(20999)
        if (config.application_root / "process.json").exists():
            raise RuntimeError("P10 application already has a process owner record")
        record = None
        log = config.service_root / "api.log"
        self.process = None
        try:
            descriptor = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "ab") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                    raise RuntimeError("P10 API log is not private")
                self.process = subprocess.Popen(
                    [str(config.python_binary), "-B", "-m", "granian", "--interface", "asgi", "--host", "127.0.0.1", "--port", "20999", "--workers", "1", "deploy.phase1.entrypoint:app"],
                    cwd=ROOT,
                    env=_child_environment(config.profile),
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    umask=0o077,
                )
                _track_child(config.profile, "p07-api", self.process)
            if self.process is None:
                raise RuntimeError("P10 API spawn returned no process handle")
            deadline = _raw_now() + API_START_TIMEOUT
            exec_deadline = deadline - API_START_TIMEOUT + 3
            attempts = 0
            last_result = "not_probed"
            while _raw_now() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("P10 API exited before readiness")
                identity = life._identity(self.process.pid)
                # Granian's direct master stays in ROOT. Its ASGI worker
                # configures the profile and changes only its own cwd.
                try:
                    life.validate_p07_api_record(asdict(identity), config)
                except RuntimeError:
                    # Popen can return before its child completes exec. Require
                    # the exact identity before probing or registering readiness.
                    if _raw_now() >= exec_deadline:
                        raise
                    time.sleep(0.05)
                    continue
                attempts += 1
                last_result = _api_readiness_probe(max(0.001, min(10, deadline - _raw_now())))
                if last_result == "ready":
                    break
                if last_result != "connection_refused":
                    logging.getLogger(__name__).warning("P10 API startup probe attempt=%d result=%s", attempts, last_result)
                time.sleep(1.25)
            else:
                raise _ApiReadinessTimeout(f"P10 API readiness deadline expired: attempts={attempts}, last_result={last_result}")
            record = asdict(identity)
            life.validate_p07_api_record(record, config)
            life._write_new_private(self._path(config), record)
            life._write_new_private(config.application_root / "process.json", {key: record[key] for key in FIELDS})
            return self.status(config)
        except BaseException:
            process = self.process
            if process is not None:
                _wait_or_stop_child(process, kind="p10-api")
                _forget_child(process)
                self.process = None
            for path in (self._path(config), config.application_root / "process.json"):
                if path.exists() and record is not None:
                    expected = record if path == self._path(config) else {key: record[key] for key in FIELDS}
                    if json.loads(life._private_file(path)) != expected:
                        raise RuntimeError("P10 partial API registration changed")
                    path.unlink()
            raise

    def prepare_stop(self, config: life.InstanceConfig) -> dict:
        from benchmark.store import Store
        from benchmark.types import TERMINAL

        store = Store()
        with store.lock():
            store.write_json(store.path("admission.json"), {"accepting": False})
        active = store.path("active.json")
        if active.exists():
            group_id = store.read_json(active)["group_id"]
            group = store.read_json(store.group_path(group_id) / "config.json")
            store.request_cancel(group["owner_id"], group_id)
            if store.read_json(store.group_path(group_id) / "status.json")["status"] not in TERMINAL:
                _restore_exited_worker_for_stop(config)
            deadline = _raw_now() + 155
            while store.read_json(store.group_path(group_id) / "status.json")["status"] not in TERMINAL:
                if _raw_now() >= deadline:
                    raise RuntimeError("Benchmark worker has not reached a safe terminal boundary")
                time.sleep(0.2)
        if os.environ.get("PQC_LEGACY_HISTORY_ENABLED", "false") == "false":
            return {"status": "SAFE", "safe_to_stop": True, "profile_id": config.profile, "benchmark_only": True}
        return _run_action(config, "prepare-stop")

    def stop(self, config: life.InstanceConfig) -> dict:
        if self.status(config)["status"] == "stopped":
            return {"status": "stopped"}
        if self.process is None:
            raise RuntimeError("P10 API is not this manager's direct child")
        from native.core.process_control import stop_group

        recorded = json.loads(life._private_file(self._path(config)))
        application_record = {key: recorded[key] for key in FIELDS}
        if json.loads(life._private_file(config.application_root / "process.json")) != application_record:
            raise RuntimeError("P10 API application identity differs from its owner sidecar")
        stop_group(self.process, kind="p10-api")
        self.process.wait()
        _forget_child(self.process)
        self.process = None
        path = self._path(config)
        life._private_file(path)
        path.unlink()
        if json.loads(life._private_file(config.application_root / "process.json")) != application_record:
            raise RuntimeError("P10 API identity changed during its controlled stop")
        (config.application_root / "process.json").unlink()
        return {"status": "stopped"}


class Gateway:
    def __init__(self) -> None:
        self._started_pid: int | None = None

    def retire_exited(self) -> None:
        from profiles.tls import benchmark_gateway

        for module, filename in ((gateway, "process.json"), (benchmark_gateway, "owner.json")):
            process = module._PROCESS
            path = module.RUNTIME / filename
            if process is None or not path.exists():
                continue
            raw = life._private_file(path)
            saved = json.loads(raw)
            owner = saved["identity"] if module is benchmark_gateway else saved
            identity = {"pid": owner["pid"], "start_time": owner["starttime"], "pgid": owner["pgid"], "session": owner["session"], "uid": os.getuid()}
            if not life.reap_exited_child(process, identity):
                continue
            if module is benchmark_gateway:
                benchmark_gateway.recover_dead_owner()
            else:
                pid_path = gateway.RUNTIME / "nginx.pid"
                if pid_path.exists():
                    pid_raw = life._private_file(pid_path)
                    if pid_raw.strip() != str(process.pid).encode():
                        raise RuntimeError("Exited TLS PID file changed")
                    life.retain_exited_record(pid_path, pid_raw)
                life.retain_exited_record(path, raw)
            if module is benchmark_gateway:
                benchmark_gateway._PROCESS = None
            else:
                gateway._PROCESS = None

    def status(self, config: life.InstanceConfig) -> dict:
        state = gateway.status()
        if state["status"] == "running":
            identity = life._identity(state["pid"])
            state["identity"] = asdict(identity)
        return state

    def start(self, config: life.InstanceConfig) -> dict:
        before = self.status(config)
        gateway.start()
        from profiles.tls import benchmark_gateway

        state = self.status(config)
        if before.get("status") != "running" and state.get("status") == "running":
            self._started_pid = state.get("pid") if type(state.get("pid")) is int else None
        previous_benchmark = benchmark_gateway._PROCESS
        try:
            relay = benchmark_gateway.start(relay_only=True)
            if relay.get("ports"):
                raise RuntimeError("Benchmark relay still owns legacy TLS listeners")
        except BaseException:
            if previous_benchmark is None and benchmark_gateway._PROCESS is not None:
                benchmark_gateway.stop()
            if before.get("status") != "running":
                self.stop(config)
            raise
        return state

    def stop(self, config: life.InstanceConfig) -> dict:
        from profiles.tls import benchmark_gateway

        self.retire_exited()
        if benchmark_gateway._PROCESS is not None:
            benchmark_gateway.stop()
        else:
            benchmark_gateway.recover_dead_owner()
            if benchmark_gateway.status()["status"] != "stopped":
                raise RuntimeError("Benchmark gateway is not this manager's direct child")
        state = self.status(config)
        pid = state.get("pid")
        gateway.stop()
        if gateway._PROCESS is not None and gateway._PROCESS.pid == pid:
            gateway._PROCESS.wait(timeout=10)
            gateway._PROCESS = None
        if type(pid) is int:
            deadline = _raw_now() + 10
            while _raw_now() < deadline:
                try:
                    waited, _ = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    break  # A previously-running/borrowed P05 gateway is not this manager's child.
                if waited == pid:
                    break
                time.sleep(0.05)
            else:
                if self._started_pid == pid:
                    raise RuntimeError("P10-owned P05 gateway leader was not reaped after its controlled stop")
        self._started_pid = None
        return self.status(config)


def _set_admission(accepting: bool) -> None:
    from benchmark.store import Store

    store = Store()
    with store.lock():
        store.write_json(store.path("admission.json"), {"accepting": accepting})


def require_worker_ready(config: life.InstanceConfig) -> None:
    from benchmark.store import Store
    from tools.transport.process import identity

    worker = life._verify_owned(config, "serial-worker")[1]
    store = Store()
    current = identity(worker.pid)
    if current is None or store.read_json(store.path("worker-ready.json")).get("worker") != current:
        raise RuntimeError("Worker has not acquired its lease and completed recovery")


def _open_admission_when_ready(config: life.InstanceConfig) -> None:
    deadline = _raw_now() + 30
    while True:
        life._verify_owned(config, "serial-worker")
        try:
            require_worker_ready(config)
            break
        except (FileNotFoundError, RuntimeError):
            if _raw_now() >= deadline:
                raise RuntimeError("Worker recovery/readiness deadline expired") from None
            time.sleep(0.1)
    _set_admission(True)


def _service_state(config: life.InstanceConfig, api: Api, tls: Gateway, *, recovering: bool) -> dict:
    from profiles.tls import benchmark_gateway

    components = {}
    benchmark = {"status": "unavailable"}
    for name, inspect in (("api", lambda: api.status(config)), ("tls", lambda: tls.status(config)), ("benchmark_tls", benchmark_gateway.status)):
        try:
            state = inspect()
            components[name] = state["status"]
            if name == "benchmark_tls":
                benchmark = state
        except Exception as error:
            components[name] = "unavailable:" + type(error).__name__
    for role in ("static-ui", "serial-worker"):
        try:
            life._verify_owned(config, role)
            if role == "serial-worker":
                require_worker_ready(config)
            components[role] = "running"
        except Exception as error:
            components[role] = "unavailable:" + type(error).__name__
    return {
        "status": "running" if not recovering and all(value == "running" for value in components.values()) else "BLOCKED",
        "profile_id": config.profile,
        "api": components["api"],
        "tls": components["tls"],
        "benchmark_tls": benchmark,
        "components": components,
        "owner_pid": os.getpid(),
    }


def _write_marker(profile: str) -> dict:
    owner = asdict(life._identity(os.getpid()))
    record = {"schema_version": "1.0.0", "project_id": life.PROJECT_ID, "profile_id": profile, "owner_identity": {key: owner[key] for key in FIELDS}}
    life._write_new_private(MARKER, record)
    return record


def _pause_application(config: life.InstanceConfig, api: Api, tls: Gateway) -> dict:
    """Keep the profile lock, marker and TLS live during controlled reset."""
    decision = api.prepare_stop(config)
    if decision.get("safe_to_stop") is not True:
        raise _ShutdownBlocked("P10 reset could not prove every active Run terminal or recovered")
    try:
        ui = life._owner_path(config, "static-ui")
        if ui.exists():
            life.stop_owned(config, "static-ui")
        worker = life._owner_path(config, "serial-worker")
        if worker.exists():
            life.stop_owned(config, "serial-worker")
        api.stop(config)
        if api.status(config)["status"] != "stopped":
            raise RuntimeError("P10 reset requires the API and worker to be reaped")
    except BaseException:
        try:
            life.start_release_services(config, api=api, gateway=tls, nginx_environment={})
        except BaseException as restore_error:
            raise _ShutdownBlocked(f"P10 reset pause was partial and restoration failed: {type(restore_error).__name__}") from None
        raise
    return decision


def _receive_request(connection: socket.socket) -> bytes:
    data = bytearray()
    while True:
        block = connection.recv(1025 - len(data))
        if not block:
            raise RuntimeError("P10 IPC request ended before its newline")
        data.extend(block)
        if len(data) > 1024:
            raise RuntimeError("P10 IPC request exceeded its fixed bound")
        if b"\n" in data:
            if not data.endswith(b"\n") or data.count(b"\n") != 1:
                raise RuntimeError("P10 IPC has trailing or multiple frames")
            return bytes(data[:-1])


def _new_control_server() -> tuple[socket.socket, tuple[int, int, int, int, int]]:
    if SOCKET.exists() or SOCKET.is_symlink():
        raise RuntimeError("P10 will not replace a pre-existing manager socket")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound_identity = None
    try:
        with _control_socket_address() as address:
            server.bind(address)
        bound = SOCKET.lstat()
        bound_identity = (bound.st_dev, bound.st_ino, bound.st_uid, bound.st_nlink)
        os.chmod(SOCKET, 0o600)
        identity = _socket_identity()
        server.listen(4)
        server.settimeout(1)
        return server, identity
    except BaseException:
        server.close()
        if bound_identity is not None:
            try:
                current = SOCKET.lstat()
                current_identity = (current.st_dev, current.st_ino, current.st_uid, current.st_nlink)
                if stat.S_ISSOCK(current.st_mode) and current_identity == bound_identity:
                    SOCKET.unlink()
            except FileNotFoundError:
                pass
        raise


@contextmanager
def _control_socket_address() -> Iterator[str]:
    """Address the same private socket through a held directory, within sun_path."""
    descriptor = os.open(CONTROL, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError("P10 control directory is not owned private IPC")
        if CONTROL.resolve(strict=True) != CONTROL:
            raise RuntimeError("P10 control directory must be canonical")
        yield f"/proc/self/fd/{descriptor}/{SOCKET.name}"
    finally:
        os.close(descriptor)


def _serve_loop(
    profile: str,
    config: life.InstanceConfig,
    api: Api,
    tls: Gateway,
    server: socket.socket,
    *,
    tls_created: bool,
    phase: dict[str, bool],
    recovery: bool = False,
) -> bool:
    """Serve the closed local action set; return true only after safe stop."""
    while not phase["closing"]:
        try:
            connection, _ = server.accept()
        except socket.timeout:
            continue
        with connection:
            connection.settimeout(5)
            _, uid, _ = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                continue
            try:
                request = _receive_request(connection)
                value = json.loads(request)
                if len(request) > 1024 or not isinstance(value, dict) or set(value) != {"action", "yes_test_data"}:
                    raise RuntimeError("invalid P10 IPC request")
                action = value["action"]
                if action not in ACTIONS or type(value["yes_test_data"]) is not bool:
                    raise RuntimeError("unknown P10 IPC action")
                if action == "reset-demo" and value["yes_test_data"] is not True:
                    raise RuntimeError("reset-demo requires --yes-test-data")
                recovering = recovery or phase.get("recovery", False)
                if recovering and action not in {"status", "prepare-stop", "stop-demo"}:
                    raise RuntimeError("P10 recovery endpoint accepts only inspection or safe stop")
                if action == "status":
                    reply = _service_state(config, api, tls, recovering=recovering)
                elif action == "stop-demo":
                    reply = _stop_application_safely(config, api, tls)
                    try:
                        if tls_created and tls.status(config)["status"] == "running":
                            tls.stop(config)
                    except BaseException as error:
                        raise _ShutdownBlocked(f"P10 stop could not stop its TLS child: {type(error).__name__}") from None
                    phase["stopped"] = True
                    phase["closing"] = True
                elif action in {"reset-demo", "reset-boundary-probes"}:
                    _pause_application(config, api, tls)
                    try:
                        reply = _run_action(config, action)
                    finally:
                        try:
                            life.start_release_services(config, api=api, gateway=tls, nginx_environment={})
                            _open_admission_when_ready(config)
                        except BaseException as restore_error:
                            raise _ShutdownBlocked(f"P10 reset could not restore the serving lifecycle: {type(restore_error).__name__}") from None
                elif action in {"demo-audit", "reset-sentinel-seed", "reset-boundary-probes", "reset-sentinel-audit"}:
                    reply = _run_action(config, action)
                else:
                    reply = _run_action(config, action)
            except _ShutdownBlocked as error:
                reply = {"status": "BLOCKED", "reason": str(error)}
                if str(error).startswith(("P10 reset", "P10 stop was partial", "P10 lifecycle did not confirm")):
                    phase["recovery"] = True
            except Exception as error:
                reply = {"status": "BLOCKED", "error_type": type(error).__name__}
            raw_reply = json.dumps(reply, separators=(",", ":")).encode()
            if len(raw_reply) > 65536:
                raw_reply = b'{"status":"BLOCKED","reason":"reply exceeds fixed bound"}'
            try:
                connection.sendall(raw_reply)
            except OSError:
                # Closing a CLI/terminal must not shut down a healthy manager.
                pass
    return phase["stopped"]


def serve(profile: str, *, provision_only: bool = False) -> None:
    if profile not in {"main", "clean"} or Path.cwd() != ROOT:
        raise RuntimeError("P10 manager requires a fixed profile and bound repo cwd")
    os.environ["PQFIN_DEMO_PROFILE"] = profile
    _private_control()
    lock_path = CONTROL / "deployment.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        os.close(descriptor)
        raise RuntimeError("P10 deployment lock is not private")
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    marker = None
    marker_bytes = None
    api, tls = Api(), Gateway()
    config = None
    server = None
    socket_identity = None
    tls_created = False
    primary_error = None
    cleanup_error = None
    phase = {
        "serving": False,
        "closing": False,
        "cleaning": False,
        "stopped": False,
        "recovery": False,
        "recording_marker": False,
        "startup_cancel": False,
    }
    old_handlers = {signal.SIGTERM: signal.getsignal(signal.SIGTERM), signal.SIGINT: signal.getsignal(signal.SIGINT)}

    def manager_signal(_number: int, _frame: object) -> None:
        if phase["cleaning"]:
            return
        if phase["recording_marker"]:
            phase["startup_cancel"] = True
            return
        if phase["serving"]:
            phase["closing"] = True
            return
        raise _ManagerShutdown()

    def cleanup_once() -> None:
        if config is None:
            return
        if not provision_only and not phase["stopped"]:
            _stop_application_safely(config, api, tls)
        _reap_direct_children(profile, config)
        from profiles.tls import benchmark_gateway

        if benchmark_gateway._PROCESS is not None:
            benchmark_gateway.stop()
        if tls_created and tls.status(config)["status"] == "running":
            tls.stop(config)

    def release_owned_state() -> None:
        nonlocal server
        if marker is not None and marker_bytes is None:
            raise RuntimeError("P10 cannot verify the exact bytes of its marker")
        if marker_bytes is not None and life._private_file(MARKER, maximum=65536) != marker_bytes:
            raise RuntimeError("P10 active marker changed; preserving it for recovery")
        if socket_identity is not None and _socket_identity() != socket_identity:
            raise RuntimeError("P10 control socket changed; preserving it for recovery")
        phase["cleaning"] = True
        if server is not None:
            server.close()
            server = None
        _unlink_owned_socket(socket_identity)
        _unlink_owned_marker(marker_bytes)
        for number, handler in old_handlers.items():
            signal.signal(number, handler)
        os.close(descriptor)

    try:
        # Install handlers before marker, TLS, API, worker, or UI startup.
        signal.signal(signal.SIGTERM, manager_signal)
        signal.signal(signal.SIGINT, manager_signal)
        if MARKER.exists() or MARKER.is_symlink() or SOCKET.exists() or SOCKET.is_symlink():
            raise RuntimeError("P10 active marker/socket already exists; verify its owner before recovery")
        phase["recording_marker"] = True
        marker = _write_marker(profile)
        marker_bytes = life._private_file(MARKER, maximum=65536)
        phase["recording_marker"] = False
        if phase["startup_cancel"]:
            raise _ManagerShutdown()
        config = assets.instance_config(profile)
        tls_created = tls.status(config)["status"] != "running"
        tls.start(config)
        life.validate_config(config)
        if provision_only:
            reply = _run_action(config, "provision")
            print(json.dumps(reply))
            phase["stopped"] = True
        else:
            _set_admission(False)
            life.start_release_services(config, api=api, gateway=tls, nginx_environment={})
            _open_admission_when_ready(config)
            server, socket_identity = _new_control_server()
            phase["serving"] = True
            phase["stopped"] = _serve_loop(
                profile,
                config,
                api,
                tls,
                server,
                tls_created=tls_created,
                phase=phase,
            )
    except _ManagerShutdown:
        # Startup/action code unwinds through its own child-reap finally blocks.
        pass
    except BaseException as error:
        primary_error = error
    finally:
        phase["cleaning"] = True
        phase["serving"] = False
        phase["closing"] = True
        try:
            cleanup_once()
        except BaseException as error:
            cleanup_error = error

        # An unsafe startup/stop keeps this manager, lock, marker and control
        # endpoint alive. Recovery exposes only status, prepare-stop and retry-stop.
        if cleanup_error is not None and config is not None:
            print(json.dumps({"status": "BLOCKED", "reason_type": type(cleanup_error).__name__}), flush=True)
            try:
                if server is None:
                    server, socket_identity = _new_control_server()
                phase.update({"cleaning": False, "serving": True, "closing": False, "stopped": False})
                phase["stopped"] = _serve_loop(
                    profile,
                    config,
                    api,
                    tls,
                    server,
                    tls_created=tls_created,
                    phase=phase,
                    recovery=True,
                )
                phase["cleaning"] = True
                phase["serving"] = False
                phase["closing"] = True
                cleanup_error = None
                cleanup_once()
            except BaseException as error:
                cleanup_error = error

        if cleanup_error is None:
            try:
                release_owned_state()
            except BaseException as error:
                cleanup_error = error

        if cleanup_error is not None:
            # Keep the deployment flock and exact recovery evidence. If the
            # recovery socket could not be established, do not exit and orphan
            # children; an operator must recover this manager in place.
            print(json.dumps({"status": "BLOCKED", "reason_type": type(cleanup_error).__name__}), flush=True)
            phase["cleaning"] = False
            if config is not None and (server is None or server.fileno() < 0 or not SOCKET.exists()):
                try:
                    server, socket_identity = _new_control_server()
                except BaseException:
                    server = None
            phase["serving"] = server is not None
            phase["closing"] = False
            if server is not None and config is not None:
                while True:
                    try:
                        phase["stopped"] = _serve_loop(
                            profile,
                            config,
                            api,
                            tls,
                            server,
                            tls_created=tls_created,
                            phase=phase,
                            recovery=True,
                        )
                        phase.update({"cleaning": True, "serving": False, "closing": True})
                        cleanup_once()
                        release_owned_state()
                        break
                    except BaseException as error:
                        cleanup_error = error
                        phase.update({"cleaning": False, "serving": True, "closing": False, "stopped": False})
                        if server is None or server.fileno() < 0 or not SOCKET.exists():
                            try:
                                server, socket_identity = _new_control_server()
                            except BaseException:
                                server = None
                        if server is None:
                            phase["cleaning"] = True
                            while True:
                                time.sleep(1)
            else:
                phase["cleaning"] = True
                while True:
                    time.sleep(1)

    if primary_error is not None:
        raise primary_error


def request(action: str, *, yes_test_data: bool = False, deadline: float | None = None) -> dict:
    if action not in ACTIONS:
        raise RuntimeError("P10 client action is outside the fixed set")
    _private_control()
    _socket_owned()
    owner = _read_manager_owner()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        budget = {"status": 15, "demo": 2600, "reset-demo": 1400}.get(action, 800)
        if deadline is not None:
            budget = min(budget, deadline - _raw_now())
        if budget <= 0:
            raise RuntimeError("P10 internal action deadline expired")
        client.settimeout(budget)
        with _control_socket_address() as address:
            client.connect(address)
        client.sendall(json.dumps({"action": action, "yes_test_data": yes_test_data}).encode() + b"\n")
        chunks = bytearray()
        while block := client.recv(65537 - len(chunks)):
            chunks.extend(block)
            if len(chunks) > 65536:
                raise RuntimeError("P10 IPC reply exceeded its bound")
        value = json.loads(chunks)
        if not isinstance(value, dict):
            raise RuntimeError("P10 IPC reply is invalid")
        if action == "stop-demo" and value.get("status") == "stopped":
            exit_deadline = min(_raw_now() + 30, deadline) if deadline is not None else _raw_now() + 30
            while MARKER.exists() and _raw_now() < exit_deadline:
                if json.loads(life._private_file(MARKER)) != owner:
                    raise RuntimeError("P10 manager identity changed during shutdown")
                time.sleep(0.05)
            if MARKER.exists():
                raise RuntimeError("P10 manager did not release its exact profile marker")
            manager_pid = owner["owner_identity"]["pid"]
            process = _MANAGERS.get(manager_pid)
            if process is not None:
                while process.poll() is None and _raw_now() < exit_deadline:
                    time.sleep(0.05)
                if process.poll() is None:
                    raise RuntimeError("P10 manager remains alive in recovery; its children and lock were preserved")
                process.wait()
                _MANAGERS.pop(manager_pid, None)
            else:
                while _raw_now() < exit_deadline:
                    try:
                        stat_text = (Path("/proc") / str(manager_pid) / "stat").read_text(encoding="ascii")
                    except FileNotFoundError:
                        break
                    fields = stat_text[stat_text.rfind(")") + 2 :].split()
                    if not fields or fields[0] in {"Z", "X"}:
                        break
                    try:
                        current = asdict(life._identity(manager_pid))
                    except FileNotFoundError:
                        break
                    if {key: current[key] for key in FIELDS} != owner["owner_identity"]:
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError("P10 manager remains alive in recovery; its children and lock were preserved")
        return value


def _read_manager_owner() -> dict:
    value = json.loads(life._private_file(MARKER))
    if (
        set(value) != {"schema_version", "project_id", "profile_id", "owner_identity"}
        or value["schema_version"] != "1.0.0"
        or value["project_id"] != life.PROJECT_ID
        or value["profile_id"] not in {"main", "clean"}
    ):
        raise RuntimeError("P10 manager marker is outside the closed project schema")
    owner = value["owner_identity"]
    if not isinstance(owner, dict) or set(owner) != set(FIELDS):
        raise RuntimeError("P10 manager marker lacks its complete identity")
    identity = asdict(life._identity(owner["pid"]))
    if {key: identity[key] for key in FIELDS} != owner or identity["uid"] != os.getuid() or identity["cwd"] != str(ROOT) or identity["netns_inode"] != os.stat("/proc/self/ns/net").st_ino:
        raise RuntimeError("P10 manager process identity changed")
    command = (Path("/proc") / str(owner["pid"]) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    expected = [os.fsencode(gateway.RUNTIME.parent / "framework/venv/bin/python"), b"-B", b"-m", b"deploy.phase1.manager", b"__serve", b"--profile", value["profile_id"].encode()]
    if command != expected:
        raise RuntimeError("P10 owner is not the fixed persistent manager command")
    return value


def start(profile: str, *, deadline: float | None = None, report_progress: bool = False) -> dict:
    if profile not in {"main", "clean"} or Path.cwd() != ROOT:
        raise RuntimeError("P10 start requires its fixed profile and bound repository")
    _private_control()
    if MARKER.exists() or SOCKET.exists():
        owner = _read_manager_owner()
        if owner["profile_id"] != profile:
            raise RuntimeError("Another fixed P10 profile is already active")
        return request("status", deadline=deadline)
    log = CONTROL / f"manager-{profile}.log"
    if log.exists():
        life._private_file(log, maximum=16 * 1024 * 1024)
    process = None
    try:
        fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab") as output:
            python = gateway.RUNTIME.parent / "framework/venv/bin/python"
            process = subprocess.Popen(
                [str(python), "-B", "-m", "deploy.phase1.manager", "__serve", "--profile", profile],
                cwd=ROOT,
                env=_child_environment(profile),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
            _MANAGERS[process.pid] = process
        if process is None:
            raise RuntimeError("P10 manager spawn returned no process handle")
        started = _raw_now()
        next_notice = started + 10
        deadline = min(started + MANAGER_START_TIMEOUT, deadline) if deadline is not None else started + MANAGER_START_TIMEOUT
        while _raw_now() < deadline:
            if process.poll() is not None:
                raise RuntimeError("P10 manager exited; inspect the private manager log")
            if SOCKET.exists():
                owner = _read_manager_owner()
                if owner["owner_identity"]["pid"] != process.pid:
                    raise RuntimeError("P10 manager registration does not match its direct child")
                return request("status", deadline=deadline)
            if report_progress and _raw_now() >= next_notice:
                print(f"正在等待实验服务就绪（已等待 {int(_raw_now() - started)} 秒）……", flush=True)
                next_notice = _raw_now() + 10
            time.sleep(0.1)
        raise RuntimeError("P10 manager startup exceeded its bounded deadline")
    except BaseException as primary_error:
        if process is not None and process.poll() is None:
            try:
                process.send_signal(signal.SIGTERM)
            except ProcessLookupError:
                pass
            graceful_deadline = _raw_now() + 30
            while process.poll() is None and _raw_now() < graceful_deadline:
                time.sleep(0.05)
        if process is not None and process.poll() is None:
            raise RuntimeError("P10 manager did not complete safe startup rollback; retained its owner registration for recovery") from primary_error
        if process is not None:
            process.wait()
            _MANAGERS.pop(process.pid, None)
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["__serve", "provision-profile", "start-demo", *sorted(ACTIONS)])
    parser.add_argument("--profile", choices=["main", "clean"], default="main")
    parser.add_argument("--yes-test-data", action="store_true")
    args = parser.parse_args()
    if args.action == "__serve":
        serve(args.profile)
    elif args.action == "provision-profile":
        serve(args.profile, provision_only=True)
    elif args.action == "start-demo":
        print(json.dumps(start(args.profile)))
    else:
        print(json.dumps(request(args.action, yes_test_data=args.yes_test_data)))


if __name__ == "__main__":
    main()
