"""P10 static-UI/worker ownership draft; integration-only, not a runnable entrypoint.

The release wrapper supplies a closed InstanceConfig and fixed P07/P05 adapters.
No caller-selected command, URL, binary, port, cwd, or environment is accepted.
This module does not create or daemonize the long-lived control manager. Its
start/stop functions must be called by the live deployment-lock owner process
or one of that process's descendants; a one-shot CLI cannot own the profile.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, Mapping, Protocol, cast
from uuid import uuid4

UI_PORT = 19528
API_PORT = 20999
TLS_PORTS = (20443, 21443)
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
_ROLES = frozenset({"static-ui", "serial-worker"})
_WAIT_SECONDS = 10.0
_PROCESSES: dict[tuple[str, str], subprocess.Popen] = {}


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    start_time: str
    uid: int
    pgid: int
    session: int
    executable: str
    cwd: str
    command_sha256: str
    netns_inode: int


@dataclass(frozen=True)
class InstanceConfig:
    """Paths are constructed from the frozen binding by the P10 root wrapper."""

    repo_root: Path
    data_root: Path
    runtime_root: Path
    profile: Literal["main", "clean"]
    instance_root: Path
    dist_sha256: str
    iconify_collections: tuple[str, ...]
    nginx_binary: Path
    nginx_sha256: str
    python_binary: Path

    @property
    def service_root(self) -> Path:
        return self.instance_root / "services"

    @property
    def application_root(self) -> Path:
        return self.runtime_root / f"application-p10-{self.profile}"

    @property
    def runs_root(self) -> Path:
        return self.runtime_root / f"runs-p10-{self.profile}"

    @property
    def instance_id(self) -> str:
        return self.profile

    @property
    def active_profile_marker(self) -> Path:
        return self.runtime_root / "p10-active-profile.json"

    @property
    def dist_root(self) -> Path:
        return self.runtime_root / "p10-assets" / "dist"

    @property
    def nginx_root(self) -> Path:
        return self.service_root / "static-ui"

    @property
    def iconify_root(self) -> Path:
        return self.instance_root / "iconify"

    @property
    def nginx_conf(self) -> Path:
        return self.nginx_root / "nginx.conf"

    @property
    def worker_log(self) -> Path:
        return self.service_root / "serial-worker.log"


class P07ApiAdapter(Protocol):
    """Fixed demo-profile adapter for deploy.phase1.entrypoint:app."""

    def status(self, config: InstanceConfig) -> Mapping[str, object]: ...

    def start(self, config: InstanceConfig) -> Mapping[str, object]: ...

    def stop(self, config: InstanceConfig) -> Mapping[str, object]: ...

    def prepare_stop(self, config: InstanceConfig) -> Mapping[str, object]: ...


class P05GatewayAdapter(Protocol):
    """Adapter reuses this project's P05 config, binary, profile, and TLS materials."""

    def status(self, config: InstanceConfig) -> Mapping[str, object]: ...

    def start(self, config: InstanceConfig) -> Mapping[str, object]: ...

    def stop(self, config: InstanceConfig) -> Mapping[str, object]: ...


def _read_small_json(path: Path, maximum: int = 1024 * 1024) -> dict:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
        raise RuntimeError("P10 binding/lock input is not a bounded regular file")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise RuntimeError("P10 binding/lock input must be an object")
    return value


def validate_config(config: InstanceConfig) -> None:
    """Bind to the one frozen WSL project/data root and exact service assets."""
    repo = config.repo_root.resolve(strict=True)
    if config.repo_root != repo:
        raise RuntimeError("P10 repo root must already be the bound absolute WSL path")
    lock = _read_small_json(repo / ".plan/environment.lock.json")
    binding = _read_small_json(repo / ".plan/repo_binding.local.json")
    if (
        lock.get("runtime_kind") != "wsl"
        or lock.get("wsl_distro") != "Ubuntu-24.04"
        or binding.get("runtime_kind") != "wsl"
        or binding.get("wsl_distro") != "Ubuntu-24.04"
        or lock.get("runtime_repo_root") != str(repo)
        or binding.get("runtime_repo_root") != str(repo)
        or lock.get("runtime_data_root") != binding.get("runtime_data_root")
        or config.data_root != Path(lock["runtime_data_root"])
        or str(config.data_root).startswith("/mnt/")
    ):
        raise RuntimeError("P10 runtime does not match the frozen WSL binding")
    if config.data_root.parents[3] != Path.home():
        raise RuntimeError("P10 process user differs from the frozen private-root owner")
    _private_directory(config.data_root, create=False)

    if config.profile not in {"main", "clean"}:
        raise RuntimeError("P10 profile must be one of the fixed main/clean values")
    expected_runtime = config.data_root / "tls-payments"
    expected_instance = expected_runtime / f"p10-{config.profile}"
    if config.runtime_root != expected_runtime or config.instance_root != expected_instance:
        raise RuntimeError("P10 profile roots must remain under the existing TLS runtime")
    _private_directory(config.runtime_root, create=False)
    _require_active_profile(config)

    expected_nginx = repo / ".runtime/crypto/install/nginx/sbin/nginx"
    nginx_lock = lock.get("native_build", {}).get("nginx", {})
    expected_sha = lock.get("native_artifact_sha256", {}).get(str(expected_nginx))
    if (
        config.nginx_binary != expected_nginx
        or nginx_lock.get("path") != str(expected_nginx)
        or config.nginx_sha256 != expected_sha
        or not expected_nginx.is_file()
        or expected_nginx.is_symlink()
        or hashlib.sha256(expected_nginx.read_bytes()).hexdigest() != expected_sha
    ):
        raise RuntimeError("P10 static host is not the locked project-local Nginx binary")

    expected_python = config.data_root / "framework/venv/bin/python"
    if config.python_binary != expected_python or not expected_python.is_file() or not os.access(expected_python, os.X_OK):
        raise RuntimeError("P10 worker must use the frozen P07 Python environment")

    _private_tree(config.instance_root, boundary=config.data_root)
    _private_tree(config.service_root, boundary=config.instance_root)
    _private_tree(config.nginx_root, boundary=config.instance_root)
    _private_tree(config.application_root, boundary=config.runtime_root)
    _private_tree(config.runs_root, boundary=config.runtime_root)

    # P08 builds in its private stage; P10 serves only the copied release asset tree.
    asset_root = config.runtime_root / "p10-assets"
    if not (config.dist_root / "index.html").is_file():
        raise RuntimeError("P10 static root must be the fixed private release asset dist")
    _private_directory(asset_root, create=False)
    _private_directory(config.dist_root, create=False)
    if config.dist_root.is_symlink() or (config.dist_root / "index.html").is_symlink():
        raise RuntimeError("P10 static root must not contain a symlinked root/index")
    tree_hash = hashlib.sha256()
    for directory, subdirectories, files in os.walk(config.dist_root, followlinks=False):
        subdirectories.sort()
        current = Path(directory)
        if current.is_symlink() or any((current / name).is_symlink() for name in subdirectories):
            raise RuntimeError("P10 production dist must not contain symlinked directories")
        for name in sorted(files):
            item = current / name
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise RuntimeError("P10 production dist may contain regular files only")
            relative = item.relative_to(config.dist_root).as_posix().encode("utf-8")
            content_hash = hashlib.sha256(item.read_bytes()).digest()
            tree_hash.update(relative + b"\0" + content_hash + b"\n")
    if tree_hash.hexdigest() != config.dist_sha256:
        raise RuntimeError("P10 UI dist differs from the frozen private release build digest")

    if len(config.iconify_collections) != 9 or len(set(config.iconify_collections)) != 9:
        raise RuntimeError("P10 Iconify route requires exactly nine distinct frozen collections")
    if any(not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", collection) for collection in config.iconify_collections):
        raise RuntimeError("P10 Iconify collection names must be fixed ASCII prefixes")
    _private_tree(config.iconify_root, boundary=config.instance_root)
    expected_icon_files = {f"{collection}.json" for collection in config.iconify_collections}
    actual_icon_files = {item.name for item in config.iconify_root.iterdir()}
    if actual_icon_files != expected_icon_files:
        raise RuntimeError("P10 Iconify root must contain exactly the nine allowlisted collection JSON files")
    for item in config.iconify_root.iterdir():
        info = item.lstat()
        if item.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("P10 Iconify collection must be a private regular file")
    _require_active_profile(config)


def _private_directory(path: Path, *, create: bool) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise RuntimeError("P10 private directory is symlinked")
    if create and not path.exists():
        path.mkdir(mode=0o700)
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("P10 private directory must be owned mode 0700")


def _private_tree(path: Path, *, boundary: Path) -> None:
    try:
        relative = path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("P10 private path escaped its registered instance") from exc
    current = boundary
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise RuntimeError("P10 private path contains a symlink")
        if not current.exists():
            current.mkdir(mode=0o700)
        _private_directory(current, create=False)


def _identity(pid: int) -> ProcessIdentity:
    proc = Path("/proc") / str(pid)
    stat_text = (proc / "stat").read_text(encoding="ascii")
    fields = stat_text[stat_text.rfind(")") + 2 :].split()
    status = (proc / "status").read_text(encoding="ascii")
    uid_line = next(line for line in status.splitlines() if line.startswith("Uid:"))
    real_uid = int(uid_line.split()[1])
    argv = (proc / "cmdline").read_bytes()
    return ProcessIdentity(
        pid=pid,
        start_time=fields[19],
        uid=real_uid,
        pgid=int(fields[2]),
        session=int(fields[3]),
        executable=str((proc / "exe").resolve()),
        cwd=str((proc / "cwd").resolve()),
        command_sha256=hashlib.sha256(argv).hexdigest(),
        netns_inode=(proc / "ns/net").stat().st_ino,
    )


def _uses_profile(pid: int, profile: str) -> bool:
    raw = (Path("/proc") / str(pid) / "environ").read_bytes()
    return os.fsencode(f"PQFIN_DEMO_PROFILE={profile}\0") in raw


def _private_file(path: Path, *, maximum: int = 65536) -> bytes:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
        raise RuntimeError("P10 owner record/log does not match the private-file policy")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise RuntimeError("P10 private file changed while opening")
        return stream.read(maximum + 1)


def _is_descendant_of(pid: int, ancestor_pid: int) -> bool:
    current = pid
    for _ in range(256):
        if current == ancestor_pid:
            return True
        try:
            stat_text = (Path("/proc") / str(current) / "stat").read_text(encoding="ascii")
        except (FileNotFoundError, ProcessLookupError):
            return False
        fields = stat_text[stat_text.rfind(")") + 2 :].split()
        parent = int(fields[1])
        if parent <= 1 or parent == current:
            return False
        current = parent
    return False


def _require_active_profile(config: InstanceConfig) -> None:
    marker_path = config.active_profile_marker
    if marker_path.parent != config.runtime_root or marker_path.name != "p10-active-profile.json":
        raise RuntimeError("P10 profile marker must be the fixed direct child of gateway.RUNTIME")
    marker = json.loads(_private_file(marker_path, maximum=65536))
    if set(marker) != {"schema_version", "project_id", "profile_id", "owner_identity"}:
        raise RuntimeError("P10 active-profile marker schema changed; fail closed")
    if marker.get("schema_version") != "1.0.0" or marker.get("project_id") != PROJECT_ID or marker.get("profile_id") != config.profile:
        raise RuntimeError("P10 active-profile marker belongs to another project/profile")

    owner = marker.get("owner_identity")
    expected_fields = {"pid", "start_time", "pgid", "command_sha256", "executable", "cwd", "uid"}
    if not isinstance(owner, dict) or set(owner) != expected_fields:
        raise RuntimeError("P10 active-profile owner identity schema changed; fail closed")
    if (
        type(owner.get("pid")) is not int
        or type(owner.get("pgid")) is not int
        or type(owner.get("uid")) is not int
        or not isinstance(owner.get("start_time"), str)
        or not re.fullmatch(r"[0-9]+", owner["start_time"])
        or not isinstance(owner.get("command_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", owner["command_sha256"])
        or not isinstance(owner.get("executable"), str)
        or not Path(owner["executable"]).is_absolute()
        or owner.get("cwd") != str(config.repo_root)
        or owner.get("uid") != os.getuid()
    ):
        raise RuntimeError("P10 active-profile owner identity is malformed or outside this binding")

    try:
        process = _identity(owner["pid"])
    except (FileNotFoundError, ProcessLookupError) as exc:
        raise RuntimeError("P10 profile-lock owner is no longer live") from exc
    actual_owner = {
        "pid": process.pid,
        "start_time": process.start_time,
        "pgid": process.pgid,
        "command_sha256": process.command_sha256,
        "executable": process.executable,
        "cwd": process.cwd,
        "uid": process.uid,
    }
    if owner != actual_owner or process.uid != os.getuid() or process.cwd != str(config.repo_root):
        raise RuntimeError("P10 profile-lock owner process identity changed")
    if process.netns_inode != os.stat("/proc/self/ns/net").st_ino:
        raise RuntimeError("P10 profile-lock owner is outside the current network namespace")
    if not _is_descendant_of(os.getpid(), process.pid):
        raise RuntimeError("P10 configure/lifecycle process is not descended from the locked controller")
    try:
        still_live = _identity(process.pid)
    except (FileNotFoundError, ProcessLookupError) as exc:
        raise RuntimeError("P10 profile-lock owner exited during profile validation") from exc
    if still_live != process:
        raise RuntimeError("P10 profile-lock owner identity changed during profile validation")


def _write_new_private(path: Path, value: Mapping[str, object]) -> None:
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _append_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "ab") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("P10 service log changed its private-file identity")
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _owner_path(config: InstanceConfig, role: str) -> Path:
    if role not in _ROLES:
        raise RuntimeError("P10 process role is outside the closed service list")
    return config.service_root / f"{role}.owner.json"


def _role_lock(config: InstanceConfig, role: str):
    if role not in _ROLES:
        raise RuntimeError("P10 process role is outside the closed service list")
    path = config.service_root / f"{role}.lifecycle.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        os.close(fd)
        raise RuntimeError("P10 lifecycle lock does not match the private-file policy")
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _role_unlock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _verify_owned(config: InstanceConfig, role: str) -> tuple[dict, ProcessIdentity]:
    record = json.loads(_private_file(_owner_path(config, role)))
    if set(record) != {"schema_version", "owner", "instance_id", "role", "process", "resource_sha256"} or (
        record.get("schema_version") != 1 or record.get("role") != role or record.get("instance_id") != config.instance_id or record.get("owner") != "p10-lifecycle"
    ):
        raise RuntimeError("P10 owner record belongs to a different instance/service")
    process_record = record.get("process")
    if not isinstance(process_record, dict) or set(process_record) != set(ProcessIdentity.__dataclass_fields__):
        raise RuntimeError("P10 recorded process identity schema changed; refusing to signal")
    current = _identity(int(process_record["pid"]))
    if asdict(current) != process_record:
        raise RuntimeError("P10 process identity changed; refusing to signal it")
    if current.uid != os.getuid() or current.pgid != current.pid or current.session != current.pid:
        raise RuntimeError("P10 process is not this owner's isolated session leader")
    if current.netns_inode != os.stat("/proc/self/ns/net").st_ino:
        raise RuntimeError("P10 service belongs to a different network namespace")
    if role == "static-ui":
        expected_exe = str(config.nginx_binary.resolve())
        argv = (Path("/proc") / str(current.pid) / "cmdline").read_bytes()
        expected_config = os.fsencode(config.nginx_conf)
        if current.executable != expected_exe or expected_config not in argv:
            raise RuntimeError("P10 Nginx PID does not identify the fixed UI config")
        resource_hash = hashlib.sha256(_private_file(config.nginx_conf)).hexdigest()
    elif role == "serial-worker":
        expected_exe = str(config.python_binary.resolve())
        argv = (Path("/proc") / str(current.pid) / "cmdline").read_bytes()
        if current.executable != expected_exe or current.cwd != str(config.application_root.resolve()) or b"deploy.phase1.worker" not in argv or not _uses_profile(current.pid, config.profile):
            raise RuntimeError("P10 worker PID does not identify the fixed selected-profile wrapper")
        resource_hash = hashlib.sha256(config.python_binary.read_bytes()).hexdigest()
    else:
        raise RuntimeError("P10 role is outside the fixed owner set")
    if record.get("resource_sha256") != resource_hash:
        raise RuntimeError("P10 service resource changed after its process was registered")
    return record, current


def _assert_port_free(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))


def _worker_environment(config: InstanceConfig) -> dict[str, str]:
    # Mirrors worker/pqc/run.sh's offline boundary without invoking a shell or uv.
    # P07/P09 integration must re-check this exact environment and native launcher needs.
    private_framework = config.data_root / "framework"
    return {
        "HOME": str(Path.home()),
        "PATH": f"{config.repo_root}/.runtime/tools:/usr/local/bin:/usr/bin:/bin",
        "PYTHONPATH": str(config.repo_root),
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "UV_PROJECT_ENVIRONMENT": str(private_framework / "venv"),
        "UV_NO_SYNC": "1",
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_PYTHON_INSTALL_DIR": str(private_framework / "python"),
        "UV_MANAGED_PYTHON": "1",
        "UV_PYTHON": str(config.python_binary),
        "PQFIN_DEMO_PROFILE": config.profile,
        "PQC_PAYMENT_ENABLED": os.environ.get("PQC_PAYMENT_ENABLED", "true"),
        "PQC_LEGACY_HISTORY_ENABLED": os.environ.get("PQC_LEGACY_HISTORY_ENABLED", "true"),
        "DEMO_MODE": "true",
    }


def _start_process(
    config: InstanceConfig,
    *,
    role: str,
    argv: tuple[str, ...],
    expected_executable: Path,
    cwd: Path,
    env: Mapping[str, str],
    log_path: Path,
    marker: bytes,
) -> tuple[ProcessIdentity, bool]:
    owner_path = _owner_path(config, role)
    if owner_path.exists() or owner_path.is_symlink():
        return _verify_owned(config, role)[1], False
    if role not in _ROLES or cwd != config.repo_root:
        raise RuntimeError("P10 services must launch from the frozen repo root")
    stable_cwd = config.repo_root if role == "static-ui" else config.application_root

    _private_tree(log_path.parent, boundary=config.instance_root)
    if log_path.exists() or log_path.is_symlink():
        _private_file(log_path, maximum=16 * 1024 * 1024)
    else:
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    _private_file(log_path, maximum=16 * 1024 * 1024)
    fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    try:
        log_info = os.fstat(fd)
        if not stat.S_ISREG(log_info.st_mode) or log_info.st_uid != os.getuid() or log_info.st_nlink != 1 or stat.S_IMODE(log_info.st_mode) != 0o600:
            raise RuntimeError("P10 service log changed while opening")
        with os.fdopen(fd, "ab") as output:
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
    except BaseException:
        raise

    key = (config.profile, role)
    _PROCESSES[key] = process
    deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + 30.0
    identity = None
    previous = None
    while time.clock_gettime(time.CLOCK_MONOTONIC_RAW) < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"P10 {role} exited during startup; inspect its private log")
        try:
            candidate = _identity(process.pid)
        except (FileNotFoundError, ProcessLookupError):
            time.sleep(0.05)
            continue
        cmdline = (Path("/proc") / str(process.pid) / "cmdline").read_bytes()
        if (
            candidate.executable == str(expected_executable.resolve())
            and candidate.cwd == str(stable_cwd.resolve())
            and candidate.uid == os.getuid()
            and candidate.pgid == process.pid
            and candidate.session == process.pid
            and candidate.netns_inode == os.stat("/proc/self/ns/net").st_ino
            and marker in cmdline
        ):
            if candidate == previous:
                identity = candidate
                break
            previous = candidate
        time.sleep(0.05)
    if identity is None:
        from native.core.process_control import stop_group

        stop_group(process, kind=f"p10-{role}")
        _PROCESSES.pop(key, None)
        raise RuntimeError(f"P10 {role} identity was not established; its direct child was reaped")

    record = {
        "schema_version": 1,
        "owner": "p10-lifecycle",
        "instance_id": config.instance_id,
        "role": role,
        "process": asdict(identity),
        "resource_sha256": hashlib.sha256(_private_file(config.nginx_conf) if role == "static-ui" else expected_executable.read_bytes()).hexdigest(),
    }
    _write_new_private(owner_path, record)
    return identity, True


def _start_static_ui_locked(config: InstanceConfig, *, nginx_environment: Mapping[str, str]) -> tuple[ProcessIdentity, bool]:
    validate_config(config)
    existing = _owner_path(config, "static-ui")
    if existing.exists() or existing.is_symlink():
        return _verify_owned(config, "static-ui")[1], False
    _assert_port_free(UI_PORT)
    nginx_prefix = str(config.nginx_root) + "/"
    argv = (str(config.nginx_binary), "-p", nginx_prefix, "-c", str(config.nginx_conf))
    log = config.nginx_root / "startup.log"
    safe_env = {
        "PATH": f"{config.repo_root}/.runtime/tools:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    openssl_prefix = config.repo_root / ".runtime/crypto/install"
    approved_openssl_env = {
        "OPENSSL_CONF": str(openssl_prefix / "ssl/oqs-provider.cnf"),
        "OPENSSL_MODULES": str(openssl_prefix / "lib/ossl-modules"),
    }
    for key, expected in approved_openssl_env.items():
        if key in nginx_environment:
            if nginx_environment[key] != expected:
                raise RuntimeError("P10 Nginx environment differs from the project-local OpenSSL prefix")
        safe_env[key] = expected
    test = subprocess.run(
        [str(config.nginx_binary), "-t", "-p", nginx_prefix, "-c", str(config.nginx_conf)],
        cwd=config.repo_root,
        env=safe_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=20,
        check=False,
    )
    if test.returncode != 0:
        raise RuntimeError("Locked Nginx rejected the fixed P10 static-host config")
    _append_private(log, test.stdout[-8192:])
    identity, created = _start_process(
        config,
        role="static-ui",
        argv=argv,
        expected_executable=config.nginx_binary,
        cwd=config.repo_root,
        env=safe_env,
        log_path=log,
        marker=os.fsencode(config.nginx_conf),
    )
    return _verify_owned(config, "static-ui")[1], created


def start_static_ui(config: InstanceConfig, *, nginx_environment: Mapping[str, str]) -> tuple[ProcessIdentity, bool]:
    validate_config(config)
    lock_fd = _role_lock(config, "static-ui")
    try:
        return _start_static_ui_locked(config, nginx_environment=nginx_environment)
    finally:
        _role_unlock(lock_fd)


def _start_worker_locked(config: InstanceConfig) -> tuple[ProcessIdentity, bool]:
    validate_config(config)
    argv = (
        str(config.python_binary),
        "-B",
        "-m",
        "deploy.phase1.worker",
    )
    identity, created = _start_process(
        config,
        role="serial-worker",
        argv=argv,
        expected_executable=config.python_binary,
        cwd=config.repo_root,
        env=_worker_environment(config),
        log_path=config.worker_log,
        marker=b"deploy.phase1.worker",
    )
    return _verify_owned(config, "serial-worker")[1], created


def start_serial_worker(config: InstanceConfig) -> tuple[ProcessIdentity, bool]:
    validate_config(config)
    lock_fd = _role_lock(config, "serial-worker")
    try:
        return _start_worker_locked(config)
    finally:
        _role_unlock(lock_fd)


def _group_members(pgid: int) -> list[tuple[int, str]]:
    members = []
    for child in Path("/proc").iterdir():
        if not child.name.isdecimal():
            continue
        try:
            fields = (child / "stat").read_text(encoding="ascii").rpartition(")")[2].split()
            if int(fields[2]) == pgid:
                members.append((int(child.name), fields[0]))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return members


def reap_exited_child(process: subprocess.Popen, record: Mapping[str, object]) -> bool:
    """Use a retained direct-child handle, never a bare stale PID, for cleanup."""
    if process.pid != record.get("pid"):
        return False
    if process.returncode is not None:
        if Path(f"/proc/{process.pid}").exists() or any(state not in {"Z", "X"} for _, state in _group_members(process.pid)):
            raise RuntimeError("Exited child PID/group has been reused; preserving its owner")
        return True
    event = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    if event is None:
        return False
    proc = Path(f"/proc/{process.pid}")
    fields = (proc / "stat").read_text().rpartition(")")[2].split()
    if fields[19] != record.get("start_time") or proc.stat().st_uid != record.get("uid") or int(fields[2]) != record.get("pgid") or int(fields[3]) != record.get("session"):
        raise RuntimeError("Exited direct-child identity changed; preserving its owner")
    from native.core.process_control import stop_group

    stop_group(process, kind="p10-exited-child")
    return True


def retain_exited_record(path: Path, raw: bytes) -> None:
    if _private_file(path) != raw:
        raise RuntimeError("Exited child owner changed during cleanup")
    path.rename(path.with_name(path.name + ".exited-" + uuid4().hex))


def _stop_owned_locked(config: InstanceConfig, role: str) -> None:
    """Stop only a verified owner group; ambiguous or reused PIDs fail closed."""
    key = (config.profile, role)
    process = _PROCESSES.get(key)
    owner_path = _owner_path(config, role)
    raw = _private_file(owner_path)
    recorded = json.loads(raw)
    if process is not None and reap_exited_child(process, recorded["process"]):
        if role == "static-ui":
            pid_path = config.nginx_root / "nginx.pid"
            if pid_path.exists():
                pid_raw = _private_file(pid_path)
                if pid_raw.strip() != str(process.pid).encode():
                    raise RuntimeError("Exited UI PID file changed")
                retain_exited_record(pid_path, pid_raw)
        retain_exited_record(owner_path, raw)
        _PROCESSES.pop(key, None)
        return
    record, identity = _verify_owned(config, role)
    if process is None or process.pid != identity.pid:
        raise RuntimeError("P10 owner is not this persistent manager's waitable direct child")
    from native.core.process_control import stop_group

    stop_group(process, kind=f"p10-{role}")

    owner_path = _owner_path(config, role)
    if json.loads(_private_file(owner_path)) != record:
        raise RuntimeError("P10 owner record changed during stop; refusing removal")
    owner_path.unlink()
    _PROCESSES.pop(key, None)


def stop_owned(config: InstanceConfig, role: str) -> None:
    validate_config(config)
    lock_fd = _role_lock(config, role)
    try:
        _stop_owned_locked(config, role)
    finally:
        _role_unlock(lock_fd)


def adapter_identity(record: Mapping[str, object]) -> ProcessIdentity:
    """Read a P10 service-owner sidecar, including the network namespace."""
    required = set(ProcessIdentity.__dataclass_fields__)
    if set(record) != required:
        raise RuntimeError("P10 API adapter identity schema changed; fail closed")
    for key in required:
        expected_type = int if key in {"pid", "uid", "pgid", "session", "netns_inode"} else str
        if type(record[key]) is not expected_type:
            raise RuntimeError("P10 API adapter identity field type changed")
    return ProcessIdentity(**cast(dict[str, Any], dict(record)))


def validate_p07_api_record(record: Mapping[str, object], config: InstanceConfig) -> ProcessIdentity:
    identity = adapter_identity(record)
    actual = _identity(identity.pid)
    argv = (Path("/proc") / str(identity.pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    expected_argv = [
        os.fsencode(config.python_binary),
        b"-B",
        b"-m",
        b"granian",
        b"--interface",
        b"asgi",
        b"--host",
        b"127.0.0.1",
        b"--port",
        str(API_PORT).encode("ascii"),
        b"--workers",
        b"1",
        b"deploy.phase1.entrypoint:app",
    ]
    if (
        actual != identity
        or identity.uid != os.getuid()
        or identity.pgid != identity.pid
        or identity.session != identity.pid
        or identity.netns_inode != os.stat("/proc/self/ns/net").st_ino
        or identity.executable != str(config.python_binary.resolve())
        or identity.cwd != str(config.repo_root.resolve())
        or argv != expected_argv
        or not _uses_profile(identity.pid, config.profile)
    ):
        raise RuntimeError("P10 requires the exact owned selected-profile P07 API process on 127.0.0.1:20999")
    return identity


def validate_p05_gateway_status(status: Mapping[str, object], config: InstanceConfig) -> None:
    record = status.get("identity")
    if not isinstance(record, Mapping):
        raise RuntimeError("P10 gateway adapter must expose its exact P05 owner identity")
    identity = adapter_identity(record)
    actual = _identity(identity.pid)
    p05_config = config.runtime_root / "nginx.conf"
    argv = (Path("/proc") / str(identity.pid) / "cmdline").read_bytes()
    if (
        actual != identity
        or identity.uid != os.getuid()
        or identity.pgid != identity.pid
        or identity.session != identity.pid
        or identity.netns_inode != os.stat("/proc/self/ns/net").st_ino
        or identity.executable != str(config.nginx_binary.resolve())
        or identity.cwd != str(config.repo_root.resolve())
        or os.fsencode(p05_config) not in argv
    ):
        raise RuntimeError("P10 requires the exact P05 Nginx process in this release network namespace")


def require_owned_tls_ports(gateway: P05GatewayAdapter, config: InstanceConfig) -> Mapping[str, object]:
    """TLS ports remain P05-owned; P10 validates its adapter and never binds a proxy."""
    status = gateway.status(config)
    ports = status.get("ports")
    if status.get("status") != "running" or not isinstance(ports, (list, tuple)) or tuple(ports) != TLS_PORTS:
        raise RuntimeError("P10 requires the project-owned P05 TLS gateway on 20443/21443")
    validate_p05_gateway_status(status, config)
    return status


def stop_release_services(
    config: InstanceConfig,
    *,
    api: P07ApiAdapter,
    gateway: P05GatewayAdapter,
) -> dict[str, object]:
    """Close only this instance after its adapter confirms a safe Run boundary."""
    validate_config(config)
    stopped: list[str] = []
    # Stop accepting browser work before touching the worker or API.
    ui_owner = _owner_path(config, "static-ui")
    if ui_owner.exists() or ui_owner.is_symlink():
        stop_owned(config, "static-ui")
        stopped.append("static-ui")

    api_status = api.status(config)
    if api_status.get("status") == "running":
        api_record = api_status.get("identity")
        if not isinstance(api_record, Mapping):
            raise RuntimeError("P07 adapter lacks the registered API identity")
        validate_p07_api_record(api_record, config)
        decision = api.prepare_stop(config)
        if decision.get("safe_to_stop") is not True:
            raise RuntimeError("P07 adapter did not prove an idle/recovered Run boundary; services remain running")
        worker_owner = _owner_path(config, "serial-worker")
        if worker_owner.exists() or worker_owner.is_symlink():
            stop_owned(config, "serial-worker")
            stopped.append("serial-worker")
        api.stop(config)
        if api.status(config).get("status") != "stopped":
            raise RuntimeError("P07 API adapter did not confirm its exact process stopped")
        stopped.append("p07-api")
    elif _owner_path(config, "serial-worker").exists() or _owner_path(config, "serial-worker").is_symlink():
        raise RuntimeError("P07 API is unavailable while this instance has a worker owner; recovery audit required")

    gateway_status = gateway.status(config)
    if gateway_status.get("status") == "running":
        validate_p05_gateway_status(gateway_status, config)
        gateway.stop(config)
        if gateway.status(config).get("status") != "stopped":
            raise RuntimeError("P05 gateway adapter did not confirm its exact process stopped")
        stopped.append("p05-gateway")
    return {"status": "stopped", "services": stopped}


def start_release_services(
    config: InstanceConfig,
    *,
    api: P07ApiAdapter,
    gateway: P05GatewayAdapter,
    nginx_environment: Mapping[str, str],
) -> dict[str, object]:
    """Fixed orchestration sketch; root supplies only repository-owned adapters."""
    validate_config(config)
    gateway_started = False
    api_started = False
    local_started: list[str] = []
    try:
        tls_status = gateway.status(config)
        if tls_status.get("status") != "running":
            for port in TLS_PORTS:
                _assert_port_free(port)
            gateway.start(config)
            gateway_started = True
        require_owned_tls_ports(gateway, config)

        api_status = api.status(config)
        if api_status.get("status") != "running":
            _assert_port_free(API_PORT)
            api.start(config)
            api_started = True
        api_record = api.status(config).get("identity")
        if not isinstance(api_record, Mapping):
            raise RuntimeError("P07 adapter must expose its exact process.json identity")
        api_identity = validate_p07_api_record(api_record, config)

        worker_identity, worker_created = start_serial_worker(config)
        if worker_created:
            local_started.append("serial-worker")
        # Open the browser-facing origin last, after API/gateway/worker ownership is established.
        ui_identity, ui_created = start_static_ui(config, nginx_environment=nginx_environment)
        if ui_created:
            local_started.append("static-ui")
        return {
            "status": "started",
            "ui_port": UI_PORT,
            "api_port": API_PORT,
            "tls_ports": TLS_PORTS,
            "api_pid": api_identity.pid,
            "ui_pid": ui_identity.pid,
            "worker_pid": worker_identity.pid,
            "readiness": "process ownership only; authenticated real-Run health gate remains required",
        }
    except BaseException:
        for role in reversed(local_started):
            stop_owned(config, role)
        if api_started:
            api.stop(config)
        if gateway_started:
            gateway.stop(config)
        raise
