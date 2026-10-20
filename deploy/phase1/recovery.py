"""Retain only verified, fully stopped P10 main-profile owner records."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
import socket
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from deploy.phase1 import lifecycle as life
from deploy.phase1 import manager
from profiles.tls import gateway

_PORTS = (life.UI_PORT, life.API_PORT, *life.TLS_PORTS)
_PROFILE_IDS = ("main", "clean")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_PID_TEXT = re.compile(r"[0-9]+\Z")
_PROJECT_COMMAND_TAGS = (
    b"deploy.phase1.manager",
    b"deploy.phase1.worker",
    b"deploy.phase1.namespace",
    b"deploy.phase1.entrypoint",
)


@dataclass(frozen=True)
class _Record:
    name: str
    source: Path
    relative: str
    kind: str
    device: int
    inode: int
    size: int
    mode: int
    uid: int
    nlink: int
    mtime_ns: int
    sha256: str | None
    raw: bytes | None
    identity: dict[str, Any] | None


@dataclass(frozen=True)
class _HeldLock:
    path: Path
    descriptor: int
    device: int
    inode: int
    size: int
    mode: int
    uid: int
    nlink: int
    mtime_ns: int
    sha256: str


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _private_parent(path: Path) -> None:
    try:
        relative = path.parent.relative_to(gateway.RUNTIME)
    except ValueError as error:
        raise RuntimeError("recovery path is outside the fixed P05 runtime") from error
    gateway._private_dir(gateway.RUNTIME, boundary=gateway.RUNTIME.parent)
    current = gateway.RUNTIME
    for component in relative.parts:
        current = current / component
        gateway._private_dir(current, boundary=gateway.RUNTIME)


def _validate_existing_parent_chain(path: Path) -> None:
    try:
        relative = path.parent.relative_to(gateway.RUNTIME)
    except ValueError as error:
        raise RuntimeError("recovery path is outside the fixed P05 runtime") from error
    gateway._private_dir(gateway.RUNTIME, boundary=gateway.RUNTIME.parent)
    current = gateway.RUNTIME
    for component in relative.parts:
        current = current / component
        if not _present(current):
            break
        gateway._private_dir(current, boundary=gateway.RUNTIME)


def _strict_object(raw: bytes, *, label: str) -> dict[str, Any]:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise RuntimeError(f"{label} contains duplicate JSON members")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"{label} is malformed JSON") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} must be a JSON object")
    return value


def _stat_tuple(info: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        stat.S_IMODE(info.st_mode),
        info.st_uid,
        info.st_nlink,
        info.st_mtime_ns,
    )


def _capture(name: str, path: Path, kind: str) -> _Record | None:
    if not _present(path):
        return None
    _private_parent(path)
    info = path.lstat()
    mode = stat.S_IMODE(info.st_mode)
    raw: bytes | None = None
    digest: str | None = None
    if kind == "socket":
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or mode != 0o600 or info.st_nlink != 1:
            raise RuntimeError(f"{name} is not the expected private control socket")
        if _stat_tuple(path.lstat()) != _stat_tuple(info):
            raise RuntimeError(f"{name} changed while it was being inspected")
    elif kind == "file":
        raw = life._private_file(path, maximum=65536)
        digest = hashlib.sha256(raw).hexdigest()
        after = path.lstat()
        if _stat_tuple(after) != _stat_tuple(info):
            raise RuntimeError(f"{name} changed while it was being read")
    else:
        raise RuntimeError("internal recovery record kind is invalid")
    return _Record(
        name=name,
        source=path,
        relative=path.relative_to(gateway.RUNTIME).as_posix(),
        kind=kind,
        device=info.st_dev,
        inode=info.st_ino,
        size=info.st_size,
        mode=mode,
        uid=info.st_uid,
        nlink=info.st_nlink,
        mtime_ns=info.st_mtime_ns,
        sha256=digest,
        raw=raw,
        identity=None,
    )


def _with_identity(record: _Record, identity: dict[str, Any] | None) -> _Record:
    return _Record(
        name=record.name,
        source=record.source,
        relative=record.relative,
        kind=record.kind,
        device=record.device,
        inode=record.inode,
        size=record.size,
        mode=record.mode,
        uid=record.uid,
        nlink=record.nlink,
        mtime_ns=record.mtime_ns,
        sha256=record.sha256,
        raw=record.raw,
        identity=identity,
    )


def _fixed_config() -> life.InstanceConfig:
    lock, _binding, project = gateway._environment()
    if project.get("project_id") != life.PROJECT_ID:
        raise RuntimeError("P05 runtime binding belongs to a different project")
    data_root = Path(lock["runtime_data_root"])
    if gateway.RUNTIME != data_root / "tls-payments":
        raise RuntimeError("P10 recovery runtime differs from the frozen P05 binding")
    nginx = gateway._locked_binary("nginx", lock)
    python = data_root / "framework/venv/bin/python"
    if not python.is_file() or not os.access(python, os.X_OK):
        raise RuntimeError("the frozen P07 Python executable is unavailable")
    python_target = python.resolve(strict=True)
    try:
        python_target.relative_to(data_root / "framework/python")
    except ValueError as error:
        raise RuntimeError("P07 Python resolves outside its frozen private interpreter tree") from error
    interpreter_digest = lock.get("installed_tool_sha256", {}).get(str(python_target))
    if not isinstance(interpreter_digest, str) or not _HEX64.fullmatch(interpreter_digest) or hashlib.sha256(python_target.read_bytes()).hexdigest() != interpreter_digest:
        raise RuntimeError("P07 Python interpreter differs from the frozen environment lock")
    return life.InstanceConfig(
        repo_root=manager.ROOT,
        data_root=data_root,
        runtime_root=gateway.RUNTIME,
        profile="main",
        instance_root=gateway.RUNTIME / "p10-main",
        dist_sha256="",
        iconify_collections=(),
        nginx_binary=nginx,
        nginx_sha256=hashlib.sha256(nginx.read_bytes()).hexdigest(),
        python_binary=python,
    )


def _record_paths(config: life.InstanceConfig) -> tuple[tuple[str, Path, str], ...]:
    return (
        ("manager-marker", manager.MARKER, "file"),
        ("manager-socket", manager.SOCKET, "socket"),
        ("p05-tls-owner", gateway.RUNTIME / "process.json", "file"),
        ("p05-tls-pid", gateway.RUNTIME / "nginx.pid", "file"),
        ("main-api-owner", config.service_root / "api.owner.json", "file"),
        ("main-application-owner", config.application_root / "process.json", "file"),
        ("main-worker-owner", life._owner_path(config, "serial-worker"), "file"),
        ("main-static-ui-owner", life._owner_path(config, "static-ui"), "file"),
        ("main-static-ui-pid", config.nginx_root / "nginx.pid", "file"),
    )


def _sidecar_paths(config: life.InstanceConfig) -> tuple[Path, ...]:
    return tuple(path for name, path, _kind in _record_paths(config) if name != "manager-marker")


def _manager_identity(record: dict[str, Any], config: life.InstanceConfig) -> dict[str, Any]:
    fields = set(manager.FIELDS)
    if set(record) != {"schema_version", "project_id", "profile_id", "owner_identity"}:
        raise RuntimeError("P10 active marker has an unexpected schema")
    if record.get("schema_version") != "1.0.0" or record.get("project_id") != life.PROJECT_ID:
        raise RuntimeError("P10 active marker does not identify this project")
    if record.get("profile_id") != "main":
        raise RuntimeError("P10 active marker is not for the main profile")
    identity = record.get("owner_identity")
    if not isinstance(identity, dict) or set(identity) != fields:
        raise RuntimeError("P10 active marker has an invalid manager identity")
    pid = identity.get("pid")
    if type(pid) is not int or pid <= 1 or identity.get("pgid") != pid:
        raise RuntimeError("P10 active marker manager PID or process group is invalid")
    if (
        type(identity.get("uid")) is not int
        or identity["uid"] != os.getuid()
        or not isinstance(identity.get("start_time"), str)
        or not _PID_TEXT.fullmatch(identity["start_time"])
        or identity.get("cwd") != str(config.repo_root)
        or identity.get("executable") != str(config.python_binary.resolve(strict=True))
    ):
        raise RuntimeError("P10 active marker manager identity differs from the fixed runtime")
    argv = (
        str(config.python_binary),
        "-B",
        "-m",
        "deploy.phase1.manager",
        "__serve",
        "--profile",
        "main",
    )
    expected_hash = _argv_hash(argv)
    if identity.get("command_sha256") != expected_hash:
        raise RuntimeError("P10 active marker is not bound to the fixed main manager command")
    return identity


def _argv_hash(argv: tuple[str, ...]) -> str:
    return hashlib.sha256(b"\0".join(os.fsencode(item) for item in argv) + b"\0").hexdigest()


def _process_identity(
    value: Any,
    *,
    executable: Path,
    cwd: Path,
    argv: tuple[str, ...],
    label: str,
) -> dict[str, Any]:
    expected_fields = set(life.ProcessIdentity.__dataclass_fields__)
    if not isinstance(value, dict) or set(value) != expected_fields:
        raise RuntimeError(f"{label} process identity has an unexpected schema")
    pid = value.get("pid")
    if type(pid) is not int or pid <= 1:
        raise RuntimeError(f"{label} process PID is invalid")
    if (
        type(value.get("uid")) is not int
        or value["uid"] != os.getuid()
        or type(value.get("pgid")) is not int
        or value.get("pgid") != pid
        or type(value.get("session")) is not int
        or value.get("session") != pid
        or not isinstance(value.get("start_time"), str)
        or not _PID_TEXT.fullmatch(value["start_time"])
        or value.get("executable") != str(executable.resolve(strict=True))
        or value.get("cwd") != str(cwd.resolve(strict=True))
        or not isinstance(value.get("command_sha256"), str)
        or not _HEX64.fullmatch(value["command_sha256"])
        or (label != "main static UI" and value.get("command_sha256") != _argv_hash(argv))
        or type(value.get("netns_inode")) is not int
        or value["netns_inode"] <= 0
    ):
        raise RuntimeError(f"{label} process identity differs from the fixed P10 command")
    return value


def _pid_file(record: _Record | None, *, label: str) -> int | None:
    if record is None:
        return None
    if record.raw is None:
        raise RuntimeError(f"{label} PID file is unreadable")
    try:
        text = record.raw.decode("ascii", errors="strict").strip()
    except UnicodeDecodeError as error:
        raise RuntimeError(f"{label} PID file is malformed") from error
    if not _PID_TEXT.fullmatch(text):
        raise RuntimeError(f"{label} PID file is malformed")
    if len(text) > 16:
        raise RuntimeError(f"{label} PID file is malformed")
    try:
        pid = int(text)
    except ValueError as error:
        raise RuntimeError(f"{label} PID file is malformed") from error
    if pid <= 1:
        raise RuntimeError(f"{label} PID is invalid")
    return pid


def _validate_records(records: list[_Record], config: life.InstanceConfig) -> list[_Record]:
    by_name = {record.name: record for record in records}
    marker = by_name.get("manager-marker")
    if marker is None or marker.raw is None:
        raise RuntimeError("P10 main marker disappeared during recovery")
    manager_identity = _manager_identity(_strict_object(marker.raw, label="P10 active marker"), config)
    manager_process_identity = {**manager_identity, "session": manager_identity["pgid"]}
    records[records.index(marker)] = _with_identity(marker, manager_process_identity)

    api = by_name.get("main-api-owner")
    app = by_name.get("main-application-owner")
    if (api is None) != (app is None):
        raise RuntimeError("main API owner and application process records must exist as a pair")
    if api is not None and app is not None:
        if api.raw is None or app.raw is None:
            raise RuntimeError("main API owner pair is unreadable")
        api_record = _strict_object(api.raw, label="main API owner")
        api_identity = _process_identity(
            api_record,
            executable=config.python_binary,
            cwd=config.repo_root,
            argv=(
                str(config.python_binary),
                "-B",
                "-m",
                "granian",
                "--interface",
                "asgi",
                "--host",
                "127.0.0.1",
                "--port",
                str(life.API_PORT),
                "--workers",
                "1",
                "deploy.phase1.entrypoint:app",
            ),
            label="main API",
        )
        app_record = _strict_object(app.raw, label="main application owner")
        if set(app_record) != set(manager.FIELDS) or app_record != {key: api_identity[key] for key in manager.FIELDS}:
            raise RuntimeError("main API and application process identities differ")
        api_index = records.index(api)
        records[api_index] = _with_identity(api, api_identity)
        app_index = records.index(app)
        records[app_index] = _with_identity(app, api_identity)

    worker = by_name.get("main-worker-owner")
    if worker is not None:
        if worker.raw is None:
            raise RuntimeError("main worker owner is unreadable")
        worker_record = _strict_object(worker.raw, label="main worker owner")
        if (
            set(worker_record) != {"schema_version", "owner", "instance_id", "role", "process", "resource_sha256"}
            or worker_record.get("schema_version") != 1
            or worker_record.get("owner") != "p10-lifecycle"
            or worker_record.get("instance_id") != "main"
            or worker_record.get("role") != "serial-worker"
        ):
            raise RuntimeError("main worker owner record is outside its fixed schema")
        worker_identity = _process_identity(
            worker_record.get("process"),
            executable=config.python_binary,
            cwd=config.application_root,
            argv=(str(config.python_binary), "-B", "-m", "deploy.phase1.worker"),
            label="main worker",
        )
        python_hash = hashlib.sha256(config.python_binary.read_bytes()).hexdigest()
        if worker_record.get("resource_sha256") != python_hash:
            raise RuntimeError("main worker executable resource hash changed")
        records[records.index(worker)] = _with_identity(worker, worker_identity)

    ui = by_name.get("main-static-ui-owner")
    ui_pid_file = by_name.get("main-static-ui-pid")
    if (ui is None) != (ui_pid_file is None):
        raise RuntimeError("main static-UI owner and nginx.pid must exist as a pair")
    if ui is not None and ui_pid_file is not None:
        if ui.raw is None:
            raise RuntimeError("main static-UI owner is unreadable")
        ui_record = _strict_object(ui.raw, label="main static-UI owner")
        if (
            set(ui_record) != {"schema_version", "owner", "instance_id", "role", "process", "resource_sha256"}
            or ui_record.get("schema_version") != 1
            or ui_record.get("owner") != "p10-lifecycle"
            or ui_record.get("instance_id") != "main"
            or ui_record.get("role") != "static-ui"
        ):
            raise RuntimeError("main static-UI owner record is outside its fixed schema")
        ui_identity = _process_identity(
            ui_record.get("process"),
            executable=config.nginx_binary,
            cwd=config.repo_root,
            argv=(
                str(config.nginx_binary),
                "-p",
                str(config.nginx_root) + "/",
                "-c",
                str(config.nginx_conf),
            ),
            label="main static UI",
        )
        if _pid_file(ui_pid_file, label="main static UI") != ui_identity["pid"]:
            raise RuntimeError("main static-UI nginx.pid differs from its owner identity")
        config_hash = hashlib.sha256(life._private_file(config.nginx_conf)).hexdigest()
        if ui_record.get("resource_sha256") != config_hash:
            raise RuntimeError("main static-UI resource hash changed")
        records[records.index(ui)] = _with_identity(ui, ui_identity)
        records[records.index(ui_pid_file)] = _with_identity(ui_pid_file, ui_identity)

    tls = by_name.get("p05-tls-owner")
    tls_pid_file = by_name.get("p05-tls-pid")
    if (tls is None) != (tls_pid_file is None):
        raise RuntimeError("P05 TLS process.json and nginx.pid must exist as a pair")
    if tls is not None and tls_pid_file is not None:
        if tls.raw is None:
            raise RuntimeError("P05 TLS owner is unreadable")
        tls_record = _strict_object(tls.raw, label="P05 TLS owner")
        if set(tls_record) != {"pid", "starttime", "pgid", "session", "exe", "command"}:
            raise RuntimeError("P05 TLS owner record has an unexpected schema")
        pid = tls_record.get("pid")
        binary = str(config.nginx_binary.resolve(strict=True))
        expected_command = f"{binary} -p {gateway.RUNTIME}/ -c {gateway.RUNTIME / 'nginx.conf'}"
        if (
            type(pid) is not int
            or pid <= 1
            or tls_record.get("pgid") != pid
            or tls_record.get("session") != pid
            or not isinstance(tls_record.get("starttime"), str)
            or not _PID_TEXT.fullmatch(tls_record["starttime"])
            or tls_record.get("exe") != binary
            or not isinstance(tls_record.get("command"), str)
            or expected_command not in tls_record["command"]
        ):
            raise RuntimeError("P05 TLS owner does not match the frozen private Nginx command")
        if _pid_file(tls_pid_file, label="P05 TLS") != pid:
            raise RuntimeError("P05 TLS nginx.pid differs from its owner identity")
        tls_identity = {"pid": pid, "pgid": pid, "session": pid, "start_time": tls_record["starttime"]}
        records[records.index(tls)] = _with_identity(tls, tls_identity)
        records[records.index(tls_pid_file)] = _with_identity(tls_pid_file, tls_identity)

    pids_by_owner: dict[int, str] = {}
    p10_netns_inodes: set[int] = set()
    for record in records:
        if record.identity is not None:
            if record.name in {"main-api-owner", "main-application-owner", "main-worker-owner", "main-static-ui-owner"}:
                p10_netns_inodes.add(record.identity["netns_inode"])
            owner_name = {
                "manager-marker": "manager",
                "main-api-owner": "api",
                "main-application-owner": "api",
                "main-worker-owner": "worker",
                "main-static-ui-owner": "static-ui",
                "main-static-ui-pid": "static-ui",
                "p05-tls-owner": "p05-tls",
                "p05-tls-pid": "p05-tls",
            }.get(record.name)
            if owner_name is not None:
                pid = record.identity["pid"]
                previous = pids_by_owner.setdefault(pid, owner_name)
                if previous != owner_name:
                    raise RuntimeError("two P10/P05 services unexpectedly refer to the same PID")
    if len(p10_netns_inodes) > 1:
        raise RuntimeError("main P10 sidecars record different network namespaces")
    for record in records:
        if record.name in {"manager-marker", "manager-socket"}:
            continue
        if record.identity is None:
            raise RuntimeError(f"{record.name} has no validated process identity")
    return records


def _snapshot(config: life.InstanceConfig) -> list[_Record]:
    records: list[_Record] = []
    for name, path, kind in _record_paths(config):
        record = _capture(name, path, kind)
        if record is not None:
            records.append(record)
    return records


def _snapshot_key(record: _Record) -> tuple[Any, ...]:
    return (
        record.name,
        record.relative,
        record.kind,
        record.device,
        record.inode,
        record.size,
        record.mode,
        record.uid,
        record.nlink,
        record.mtime_ns,
        record.sha256,
    )


def _verify_record(record: _Record, location: Path) -> None:
    _private_parent(location)
    info = location.lstat()
    expected = (
        record.device,
        record.inode,
        record.size,
        record.mode,
        record.uid,
        record.nlink,
        record.mtime_ns,
    )
    if _stat_tuple(info) != expected:
        raise RuntimeError(f"{record.name} inode or metadata changed during recovery")
    if record.kind == "socket":
        if not stat.S_ISSOCK(info.st_mode):
            raise RuntimeError("P10 control socket changed file type")
        return
    raw = life._private_file(location, maximum=65536)
    if record.sha256 is None or hashlib.sha256(raw).hexdigest() != record.sha256:
        raise RuntimeError(f"{record.name} content hash changed during recovery")


def _verify_inventory(records: list[_Record], archive: Path | None, moved: set[str]) -> None:
    for record in records:
        location = archive / record.relative if archive is not None and record.relative in moved else record.source
        _verify_record(record, location)


def _manager_is_absent(identity: dict[str, Any], config: life.InstanceConfig) -> bool:
    proc = Path("/proc") / str(identity["pid"])
    if not os.path.lexists(proc):
        return True
    try:
        actual = life._identity(identity["pid"])
        command = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    except (FileNotFoundError, ProcessLookupError):
        return True
    except (PermissionError, OSError) as error:
        raise RuntimeError("P10 manager PID exists but its identity cannot be read") from error
    actual_fields = {key: getattr(actual, key) for key in manager.FIELDS}
    expected = (
        os.fsencode(config.python_binary),
        b"-B",
        b"-m",
        b"deploy.phase1.manager",
        b"__serve",
        b"--profile",
        b"main",
    )
    if actual_fields == identity and command == list(expected):
        return False
    raise RuntimeError("P10 manager PID is live or has been reused; preserving every record")


def _pid_is_absent(pid: int) -> bool:
    if os.path.lexists(Path("/proc") / str(pid)):
        raise RuntimeError(f"recorded PID {pid} is live, reused, or still a zombie")
    return True


def _assert_no_live_groups(records: list[_Record]) -> None:
    pids: set[int] = set()
    groups: set[int] = set()
    sessions: set[int] = set()
    for record in records:
        identity = record.identity
        if identity is None:
            continue
        pids.add(identity["pid"])
        if "pgid" in identity:
            groups.add(identity["pgid"])
        if "session" in identity:
            sessions.add(identity["session"])
    for pid in pids:
        _pid_is_absent(pid)

    try:
        proc_entries = list(Path("/proc").iterdir())
    except OSError as error:
        raise RuntimeError("the process table cannot be inspected") from error
    for entry in proc_entries:
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        proc_pid = int(entry.name)
        try:
            stat_text = (entry / "stat").read_text(encoding="ascii")
            fields = stat_text[stat_text.rfind(")") + 2 :].split()
            if len(fields) < 20:
                raise RuntimeError(f"process {proc_pid} has malformed /proc identity metadata")
            state = fields[0]
            pgid = int(fields[2])
            session = int(fields[3])
            if state not in {"Z", "X", "x"} and (pgid in groups or session in sessions):
                raise RuntimeError(f"live process {proc_pid} remains in a recorded process group or session")
            command = (entry / "cmdline").read_bytes()
            if any(tag in command for tag in _PROJECT_COMMAND_TAGS) or (b"nginx" in command and os.fsencode(gateway.RUNTIME) in command):
                raise RuntimeError(f"project P10/P05 process {proc_pid} is still running")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as error:
            raise RuntimeError(f"process {proc_pid} metadata is inaccessible") from error


def _assert_no_recovery_markers() -> None:
    for profile in _PROFILE_IDS:
        active = gateway.RUNTIME / f"runs-p10-{profile}" / "active-worker.json"
        _validate_existing_parent_chain(active)
        if _present(active):
            raise RuntimeError(f"protected active Run recovery marker exists: {active.relative_to(gateway.RUNTIME).as_posix()}")
    namespace = manager.CONTROL / "namespace-demo.active.json"
    _validate_existing_parent_chain(namespace)
    if _present(namespace):
        raise RuntimeError("P10 namespace recovery marker exists; preserving all owner records")


def _assert_socket_endpoint_absent() -> None:
    try:
        rows = Path("/proc/net/unix").read_text(encoding="ascii").splitlines()[1:]
    except OSError as error:
        raise RuntimeError("the kernel Unix-socket table cannot be inspected") from error
    for line in rows:
        fields = line.split()
        if len(fields) >= 8 and (fields[-1] == str(manager.SOCKET) or fields[-1].startswith("/proc/self/fd/") and fields[-1].endswith("/" + manager.SOCKET.name)):
            raise RuntimeError("P10 control socket still has a kernel endpoint")


def _assert_ports_free() -> None:
    listeners: set[int] = set()
    for table_name in ("tcp", "tcp6"):
        try:
            rows = (Path("/proc/net") / table_name).read_text(encoding="ascii").splitlines()[1:]
        except OSError as error:
            raise RuntimeError(f"the kernel {table_name} listener table cannot be inspected") from error
        for row in rows:
            fields = row.split()
            if len(fields) < 4:
                raise RuntimeError(f"the kernel {table_name} listener table is malformed")
            try:
                port = int(fields[1].rsplit(":", 1)[1], 16)
            except (IndexError, ValueError) as error:
                raise RuntimeError(f"the kernel {table_name} listener table is malformed") from error
            if fields[3] == "0A" and port in _PORTS:
                listeners.add(port)
    if listeners:
        raise RuntimeError("P10 release port still has a TCP listener: " + ", ".join(map(str, sorted(listeners))))
    for port in _PORTS:
        try:
            life._assert_port_free(port)
        except OSError as error:
            raise RuntimeError(f"P10 release port {port} is not free") from error
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe6:
                probe6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                probe6.bind(("::1", port))
        except OSError as error:
            if error.errno not in {errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL}:
                raise RuntimeError(f"P10 release port {port} is not free on IPv6") from error


def _lock_paths() -> tuple[tuple[Path, bool], ...]:
    paths: list[tuple[Path, bool]] = [(manager.CONTROL / "deployment.lock", True)]
    for profile in _PROFILE_IDS:
        services = gateway.RUNTIME / f"p10-{profile}" / "services"
        runs = gateway.RUNTIME / f"runs-p10-{profile}"
        paths.extend((
            (services / "serial-worker.lifecycle.lock", False),
            (services / "static-ui.lifecycle.lock", False),
            (runs / "worker.lock", False),
        ))
    return tuple(paths)


def _open_lock(path: Path) -> _HeldLock:
    _private_parent(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or stat.S_IMODE(before.st_mode) != 0o600 or before.st_nlink != 1:
        raise RuntimeError(f"lifecycle lock has unexpected type or permissions: {path.relative_to(gateway.RUNTIME).as_posix()}")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(descriptor)
        if _stat_tuple(opened) != _stat_tuple(before):
            raise RuntimeError("lifecycle lock changed while it was opened")
        raw = os.read(descriptor, min(opened.st_size + 1, 65537))
        if len(raw) != opened.st_size:
            raise RuntimeError("lifecycle lock changed while it was read")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"lifecycle lock is active: {path.relative_to(gateway.RUNTIME).as_posix()}") from error
        return _HeldLock(
            path=path,
            descriptor=descriptor,
            device=opened.st_dev,
            inode=opened.st_ino,
            size=opened.st_size,
            mode=stat.S_IMODE(opened.st_mode),
            uid=opened.st_uid,
            nlink=opened.st_nlink,
            mtime_ns=opened.st_mtime_ns,
            sha256=hashlib.sha256(raw).hexdigest(),
        )
    except BaseException:
        os.close(descriptor)
        raise


def _hold_existing_locks() -> list[_HeldLock]:
    held: list[_HeldLock] = []
    try:
        for path, required in _lock_paths():
            if not _present(path):
                if required:
                    raise RuntimeError("P10 deployment lock is missing")
                continue
            held.append(_open_lock(path))
        return held
    except BaseException:
        _close_locks(held)
        raise


def _close_locks(held: list[_HeldLock]) -> None:
    for item in reversed(held):
        try:
            fcntl.flock(item.descriptor, fcntl.LOCK_UN)
        finally:
            os.close(item.descriptor)
    held.clear()


def _verify_locks(held: list[_HeldLock]) -> None:
    for item in held:
        info = item.path.lstat()
        if (
            info.st_dev,
            info.st_ino,
            info.st_size,
            stat.S_IMODE(info.st_mode),
            info.st_uid,
            info.st_nlink,
            info.st_mtime_ns,
        ) != (
            item.device,
            item.inode,
            item.size,
            item.mode,
            item.uid,
            item.nlink,
            item.mtime_ns,
        ):
            raise RuntimeError("a lifecycle lock changed identity during recovery")
        raw = os.pread(item.descriptor, item.size + 1, 0)
        if len(raw) != item.size or hashlib.sha256(raw).hexdigest() != item.sha256:
            raise RuntimeError("a lifecycle lock changed content during recovery")


def _verify_dead_state(records: list[_Record], config: life.InstanceConfig, held: list[_HeldLock]) -> None:
    _assert_no_recovery_markers()
    _assert_no_live_groups(records)
    _assert_socket_endpoint_absent()
    _assert_ports_free()
    _verify_locks(held)


def _record_journal(record: _Record) -> dict[str, Any]:
    item: dict[str, Any] = {
        "path": record.relative,
        "kind": record.kind,
        "device": record.device,
        "inode": record.inode,
        "size": record.size,
        "mode": record.mode,
        "uid": record.uid,
        "sha256": record.sha256,
    }
    if record.identity is not None:
        item["pid"] = record.identity["pid"]
    return item


def _write_journal(path: Path, value: dict[str, Any]) -> None:
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    temporary = path.with_name(f".journal-{uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if _present(path):
            gateway._private_file(path, 0o600, boundary=path.parent)
            os.replace(temporary, path)
        else:
            from deploy.phase1 import assets

            assets._rename_noreplace(temporary, path)
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    except BaseException:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise


def _create_archive_root() -> Path:
    root = gateway.RUNTIME / "p10-recovery-private"
    if _present(root):
        gateway._private_dir(root, boundary=gateway.RUNTIME)
    else:
        root.mkdir(mode=0o700)
        gateway._private_dir(root, boundary=gateway.RUNTIME)
        parent_fd = os.open(gateway.RUNTIME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    archive = root / uuid4().hex
    archive.mkdir(mode=0o700)
    gateway._private_dir(archive, boundary=root)
    return archive


def _move_records(records: list[_Record], config: life.InstanceConfig, held: list[_HeldLock]) -> dict[str, Any]:
    archive = _create_archive_root()
    journal_path = archive / "journal.json"
    moved: set[str] = set()
    value: dict[str, Any] = {
        "schema": "P10_STALE_MAIN_RECOVERY_1",
        "status": "IN_PROGRESS",
        "project_id": life.PROJECT_ID,
        "profile_id": "main",
        "archive_relative_to_runtime": archive.relative_to(gateway.RUNTIME).as_posix(),
        "records": [_record_journal(record) for record in records],
        "retained": [],
        "processes_signalled": False,
        "business_data_keys_or_results_modified": False,
    }
    _write_journal(journal_path, value)
    from deploy.phase1 import assets

    try:
        for record in records:
            _verify_inventory(records, archive, moved)
            _verify_dead_state(records, config, held)
            source = record.source
            target = archive / record.relative
            life._private_tree(target.parent, boundary=archive)
            if _present(target):
                raise RuntimeError(f"recovery target already exists for {record.relative}")
            _verify_record(record, source)
            assets._rename_noreplace(source, target)
            _verify_record(record, target)
            moved.add(record.relative)
            value["retained"].append(record.relative)
            _write_journal(journal_path, value)

        _verify_inventory(records, archive, moved)
        _verify_dead_state(records, config, held)
        for record in records:
            if _present(record.source):
                raise RuntimeError(f"a new owner record appeared during recovery: {record.relative}")
        value["status"] = "EXACT_DEAD_OWNER_RECORDS_RETAINED"
        _write_journal(journal_path, value)
    except (OSError, RuntimeError) as error:
        raise RuntimeError(f"recovery archive {archive.relative_to(gateway.RUNTIME).as_posix()} is retained for inspection: {error}") from error
    return {
        "status": value["status"],
        "count": len(records),
        "archive_relative_to_runtime": archive.relative_to(gateway.RUNTIME).as_posix(),
        "processes_signalled": False,
        "business_data_keys_or_results_modified": False,
    }


def recover_stale_main() -> dict[str, Any]:
    """Privately archive fixed main-profile owner records only after dead-state proof.

    The caller serializes start/restart/stop/status through its operator lock.
    This function takes and keeps the existing deployment, role, and Run locks
    while it rechecks and renames records. It never signals a process or opens
    application databases, credentials, keys, or Run result files.
    """
    held: list[_HeldLock] = []
    try:
        config = _fixed_config()
        _private_parent(manager.MARKER)
        if not _present(manager.MARKER):
            active = gateway.RUNTIME / "runs-p10-main" / "active-worker.json"
            clean_active = gateway.RUNTIME / "runs-p10-clean" / "active-worker.json"
            namespace = manager.CONTROL / "namespace-demo.active.json"
            all_paths = (*_sidecar_paths(config), active, clean_active, namespace)
            for path in all_paths:
                _validate_existing_parent_chain(path)
            p10_paths = tuple(
                path
                for path in _sidecar_paths(config)
                if path
                not in {
                    gateway.RUNTIME / "process.json",
                    gateway.RUNTIME / "nginx.pid",
                }
            )
            blockers = [path.relative_to(gateway.RUNTIME).as_posix() for path in (*p10_paths, active, clean_active, namespace) if _present(path)]
            if blockers:
                raise RuntimeError("P10 marker is absent while owner/recovery records remain: " + ", ".join(blockers))
            if _present(gateway.RUNTIME / "process.json") or _present(gateway.RUNTIME / "nginx.pid"):
                return {"status": "unchanged", "reason": "shared P05 TLS ownership remains for the manager/Gateway to validate"}
            return {"status": "unchanged", "reason": "no main marker or P10 owner records"}

        initial_records = _snapshot(config)
        by_name = {record.name: record for record in initial_records}
        marker = by_name.get("manager-marker")
        if marker is None or marker.raw is None:
            raise RuntimeError("P10 main marker could not be read")
        marker_value = _strict_object(marker.raw, label="P10 active marker")
        manager_identity = _manager_identity(marker_value, config)
        if not _manager_is_absent(manager_identity, config):
            return {"status": "unchanged", "profile_id": "main", "reason": "the fixed main manager is still live"}

        initial_records = _validate_records(initial_records, config)
        _assert_no_recovery_markers()
        held = _hold_existing_locks()

        current_records = _snapshot(config)
        if [_snapshot_key(item) for item in current_records] != [_snapshot_key(item) for item in initial_records]:
            raise RuntimeError("P10 owner records changed while recovery locks were acquired")
        current_records = _validate_records(current_records, config)
        current_marker = next(item for item in current_records if item.name == "manager-marker")
        current_manager_identity = _manager_identity(_strict_object(current_marker.raw or b"", label="P10 active marker"), config)
        if current_manager_identity != manager_identity:
            raise RuntimeError("P10 manager identity changed while recovery locks were acquired")
        if not _manager_is_absent(current_manager_identity, config):
            raise RuntimeError("P10 manager became live while recovery locks were acquired")
        _verify_dead_state(current_records, config, held)
        return _move_records(current_records, config, held)
    except RuntimeError as error:
        return {"status": "BLOCKED", "reason": str(error)}
    except OSError as error:
        return {"status": "BLOCKED", "reason": f"recovery could not establish a safe filesystem/process snapshot: {error.strerror or type(error).__name__}"}
    except (ValueError, KeyError, TypeError) as error:
        return {"status": "BLOCKED", "reason": f"recovery validation failed: {type(error).__name__}"}
    finally:
        _close_locks(held)
