"""P10 fixed offline namespace demonstration.

This module orchestrates the reviewed P10 release package.  It
has no caller-selectable path, profile, port, executable, command, or URL.  The
only child mode is entered by this module's own fixed ``unshare`` invocation.
The report returned by this module is an observation, never a P10 gate PASS.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
UNSHARE = Path("/usr/bin/unshare")
IP = Path("/usr/bin/ip")
REDIS_RELATIVE = Path("framework/redis-7.2.16/bin/redis-server")
PRESERVED_PARENT_PORTS = (16379, 19999, 19527, 18443, 19443)
NAMESPACE_RELEASE_PORTS = (16379, 19528, 20443, 20999, 21443)
EXTERNAL_TARGET = ("1.1.1.1", 443)
CASE_DEADLINE_SECONDS = 3400
CHILD_WAIT_LIMIT_SECONDS = 3100
CHILD_TERM_GRACE_SECONDS = 180
PARENT_MANAGER_EXIT_SECONDS = 30
CHILD_MANAGER_EXIT_SECONDS = 30
REDIS_READY_SECONDS = 15
CONTROL_LOCK_NAME = "namespace-demo.active.json"
ENV_MODE = "P10_NAMESPACE_MODE"
ENV_PARENT_PID = "P10_NAMESPACE_PARENT_PID"
ENV_PARENT_NETNS = "P10_NAMESPACE_PARENT_NETNS"
ENV_ATTEMPT = "P10_NAMESPACE_ATTEMPT"
ENV_ATTEMPT_ID = "P10_NAMESPACE_ATTEMPT_ID"
ENV_RAW_DEADLINE = "P10_NAMESPACE_DEADLINE_RAW"
_PROXY_KEYS = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"})
_HEX_ID = re.compile(r"[0-9a-f]{32}\Z")
_REDIS_PASSWORD = re.compile(r"[A-Za-z0-9_-]{16,256}\Z")


class NamespacePreparationBlocked(RuntimeError):
    """A fixed namespace boundary, owner, or real demo observation failed."""


class Checks:
    def __init__(self) -> None:
        self.count = 0

    def require(self, condition: Any) -> None:
        self.count += 1
        if not condition:
            raise NamespacePreparationBlocked("a required isolated P10 observation failed")


def _raw_now() -> float:
    if not hasattr(time, "CLOCK_MONOTONIC_RAW"):
        raise NamespacePreparationBlocked("the fixed RAW monotonic clock is unavailable")
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def _remaining(deadline: float) -> float:
    remaining = deadline - _raw_now()
    if remaining <= 0:
        raise NamespacePreparationBlocked("the fixed P10 RAW deadline expired")
    return remaining


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise NamespacePreparationBlocked("a fixed private JSON file has duplicate members")
        value[key] = item
    return value


def _strict_object(raw: bytes, *, maximum: int = 65536) -> dict[str, Any]:
    if len(raw) > maximum:
        raise NamespacePreparationBlocked("a fixed private JSON file exceeded its bound")
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_strict_pairs,
            parse_constant=lambda _item: (_ for _ in ()).throw(ValueError("nonfinite")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise NamespacePreparationBlocked("a fixed private JSON file is malformed") from error
    if not isinstance(value, dict):
        raise NamespacePreparationBlocked("a fixed private JSON file is not an object")
    return value


def _json_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _private_directory(path: Path, *, parent: Path | None = None) -> None:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise NamespacePreparationBlocked("a P10 private directory is symlinked or noncanonical")
    if parent is not None and path.parent != parent:
        raise NamespacePreparationBlocked("a P10 private directory escaped its fixed parent")
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise NamespacePreparationBlocked("a P10 private directory must be owned mode 0700")


def _private_file(path: Path, *, maximum: int = 65536) -> bytes:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise NamespacePreparationBlocked("a P10 private file is symlinked or noncanonical")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise NamespacePreparationBlocked("a P10 private file has unsafe mode, links, or size")
        raw = os.read(descriptor, maximum + 1)
    finally:
        os.close(descriptor)
    if len(raw) > maximum:
        raise NamespacePreparationBlocked("a P10 private file exceeded its read bound")
    return raw


def _write_private_once(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        info = os.fstat(output.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise NamespacePreparationBlocked("a new P10 private file failed its identity check")
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())


def _write_report_once(path: Path, value: dict[str, Any]) -> None:
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    _write_private_once(path, payload)


def _runtime_modules():
    """Load only the already-reviewed P10 manager/lifecycle binding."""
    from deploy.phase1 import lifecycle
    from profiles.tls import gateway

    if gateway._PROJECT_ID != PROJECT_ID:
        raise NamespacePreparationBlocked("the P10 runtime project binding changed")
    return gateway, lifecycle


def _control_root(gateway) -> Path:
    control = gateway.RUNTIME / "p10-control"
    _private_directory(gateway.RUNTIME, parent=gateway.RUNTIME.parent)
    _private_directory(control, parent=gateway.RUNTIME)
    return control


def _identity_value(lifecycle, pid: int) -> dict[str, Any]:
    from dataclasses import asdict

    return asdict(lifecycle._identity(pid))


def _identity_is_current(lifecycle, expected: dict[str, Any]) -> bool:
    try:
        return _identity_value(lifecycle, int(expected["pid"])) == expected
    except (FileNotFoundError, ProcessLookupError, PermissionError, KeyError, TypeError, ValueError, OSError):
        return False


def _wait_identity_exit(lifecycle, expected: dict[str, Any], timeout: float, *, direct_child: bool = False) -> bool:
    deadline = time.monotonic() + timeout
    pid = int(expected["pid"])
    while time.monotonic() < deadline:
        if direct_child:
            try:
                reaped, _ = os.waitpid(pid, os.WNOHANG)
                if reaped == pid:
                    return True
            except ChildProcessError:
                pass
        try:
            current = _identity_value(lifecycle, pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            return True
        if current != expected:
            return True
        time.sleep(0.05)
    return not _identity_is_current(lifecycle, expected)


def _wait_namespace_launcher(lifecycle, pid: int, root: Path, parent_netns: int, timeout: float) -> dict[str, Any]:
    python = _runtime_modules()[0].RUNTIME.parent / "framework/venv/bin/python"
    expected_argv = [os.fsencode(python), b"-B", b"-m", b"deploy.phase1.namespace", b"__child"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            identity = _identity_value(lifecycle, pid)
            argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        except PermissionError:
            time.sleep(0.01)
            continue
        except (FileNotFoundError, ProcessLookupError, OSError):
            raise NamespacePreparationBlocked("the fixed unshare child exited before its Python entrypoint") from None
        if argv == expected_argv:
            if (
                identity["executable"] != str(python.resolve(strict=True))
                or identity["cwd"] != str(root)
                or identity["uid"] != os.getuid()
                or identity["pgid"] != pid
                or identity["session"] != pid
                or identity["netns_inode"] == parent_netns
            ):
                raise NamespacePreparationBlocked("the unshare child identity or network namespace is invalid")
            return identity
        time.sleep(0.01)
    raise NamespacePreparationBlocked("unshare did not reach the exact fixed child module before its deadline")


def _proc_listener_inodes(ports: set[int]) -> dict[int, set[str]]:
    listeners = {port: set() for port in ports}
    for proc_net in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
        try:
            lines = proc_net.read_text(encoding="ascii").splitlines()[1:]
        except OSError as error:
            raise NamespacePreparationBlocked("the fixed /proc socket inventory is unavailable") from error
        for line in lines:
            fields = line.split()
            if len(fields) < 10 or fields[3] != "0A":
                continue
            try:
                port = int(fields[1].rsplit(":", 1)[1], 16)
            except (IndexError, ValueError):
                raise NamespacePreparationBlocked("the fixed /proc socket inventory is malformed") from None
            if port in listeners:
                listeners[port].add(fields[9])
    return listeners


def _listener_identities(lifecycle, ports: tuple[int, ...]) -> dict[str, list[dict[str, Any]]]:
    inodes = _proc_listener_inodes(set(ports))
    owners: dict[str, set[int]] = {str(port): set() for port in ports}
    wanted = {inode for values in inodes.values() for inode in values}
    if not wanted:
        return {str(port): [] for port in ports}
    for proc_entry in os.scandir("/proc"):
        if not proc_entry.name.isdecimal():
            continue
        fd_root = Path("/proc") / proc_entry.name / "fd"
        try:
            descriptors = os.scandir(fd_root)
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
            continue
        with descriptors:
            for descriptor in descriptors:
                try:
                    target = os.readlink(descriptor.path)
                except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
                    continue
                if target.startswith("socket:[") and target.endswith("]") and target[8:-1] in wanted:
                    for port, values in inodes.items():
                        if target[8:-1] in values:
                            owners[str(port)].add(int(proc_entry.name))
    result: dict[str, list[dict[str, Any]]] = {}
    for port in ports:
        identities: dict[int, dict[str, Any]] = {}
        for pid in sorted(owners[str(port)]):
            try:
                identity = _identity_value(lifecycle, pid)
            except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
                raise NamespacePreparationBlocked("a listener owner changed during the /proc identity read") from None
            if identity["uid"] != os.getuid():
                raise NamespacePreparationBlocked("a fixed service port has an unexpected process owner")
            identities[pid] = identity
        if inodes[port] and not identities:
            raise NamespacePreparationBlocked("a listening socket has no readable process identity")
        result[str(port)] = [identities[pid] for pid in sorted(identities)]
    return result


def _stable_baseline(lifecycle, checks: Checks) -> dict[str, list[dict[str, Any]]]:
    first = _listener_identities(lifecycle, PRESERVED_PARENT_PORTS)
    second = _listener_identities(lifecycle, PRESERVED_PARENT_PORTS)
    checks.require(first == second)
    checks.require(all(len(first[str(port)]) >= 1 for port in PRESERVED_PARENT_PORTS))
    return first


def _verify_baseline(lifecycle, baseline: dict[str, list[dict[str, Any]]], checks: Checks) -> None:
    checks.require(_listener_identities(lifecycle, PRESERVED_PARENT_PORTS) == baseline)


def _private_attempt(control: Path, attempt_id: str) -> Path:
    if not _HEX_ID.fullmatch(attempt_id):
        raise NamespacePreparationBlocked("the internally generated P10 attempt ID is invalid")
    path = control / f"namespace-{attempt_id}"
    path.mkdir(mode=0o700, parents=False, exist_ok=False)
    _private_directory(path, parent=control)
    return path


def _remove_owned_attempt(path: Path, control: Path) -> None:
    """Remove only the private child tree created by this invocation."""
    _private_directory(path, parent=control)
    allowed_files = {"result.json", "redis.conf", "redis.log", "redis.pid", "child.log"}
    allowed_dirs = {"redis-data"}
    for directory, names, files in os.walk(path, followlinks=False):
        current = Path(directory)
        if current.is_symlink() or current.resolve(strict=True).is_relative_to(path.resolve(strict=True)) is False:
            raise NamespacePreparationBlocked("the P10 attempt cleanup path escaped its owned tree")
        for name in names:
            item = current / name
            if name not in allowed_dirs or item.is_symlink():
                raise NamespacePreparationBlocked("the P10 attempt contains an unexpected directory")
            info = item.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise NamespacePreparationBlocked("the P10 attempt directory identity changed")
        for name in files:
            item = current / name
            if name not in allowed_files or item.is_symlink():
                raise NamespacePreparationBlocked("the P10 attempt contains an unexpected file")
            info = item.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise NamespacePreparationBlocked("the P10 attempt file identity changed")
    shutil.rmtree(path)
    if path.exists() or path.is_symlink():
        raise NamespacePreparationBlocked("the private P10 attempt tree remains after cleanup")


def _acquire_control_marker(control: Path, lifecycle, attempt_id: str) -> tuple[Path, bytes]:
    from dataclasses import asdict

    marker = control / CONTROL_LOCK_NAME
    owner = asdict(lifecycle._identity(os.getpid()))
    value = {
        "schema_version": "1.0.0",
        "project_id": PROJECT_ID,
        "attempt_id": attempt_id,
        "owner_identity": owner,
        "parent_netns_inode": os.stat("/proc/self/ns/net").st_ino,
    }
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    _write_private_once(marker, payload)
    return marker, payload


def _release_control_marker(marker: Path, payload: bytes) -> None:
    if _private_file(marker, maximum=4096) != payload:
        raise NamespacePreparationBlocked("the P10 namespace concurrency marker changed owner")
    marker.unlink()


def _require_parent_owner(lifecycle, marker: Path, payload: bytes) -> None:
    value = _strict_object(payload, maximum=4096)
    if _private_file(marker, maximum=4096) != payload or _identity_value(lifecycle, os.getpid()) != value["owner_identity"]:
        raise NamespacePreparationBlocked("the namespace parent's complete live identity changed")


def _bind_parent_from_marker(lifecycle, marker: Path, parent_pid: int, parent_netns: int) -> dict[str, Any]:
    """Bind the kernel parent while its full identity is checked outside userns.

    Linux denies child user namespaces access to the host parent's exe/cwd/ns.
    The controller checks all fields before launch and after child exit; here
    its private marker is bound to kernel PPID and the still-readable live
    start time, UID, process/session groups and exact command digest.
    """
    value = _strict_object(_private_file(marker, maximum=4096), maximum=4096)
    expected = value.get("owner_identity")
    fields = set(_identity_value(lifecycle, os.getpid()))
    if (
        set(value) != {"schema_version", "project_id", "attempt_id", "owner_identity", "parent_netns_inode"}
        or value.get("schema_version") != "1.0.0"
        or value.get("project_id") != PROJECT_ID
        or not isinstance(expected, dict)
        or set(expected) != fields
        or os.getppid() != parent_pid
        or expected.get("pid") != parent_pid
        or expected.get("uid") != os.getuid()
        or os.getuid() != 1000
        or expected.get("netns_inode") != parent_netns
        or value.get("parent_netns_inode") != parent_netns
    ):
        raise NamespacePreparationBlocked("the namespace parent marker is not bound to its kernel parent")
    proc = Path("/proc") / str(parent_pid)
    raw = (proc / "stat").read_text(encoding="ascii")
    stat_fields = raw[raw.rfind(")") + 2 :].split()
    status = (proc / "status").read_text(encoding="ascii")
    uid_line = next(line for line in status.splitlines() if line.startswith("Uid:"))
    if len(stat_fields) < 20:
        raise NamespacePreparationBlocked("the namespace parent's live kernel metadata is malformed")
    live = {
        "pid": parent_pid,
        "start_time": stat_fields[19],
        "uid": int(uid_line.split()[1]),
        "pgid": int(stat_fields[2]),
        "session": int(stat_fields[3]),
        "command_sha256": hashlib.sha256((proc / "cmdline").read_bytes()).hexdigest(),
    }
    if {key: expected[key] for key in live} != live or os.getppid() != parent_pid:
        raise NamespacePreparationBlocked("the namespace parent's live kernel identity changed")
    return expected


def _child_environment(root: Path, parent_netns: int, parent_pid: int, attempt: Path, attempt_id: str, deadline: float) -> dict[str, str]:
    required = {"HOME", "PATH"}
    if not required.issubset(os.environ) or not os.environ["HOME"] or not os.environ["PATH"]:
        raise NamespacePreparationBlocked("the bound HOME/PATH environment is incomplete")
    configured_root = os.environ.get("ROOT", str(root))
    if configured_root != str(root):
        raise NamespacePreparationBlocked("the inherited ROOT differs from the fixed repository")
    environment = {
        "HOME": os.environ["HOME"],
        "PATH": os.environ["PATH"],
        "ROOT": str(root),
        "PYTHONPATH": os.environ.get("PYTHONPATH", str(root)),
        "PYTHONDONTWRITEBYTECODE": "1",
        "UV_NO_SYNC": "1",
        "UV_OFFLINE": "1",
        ENV_MODE: "child-v1",
        ENV_PARENT_PID: str(parent_pid),
        ENV_PARENT_NETNS: str(parent_netns),
        ENV_ATTEMPT: str(attempt),
        ENV_ATTEMPT_ID: attempt_id,
        ENV_RAW_DEADLINE: repr(deadline),
    }
    if any(key.lower() in _PROXY_KEYS for key in environment):
        raise NamespacePreparationBlocked("a proxy variable entered the fixed child environment")
    return environment


def _ip_rows(*fixed_args: str) -> list[dict[str, Any]]:
    if not IP.is_file() or IP.is_symlink():
        raise NamespacePreparationBlocked("the fixed iproute2 executable is unavailable")
    result = subprocess.run(
        [str(IP), "-json", *fixed_args],
        cwd=Path.cwd(),
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=5,
        check=True,
        text=True,
    )
    try:
        rows = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise NamespacePreparationBlocked("iproute2 returned malformed network evidence") from error
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise NamespacePreparationBlocked("iproute2 returned a noncanonical network inventory")
    return rows


def _prove_namespace(parent_netns: int, checks: Checks) -> tuple[int, int]:
    child_netns = os.stat("/proc/self/ns/net").st_ino
    checks.require(child_netns != parent_netns)
    links = _ip_rows("link", "show")
    checks.require({row.get("ifname") for row in links} == {"lo"})
    checks.require("UP" in links[0].get("flags", []))
    addresses = _ip_rows("address", "show")
    checks.require({row.get("ifname") for row in addresses} == {"lo"})
    for family in ("-4", "-6"):
        routes = _ip_rows(family, "route", "show", "table", "all")
        checks.require(all(route.get("dst") != "default" for route in routes))
        checks.require(all(route.get("dev") in (None, "lo") for route in routes))
    external = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    external.settimeout(3)
    try:
        external_errno = external.connect_ex(EXTERNAL_TARGET)
    finally:
        external.close()
    checks.require(external_errno == errno.ENETUNREACH)
    _prove_loopback_tcp(checks)
    return child_netns, external_errno


def _prove_loopback_tcp(checks: Checks) -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    port = listener.getsockname()[1]
    observed: list[bytes] = []
    failures: list[BaseException] = []

    def accept_one() -> None:
        try:
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(3)
                observed.append(peer.recv(8))
                peer.sendall(b"p10-ok")
        except BaseException as error:
            failures.append(error)

    worker = threading.Thread(target=accept_one, name="p10-fixed-loopback-echo", daemon=False)
    worker.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
            client.sendall(b"p10-loop")
            response = client.recv(8)
    finally:
        worker.join(timeout=4)
        listener.close()
    checks.require(not worker.is_alive() and not failures)
    checks.require(observed == [b"p10-loop"] and response == b"p10-ok")


def _read_original_redis_password() -> str:
    from worker.pqc.runtime import bank

    url = bank.redis_url()
    parsed = urlsplit(url)
    password = unquote(parsed.password or "")
    if parsed.scheme != "redis" or parsed.hostname != "127.0.0.1" or parsed.port != 16379 or parsed.path != "/14" or parsed.query or parsed.fragment or not _REDIS_PASSWORD.fullmatch(password):
        raise NamespacePreparationBlocked("the fixed P07 local Redis credential binding is unavailable")
    return password


def _locked_redis_binary(root: Path, runtime_root: Path) -> tuple[Path, str]:
    path = runtime_root.parent / REDIS_RELATIVE
    lock_path = root / ".plan/environment.lock.json"
    if lock_path.is_symlink() or not lock_path.is_file():
        raise NamespacePreparationBlocked("the frozen environment lock is unavailable")
    lock = _strict_object(lock_path.read_bytes(), maximum=1024 * 1024)
    expected = lock.get("installed_tool_sha256", {}).get(str(path))
    actual_version = lock.get("actual_versions", {}).get("framework", {}).get("redis")
    if (
        not isinstance(expected, str)
        or not re.fullmatch(r"[0-9a-f]{64}", expected)
        or actual_version != "Redis server v=7.2.16 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 build=b7f8786fe972ea36"
        or path.is_symlink()
        or not path.is_file()
        or hashlib.sha256(path.read_bytes()).hexdigest() != expected
    ):
        raise NamespacePreparationBlocked("the local Redis executable differs from its exact frozen digest/version")
    return path, expected


def _redis_resp(password: str, command: tuple[str, ...]) -> bytes:
    if not command:
        raise NamespacePreparationBlocked("the fixed Redis probe command is empty")
    commands = (("AUTH", password), command) if command[0] != "AUTH" else (command,)
    data: list[bytes] = []
    for fields in commands:
        data.append(f"*{len(fields)}\r\n".encode("ascii"))
        for field in fields:
            encoded = field.encode("utf-8")
            data.extend((f"${len(encoded)}\r\n".encode("ascii"), encoded, b"\r\n"))
    return b"".join(data)


def _redis_probe(password: str) -> bool:
    with socket.create_connection(("127.0.0.1", 16379), timeout=1) as client:
        client.settimeout(1)
        client.sendall(_redis_resp(password, ("PING",)))
        response = client.makefile("rb")
        authenticated = response.readline(256)
        pong = response.readline(256)
    return authenticated == b"+OK\r\n" and pong == b"+PONG\r\n"


def _start_private_redis(attempt: Path, root: Path, runtime_root: Path, checks: Checks):
    from deploy.phase1 import lifecycle

    redis_binary, digest = _locked_redis_binary(root, runtime_root)
    password = _read_original_redis_password()
    data = attempt / "redis-data"
    data.mkdir(mode=0o700)
    _private_directory(data, parent=attempt)
    config = attempt / "redis.conf"
    log = attempt / "redis.log"
    if not _REDIS_PASSWORD.fullmatch(password):
        password = ""
        raise NamespacePreparationBlocked("the local Redis password is outside the private config alphabet")
    config_text = (
        f'bind 127.0.0.1\nport 16379\nprotected-mode yes\ndaemonize no\nsave ""\nappendonly no\ndatabases 16\ndir "{data}"\npidfile "{attempt / "redis.pid"}"\nrequirepass "{password}"\nlogfile ""\n'
    ).encode("ascii")
    _write_private_once(config, config_text)
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    process = None
    identity = None
    try:
        with os.fdopen(descriptor, "ab") as output:
            process = subprocess.Popen(
                [str(redis_binary), str(config)],
                cwd=data,
                env={"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
        identity = _identity_value(lifecycle, process.pid)
        checks.require(
            identity["executable"] == str(redis_binary.resolve())
            and identity["cwd"] == str(data)
            and identity["uid"] == os.getuid()
            and identity["pgid"] == process.pid
            and identity["session"] == process.pid
            and identity["netns_inode"] == os.stat("/proc/self/ns/net").st_ino
        )
        deadline = time.monotonic() + REDIS_READY_SECONDS
        ready = False
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise NamespacePreparationBlocked("the private Redis child exited before authenticated readiness")
            try:
                ready = _redis_probe(password)
            except OSError:
                ready = False
            if ready:
                break
            time.sleep(0.05)
        checks.require(ready)
        # Redis rewrites its process title after parsing the startup config.
        # Bind shutdown to the complete authenticated, ready child identity.
        ready_identity = _identity_value(lifecycle, process.pid)
        checks.require(all(ready_identity[key] == identity[key] for key in identity if key != "command_sha256"))
        identity = ready_identity
        # Redis has parsed its private config; remove the one secret-bearing file
        # before any manager, API, browser, or observation action is started.
        _private_file(config, maximum=65536)
        config.unlink()
        checks.require(not config.exists() and _redis_probe(password))
        password = ""
        return process, identity, digest, True
    except BaseException:
        password = ""
        if process is not None and process.poll() is None and identity is not None and _identity_is_current(lifecycle, identity):
            from native.core.process_control import stop_group

            stop_group(process, kind="p10-private-netns-redis")
        raise


def _manager_profile_clean(manager, lifecycle, expected: dict[str, Any]) -> bool:
    try:
        owner = manager._read_manager_owner()
        if owner.get("profile_id") != "clean":
            return False
        marker_identity = owner.get("owner_identity")
        if not isinstance(marker_identity, dict):
            return False
        actual = _identity_value(lifecycle, int(marker_identity["pid"]))
        keys = set(marker_identity)
        if {key: actual[key] for key in keys} != marker_identity:
            return False
        return actual == expected
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError, KeyError, TypeError, ValueError):
        return False


def _current_namespace_manager(manager, lifecycle) -> tuple[str, dict[str, Any]] | None:
    """Identify a manager marker only when its complete process identity is readable."""
    if not manager.MARKER.exists():
        if manager.SOCKET.exists() or manager.SOCKET.is_symlink():
            raise NamespacePreparationBlocked("P10 manager socket exists without its owner marker")
        return None
    value = _strict_object(_private_file(manager.MARKER, maximum=4096), maximum=4096)
    if (
        set(value) != {"schema_version", "project_id", "profile_id", "owner_identity"}
        or value.get("schema_version") != "1.0.0"
        or value.get("project_id") != PROJECT_ID
        or value.get("profile_id") not in {"main", "clean"}
        or not isinstance(value.get("owner_identity"), dict)
        or set(value["owner_identity"]) != set(manager.FIELDS)
    ):
        raise NamespacePreparationBlocked("the visible P10 marker is outside its closed schema")
    identity = _identity_value(lifecycle, int(value["owner_identity"]["pid"]))
    if {key: identity[key] for key in manager.FIELDS} != value["owner_identity"]:
        raise NamespacePreparationBlocked("the visible P10 marker owner identity changed")
    return value["profile_id"], identity


def _clean_services_absent(manager, assets, lifecycle, checks: Checks) -> bool:
    try:
        config = assets.instance_config("clean")
        current_manager = _current_namespace_manager(manager, lifecycle)
        owner_paths = (
            lifecycle._owner_path(config, "static-ui"),
            lifecycle._owner_path(config, "serial-worker"),
            config.service_root / "api.owner.json",
            config.application_root / "process.json",
        )
        checks.require(all(not path.exists() and not path.is_symlink() for path in owner_paths))
        checks.require(current_manager is None or current_manager[1]["netns_inode"] != os.stat("/proc/self/ns/net").st_ino)
        release_ports = tuple(port for port in NAMESPACE_RELEASE_PORTS if port != 16379)
        checks.require(all(not values for values in _listener_identities(lifecycle, release_ports).values()))
        from profiles.tls import gateway as tls_gateway

        tls_state = tls_gateway.status()
        if tls_state.get("status") == "running":
            tls_identity = _identity_value(lifecycle, int(tls_state["pid"]))
            checks.require(tls_identity["netns_inode"] != os.stat("/proc/self/ns/net").st_ino)
        else:
            checks.require(tls_state.get("status") == "stopped")
        return True
    except BaseException:
        return False


def _stop_private_redis(process, identity: dict[str, Any], lifecycle, checks: Checks) -> bool:
    from native.core.process_control import stop_group

    if process.poll() is None:
        checks.require(_identity_is_current(lifecycle, identity))
        stop_group(process, kind="p10-private-netns-redis")
    try:
        current = _identity_value(lifecycle, identity["pid"])
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        current = None
    checks.require(current is None or current != identity)
    checks.require(not _listener_identities(lifecycle, (16379,))["16379"])
    return True


def _prove_missing_offline_resource_refused(assets, lifecycle, checks: Checks, deadline: float) -> bool:
    """Exercise the real locked manifest loader against one exact private incomplete stage."""
    _remaining(deadline)
    expected_inputs = assets._expected_build_inputs()
    _remaining(deadline)
    stage, token, identity = assets._create_stage()
    refused = False
    try:
        expected_stage_name = f".p10-assets-stage-{token}"
        if stage.parent != assets.RUNTIME or stage.name != expected_stage_name or _HEX_ID.fullmatch(token) is None or not isinstance(identity, tuple) or len(identity) != 2:
            raise NamespacePreparationBlocked("the offline asset fixture is outside its unique fixed stage")
        for name in ("dist", "iconify"):
            path = stage / name
            os.mkdir(path, 0o700)
            os.chmod(path, 0o700, follow_symlinks=False)
        log_path = stage / "build.log"
        descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.flush()
            os.fsync(stream.fileno())
        manifest = assets._new_manifest(stage, expected_inputs)
        lifecycle._write_new_private(stage / "manifest.json", manifest)
        try:
            _remaining(deadline)
            assets._manifest_at(stage, expected_inputs)
        except RuntimeError as error:
            refused = str(error) == "Prepared Iconify tree differs from the fixed collection allowlist"
            if not refused:
                raise
        if not refused:
            raise NamespacePreparationBlocked("the real offline asset loader accepted a missing required resource")
        checks.require(refused)
    finally:
        assets._cleanup_stage(stage, identity)
    _remaining(deadline)
    checks.require(not stage.exists() and not stage.is_symlink())
    return True


def _validate_demo_observation(observed: dict[str, Any], checks: Checks) -> dict[str, Any]:
    checks.require(observed.get("status") == "SAFE")
    checks.require(observed.get("observation_status") == "OBSERVED")
    checks.require(observed.get("actual_db_result_reconciliation") is True)
    checks.require(observed.get("all_real_run_counts_match_database") is True)
    checks.require(observed.get("distinct_run_keys_proven_by_public_context") is True)
    checks.require(observed.get("historical_gets_left_result_acceptance_attempts_unchanged") is True)
    checks.require(observed.get("private_values_emitted") is False)
    run_ids = observed.get("run_ids")
    dataset_ids = observed.get("dataset_ids")
    checks.require(isinstance(run_ids, list) and len(run_ids) == 3 and len(set(run_ids)) == 3)
    checks.require(isinstance(dataset_ids, list) and len(dataset_ids) == 2 and len(set(dataset_ids)) == 2)
    checks.require(all(isinstance(value, str) and len(value) == 36 for value in run_ids + dataset_ids))
    checks.require(type(observed.get("assertions")) is int and observed["assertions"] > 0)
    projection = observed.get("g04_projection")
    checks.require(isinstance(projection, dict))
    expected_projection_keys = {
        "schema",
        "formal_pass",
        "profile_id",
        "browser_attempt_id",
        "run_ids",
        "dataset_ids",
        "runs",
        "datasets",
        "source_snapshot_sha256",
        "source_evidence_sha256",
        "create_run_posts",
        "repeat_query",
        "repeat_gets_read_only",
        "history_fingerprints_unchanged",
        "browser_phases",
        "screenshots",
        "source_sha256",
        "public_technical_details",
        "actor_secret_exported",
        "token_exported",
        "private_key_exported",
        "raw_business_fields_exported",
    }
    checks.require(set(projection) == expected_projection_keys)
    checks.require(
        projection.get("schema") == "P10_G04_SANITIZED_OBSERVATION_1"
        and projection.get("formal_pass") is False
        and projection.get("profile_id") == "clean"
        and isinstance(projection.get("browser_attempt_id"), str)
        and _HEX_ID.fullmatch(projection["browser_attempt_id"]) is not None
        and projection.get("run_ids") == run_ids
        and projection.get("dataset_ids") == sorted(dataset_ids)
        and projection.get("create_run_posts") == 3
        and projection.get("repeat_gets_read_only") is True
        and projection.get("history_fingerprints_unchanged") is True
        and projection.get("actor_secret_exported") is False
        and projection.get("token_exported") is False
        and projection.get("private_key_exported") is False
        and projection.get("raw_business_fields_exported") is False
    )
    projection_runs = projection.get("runs")
    checks.require(isinstance(projection_runs, list) and len(projection_runs) == 3)
    checks.require(all(isinstance(item, dict) for item in projection_runs))
    checks.require([item.get("run_id") for item in projection_runs] == run_ids)
    for item in projection_runs:
        checks.require(
            isinstance(item, dict)
            and set(item)
            == {
                "run_id",
                "dataset_id",
                "dataset_digest",
                "item_count",
                "algorithm",
                "tls_profile_id",
                "state",
                "tamper_fault_enabled",
                "counts",
                "attempt_count",
                "key_id",
                "public_key_digest",
                "config_sha256",
                "result_sha256",
                "acceptance_sha256",
                "attempt_sha256",
            }
        )
        checks.require(
            isinstance(item.get("dataset_digest"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["dataset_digest"]) is not None
            and isinstance(item.get("algorithm"), dict)
            and set(item["algorithm"]) == {"algorithm_id", "parameter_set_id", "implementation_id"}
            and isinstance(item.get("key_id"), str)
            and isinstance(item.get("public_key_digest"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["public_key_digest"]) is not None
        )
        for key in ("config_sha256", "result_sha256", "acceptance_sha256", "attempt_sha256"):
            checks.require(isinstance(item.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", item[key]) is not None)
        counts = item.get("counts")
        checks.require(
            isinstance(counts, dict) and set(counts) == {"total", "accepted", "rejected", "not_sent", "unknown", "pending"} and all(type(value) is int and value >= 0 for value in counts.values())
        )
    checks.require(
        projection_runs[0].get("algorithm", {}).get("algorithm_id") == "ecdsa"
        and projection_runs[0]["algorithm"].get("parameter_set_id") == "p256-sha256"
        and projection_runs[0].get("tls_profile_id") == "tls-classical-v1"
        and projection_runs[0].get("tamper_fault_enabled") is True
        and projection_runs[0].get("state") == "COMPLETED_WITH_REJECTIONS"
        and projection_runs[0].get("counts") == {"total": 100, "accepted": 99, "rejected": 1, "not_sent": 0, "unknown": 0, "pending": 0}
        and projection_runs[0].get("attempt_count") == 1
    )
    checks.require(
        projection_runs[1].get("algorithm", {}).get("algorithm_id") == "ecdsa"
        and projection_runs[1]["algorithm"].get("parameter_set_id") == "p256-sha256"
        and projection_runs[1].get("tls_profile_id") == "tls-classical-v1"
        and projection_runs[1].get("tamper_fault_enabled") is False
        and projection_runs[1].get("state") == "COMPLETED"
        and projection_runs[1].get("counts") == {"total": 1000, "accepted": 1000, "rejected": 0, "not_sent": 0, "unknown": 0, "pending": 0}
        and projection_runs[1].get("attempt_count") == 10
    )
    checks.require(
        projection_runs[2].get("algorithm", {}).get("algorithm_id") == "ml-dsa"
        and projection_runs[2]["algorithm"].get("parameter_set_id") == "65"
        and projection_runs[2].get("tls_profile_id") == "tls-hybrid-v1"
        and projection_runs[2].get("tamper_fault_enabled") is False
        and projection_runs[2].get("state") == "COMPLETED"
        and projection_runs[2].get("counts") == {"total": 1000, "accepted": 1000, "rejected": 0, "not_sent": 0, "unknown": 0, "pending": 0}
        and projection_runs[2].get("attempt_count") == 10
    )
    checks.require(len({item["key_id"] for item in projection_runs}) == 3)
    checks.require(len({item["public_key_digest"] for item in projection_runs}) == 3)
    projection_datasets = projection.get("datasets")
    checks.require(isinstance(projection_datasets, list) and len(projection_datasets) == 2)
    checks.require(all(isinstance(item, dict) for item in projection_datasets))
    checks.require(
        sorted(item.get("item_count") for item in projection_datasets) == [100, 1000]
        and all(
            isinstance(item, dict)
            and set(item) == {"dataset_id", "dataset_digest", "item_count", "state"}
            and item.get("state") == "FROZEN"
            and isinstance(item.get("dataset_digest"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["dataset_digest"]) is not None
            for item in projection_datasets
        )
    )
    checks.require(
        projection_runs[0].get("dataset_id") != projection_runs[1].get("dataset_id")
        and projection_runs[1].get("dataset_id") == projection_runs[2].get("dataset_id")
        and projection_runs[1].get("dataset_digest") == projection_runs[2].get("dataset_digest")
        and {item["dataset_id"] for item in projection_datasets} == {item["dataset_id"] for item in projection_runs}
        and next(item for item in projection_datasets if item["item_count"] == 100)["dataset_id"] == projection_runs[0]["dataset_id"]
        and next(item for item in projection_datasets if item["item_count"] == 1000)["dataset_id"] == projection_runs[1]["dataset_id"]
    )
    repeat = projection.get("repeat_query")
    checks.require(isinstance(repeat, dict) and set(repeat) == {"run_ids", "new_run_posts", "repeat_gets_read_only", "history_fingerprints_unchanged"})
    checks.require(
        isinstance(repeat, dict)
        and repeat.get("run_ids") == [projection_runs[1]["run_id"], projection_runs[2]["run_id"]]
        and repeat.get("new_run_posts") == 0
        and repeat.get("repeat_gets_read_only") is True
        and repeat.get("history_fingerprints_unchanged") is True
    )
    phases = projection.get("browser_phases")
    checks.require(isinstance(phases, list) and len(phases) == 2)
    checks.require(all(isinstance(item, dict) for item in phases))
    checks.require([item.get("phase") for item in phases] == ["create", "repeat-query"])
    for phase in phases:
        checks.require(
            isinstance(phase, dict)
            and set(phase) == {"phase", "assertion_count", "assertions_sha256", "request_counts_sha256", "playwright_version"}
            and type(phase.get("assertion_count")) is int
            and phase["assertion_count"] > 0
            and phase.get("playwright_version") == "1.59.1"
            and all(re.fullmatch(r"[0-9a-f]{64}", phase.get(key, "")) for key in ("assertions_sha256", "request_counts_sha256"))
        )
    screenshots = projection.get("screenshots")
    expected_screenshot_names = [
        "tamper-100-terminal.png",
        "classical-1000-terminal.png",
        "hybrid-1000-terminal.png",
        "history-classical.png",
        "history-hybrid.png",
    ]
    checks.require(isinstance(screenshots, list) and len(screenshots) == len(expected_screenshot_names))
    checks.require(all(isinstance(item, dict) for item in screenshots))
    checks.require([item.get("name") for item in screenshots] == expected_screenshot_names)
    checks.require(all(isinstance(item, dict) and set(item) == {"name", "sha256"} and re.fullmatch(r"[0-9a-f]{64}", item.get("sha256", "")) is not None for item in screenshots))
    source_hashes = projection.get("source_sha256")
    checks.require(
        isinstance(source_hashes, dict)
        and set(source_hashes) == {"offline_demo.py", "namespace.py", "browser_driver.mjs", "boundary.ts"}
        and all(re.fullmatch(r"[0-9a-f]{64}", value) is not None for value in source_hashes.values())
    )
    checks.require(all(re.fullmatch(r"[0-9a-f]{64}", projection.get(key, "")) is not None for key in ("source_snapshot_sha256", "source_evidence_sha256")))
    technical_details = projection.get("public_technical_details")
    checks.require(isinstance(technical_details, list) and len(technical_details) == 2)
    if isinstance(technical_details, list) and len(technical_details) == 2 and len(projection_runs) == 3:
        for detail, run in zip(technical_details, projection_runs[1:], strict=True):
            checks.require(
                isinstance(detail, dict)
                and set(detail)
                == {
                    "source",
                    "run_id",
                    "packet_id",
                    "request_id",
                    "tls_profile_id",
                    "tls_facts",
                    "certificate_public_facts",
                    "evidence_refs",
                    "dom_sha256",
                }
                and detail.get("source") == "visible_dashboard_DOM"
                and detail.get("run_id") == run.get("run_id")
                and detail.get("tls_profile_id") == run.get("tls_profile_id")
                and isinstance(detail.get("packet_id"), str)
                and isinstance(detail.get("request_id"), str)
                and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", detail["packet_id"]) is not None
                and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", detail["request_id"]) is not None
                and re.fullmatch(r"[0-9a-f]{64}", detail.get("dom_sha256", "")) is not None
                and _json_hash({key: value for key, value in detail.items() if key != "dom_sha256"}) == detail.get("dom_sha256")
            )
    if observed.get("g04_projection_sha256") != _json_hash(projection):
        raise NamespacePreparationBlocked("the G04 projection digest does not match its fixed sanitized contents")
    projection_sha256 = _json_hash(projection)
    return {
        "run_ids": run_ids,
        "dataset_ids": dataset_ids,
        "demo_assertions": observed["assertions"],
        "all_real_run_counts_match_database": True,
        "distinct_run_keys_proven_by_public_context": True,
        "historical_gets_left_result_acceptance_attempts_unchanged": True,
        "g04_projection": projection,
        "g04_projection_sha256": projection_sha256,
    }


def _child() -> int:
    gateway, lifecycle = _runtime_modules()
    from deploy.phase1 import assets, manager

    checks = Checks()
    parent_netns = int(os.environ.get(ENV_PARENT_NETNS, "-1"))
    parent_pid = int(os.environ.get(ENV_PARENT_PID, "-1"))
    attempt_id = os.environ.get(ENV_ATTEMPT_ID, "")
    deadline = float(os.environ.get(ENV_RAW_DEADLINE, "0"))
    attempt = Path(os.environ.get(ENV_ATTEMPT, ""))
    control = _control_root(gateway)
    expected_parent = _bind_parent_from_marker(lifecycle, control / CONTROL_LOCK_NAME, parent_pid, parent_netns)
    checks.require(os.getppid() == parent_pid and _HEX_ID.fullmatch(attempt_id) is not None)
    checks.require(os.environ.get(ENV_MODE) == "child-v1")
    checks.require(expected_parent["uid"] == os.getuid() == 1000)
    checks.require(expected_parent["netns_inode"] == parent_netns)
    checks.require(math.isfinite(deadline) and deadline > _raw_now())
    checks.require(attempt.parent == control and attempt.name == f"namespace-{attempt_id}")
    _private_directory(attempt, parent=control)
    marker = _strict_object(_private_file(control / CONTROL_LOCK_NAME, maximum=4096), maximum=4096)
    checks.require(
        marker.get("project_id") == PROJECT_ID and marker.get("attempt_id") == attempt_id and marker.get("owner_identity") == expected_parent and marker.get("parent_netns_inode") == parent_netns
    )
    checks.require(not any(key in os.environ for key in _PROXY_KEYS))

    namespace_inode: int | None = None
    external_errno: int | None = None
    redis_process = None
    redis_identity: dict[str, Any] | None = None
    redis_sha256: str | None = None
    redis_ping_ok = False
    manager_identity: dict[str, Any] | None = None
    manager_start_called = False
    manager_started = False
    manager_stopped = False
    redis_stopped = False
    demo_summary: dict[str, Any] = {}
    error_type: str | None = None
    failure_diagnostic: dict[str, Any] | None = None
    final_status = "BLOCKED"
    cleanup_complete = False
    report_path = attempt / "result.json"

    def terminate_with_cleanup(signum: int, _frame: Any) -> None:
        raise NamespacePreparationBlocked(f"the fixed namespace child received signal {signum}")

    signal.signal(signal.SIGTERM, terminate_with_cleanup)
    signal.signal(signal.SIGINT, terminate_with_cleanup)
    try:
        checks.require(os.getuid() == os.geteuid() == 1000)
        link_setup = subprocess.run(
            [str(IP), "link", "set", "dev", "lo", "up"],
            cwd=gateway.ROOT,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=True,
        )
        del link_setup
        namespace_inode, external_errno = _prove_namespace(parent_netns, checks)

        checks.require(not manager.MARKER.exists() and not manager.SOCKET.exists())
        redis_process, redis_identity, redis_sha256, redis_ping_ok = _start_private_redis(attempt, gateway.ROOT, gateway.RUNTIME, checks)
        manager_start_called = True
        start = manager.start("clean", deadline=deadline)
        manager_owner = manager._read_manager_owner()
        checks.require(manager_owner.get("profile_id") == "clean")
        manager_identity = _identity_value(lifecycle, int(manager_owner["owner_identity"]["pid"]))
        checks.require(_manager_profile_clean(manager, lifecycle, manager_identity))
        checks.require(start.get("status") == "running" and start.get("profile_id") == "clean")
        checks.require(start.get("api") == "running" and start.get("tls") == "running")
        clean_config = assets.instance_config("clean")
        api_state = manager.Api().status(clean_config)
        checks.require(api_state.get("status") == "running" and isinstance(api_state.get("identity"), dict))
        lifecycle.validate_p07_api_record(api_state["identity"], clean_config)
        tls_state = lifecycle.require_owned_tls_ports(manager.Gateway(), clean_config)
        checks.require(tuple(tls_state.get("ports", ())) == (20443, 21443))
        manager_started = True

        # No health-check is allowed before this call: the actual offline demo
        # itself requires its isolated actor to begin with zero Runs/Datasets.
        observed = manager.request("demo", deadline=deadline)
        demo_summary = _validate_demo_observation(observed, checks)
        checks.require(observed.get("profile_id") == "clean")
        final_status = "OBSERVED"
    except BaseException as error:
        error_type = type(error).__name__
        from .gates import _exception_diagnostic

        failure_diagnostic = _exception_diagnostic(error, gateway.ROOT)
    finally:
        current_manager = None
        try:
            current_manager = _current_namespace_manager(manager, lifecycle)
        except BaseException as error:
            if error_type is None:
                error_type = type(error).__name__
        current_manager_is_child = current_manager is not None and current_manager[1]["netns_inode"] == os.stat("/proc/self/ns/net").st_ino
        if manager_started or (manager_start_called and current_manager_is_child):
            try:
                if manager_identity is None:
                    if current_manager is None or current_manager[0] != "clean":
                        raise NamespacePreparationBlocked("the current namespace manager is not this clean profile")
                    manager_identity = current_manager[1]
                checks.require(_manager_profile_clean(manager, lifecycle, manager_identity))
                stop_reply = manager.request("stop-demo", deadline=deadline)
                checks.require(stop_reply.get("status") == "stopped")
                checks.require(not manager.MARKER.exists() and not manager.SOCKET.exists())
                checks.require(_wait_identity_exit(lifecycle, manager_identity, CHILD_MANAGER_EXIT_SECONDS, direct_child=True))
                manager_stopped = _clean_services_absent(manager, assets, lifecycle, checks)
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__
                manager_stopped = False
        else:
            # A manager marker in the host namespace is not a namespace child
            # and must never be signalled here. Verify only this namespace's
            # ports and clean-profile owner sidecars before reaping Redis.
            manager_stopped = _clean_services_absent(manager, assets, lifecycle, checks)

        missing_resource_refused = False
        if manager_stopped and demo_summary:
            try:
                missing_resource_refused = _prove_missing_offline_resource_refused(assets, lifecycle, checks, deadline)
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__
        demo_summary["missing_resource_refused"] = missing_resource_refused

        if manager_stopped and redis_process is not None and redis_identity is not None:
            try:
                redis_stopped = _stop_private_redis(redis_process, redis_identity, lifecycle, checks)
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__
                redis_stopped = False
        elif redis_process is None:
            redis_stopped = not _listener_identities(lifecycle, (16379,))["16379"]

        cleanup_complete = manager_stopped and redis_stopped
        if not cleanup_complete or not missing_resource_refused:
            final_status = "BLOCKED"
        report = {
            "schema_version": "1.0.0",
            "project_id": PROJECT_ID,
            "attempt_id": attempt_id,
            "status": final_status if cleanup_complete else "BLOCKED",
            "observations_only": True,
            "formal_p10_pass": False,
            "assertions": checks.count,
            "cleanup_complete": cleanup_complete,
            "parent_netns_inode": parent_netns,
            "child_netns_inode": namespace_inode,
            "external_tcp_443_errno": external_errno,
            "loopback_tcp_echo": namespace_inode is not None,
            "redis_sha256": redis_sha256,
            "redis_authenticated_ping": redis_ping_ok,
            "clean_profile_id": "clean",
            "manager_identity_sha256": _json_hash(manager_identity) if manager_identity else None,
            "redis_identity_sha256": _json_hash(redis_identity) if redis_identity else None,
            "demo": demo_summary,
            "error_type": error_type,
            "failure_diagnostic": failure_diagnostic,
        }
        try:
            _write_report_once(report_path, report)
        except BaseException:
            cleanup_complete = False
            final_status = "BLOCKED"
    return 0 if final_status == "OBSERVED" and cleanup_complete else 1


def _read_child_report(path: Path, attempt: Path, control: Path) -> dict[str, Any]:
    if path != attempt / "result.json" or attempt.parent != control:
        raise NamespacePreparationBlocked("the child report path differs from the fixed attempt")
    value = _strict_object(_private_file(path, maximum=65536), maximum=65536)
    expected_keys = {
        "schema_version",
        "project_id",
        "attempt_id",
        "status",
        "observations_only",
        "formal_p10_pass",
        "assertions",
        "cleanup_complete",
        "parent_netns_inode",
        "child_netns_inode",
        "external_tcp_443_errno",
        "loopback_tcp_echo",
        "redis_sha256",
        "redis_authenticated_ping",
        "clean_profile_id",
        "manager_identity_sha256",
        "redis_identity_sha256",
        "demo",
        "error_type",
        "failure_diagnostic",
    }
    if set(value) != expected_keys:
        raise NamespacePreparationBlocked("the child report member set is not the fixed contract")
    return value


def _restore_main(manager, lifecycle, baseline, checks: Checks, deadline: float) -> dict[str, Any]:
    from deploy.phase1 import assets

    started = manager.start("main", deadline=deadline)
    owner = manager._read_manager_owner()
    status = manager.request("status", deadline=deadline)
    checks.require(started.get("profile_id") == "main" and started.get("status") == "running")
    checks.require(owner.get("profile_id") == "main")
    checks.require(status.get("profile_id") == "main" and status.get("status") == "running")
    checks.require(status.get("api") == "running" and status.get("tls") == "running")
    config = assets.instance_config("main")
    api_state = manager.Api().status(config)
    checks.require(api_state.get("status") == "running" and isinstance(api_state.get("identity"), dict))
    lifecycle.validate_p07_api_record(api_state["identity"], config)
    tls_state = lifecycle.require_owned_tls_ports(manager.Gateway(), config)
    checks.require(tuple(tls_state.get("ports", ())) == (20443, 21443))
    _verify_baseline(lifecycle, baseline, checks)
    return {"profile_id": "main", "manager_restored": True}


def _parent() -> tuple[int, dict[str, Any]]:
    gateway, lifecycle = _runtime_modules()
    from deploy.phase1 import assets, manager

    checks = Checks()
    started_at = _raw_now()
    deadline = started_at + CASE_DEADLINE_SECONDS
    checks.require(math.isfinite(started_at) and math.isfinite(deadline) and deadline > started_at and deadline == started_at + CASE_DEADLINE_SECONDS)
    if os.getuid() != os.geteuid() or os.getuid() != 1000:
        raise NamespacePreparationBlocked("the namespace demonstration requires its frozen UID 1000")
    if Path.cwd().resolve(strict=True) != gateway.ROOT.resolve(strict=True):
        raise NamespacePreparationBlocked("the namespace parent must run from the bound repository root")
    if not UNSHARE.is_file() or UNSHARE.is_symlink() or not os.access(UNSHARE, os.X_OK):
        raise NamespacePreparationBlocked("the fixed unshare executable is unavailable")
    control = _control_root(gateway)
    attempt_id = uuid4().hex
    marker, marker_payload = _acquire_control_marker(control, lifecycle, attempt_id)
    attempt: Path | None = None
    child_log = None
    main_stopped = False
    child_cleanup_proven = False
    primary_success = False
    restored = False
    marker_released = False
    baseline: dict[str, list[dict[str, Any]]] | None = None
    report: dict[str, Any] | None = None
    child: subprocess.Popen | None = None
    child_identity: dict[str, Any] | None = None
    error_type: str | None = None
    try:
        owner = manager._read_manager_owner()
        checks.require(owner.get("profile_id") == "main")
        status = manager.request("status", deadline=deadline)
        checks.require(status.get("status") == "running" and status.get("profile_id") == "main")
        checks.require(status.get("api") == "running" and status.get("tls") == "running")
        checks.require(status.get("owner_pid") == owner["owner_identity"]["pid"])
        main_config = assets.instance_config("main")
        api_state = manager.Api().status(main_config)
        checks.require(api_state.get("status") == "running" and isinstance(api_state.get("identity"), dict))
        lifecycle.validate_p07_api_record(api_state["identity"], main_config)
        tls_state = lifecycle.require_owned_tls_ports(manager.Gateway(), main_config)
        checks.require(tuple(tls_state.get("ports", ())) == (20443, 21443))
        baseline = _stable_baseline(lifecycle, checks)
        parent_netns = os.stat("/proc/self/ns/net").st_ino
        attempt = _private_attempt(control, attempt_id)
        child_log = attempt / "child.log"

        old_owner = _identity_value(lifecycle, int(owner["owner_identity"]["pid"]))
        checks.require({key: old_owner[key] for key in owner["owner_identity"]} == owner["owner_identity"])
        stopped = manager.request("stop-demo", deadline=deadline)
        checks.require(stopped.get("status") == "stopped")
        main_stopped = not manager.MARKER.exists() and not manager.SOCKET.exists()
        checks.require(main_stopped)
        checks.require(_wait_identity_exit(lifecycle, old_owner, PARENT_MANAGER_EXIT_SECONDS))
        main_owners = (
            lifecycle._owner_path(main_config, "static-ui"),
            lifecycle._owner_path(main_config, "serial-worker"),
            main_config.service_root / "api.owner.json",
            main_config.application_root / "process.json",
            main_config.runs_root / "active-worker.json",
        )
        checks.require(all(not path.exists() and not path.is_symlink() for path in main_owners))
        main_ports = tuple(port for port in NAMESPACE_RELEASE_PORTS if port != 16379)
        checks.require(all(not values for values in _listener_identities(lifecycle, main_ports).values()))
        _verify_baseline(lifecycle, baseline, checks)

        _require_parent_owner(lifecycle, marker, marker_payload)
        environment = _child_environment(gateway.ROOT, parent_netns, os.getpid(), attempt, attempt_id, deadline)
        log_descriptor = os.open(child_log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(log_descriptor, "ab") as output:
            child = subprocess.Popen(
                [
                    str(UNSHARE),
                    "--keep-caps",
                    "--user",
                    "--map-current-user",
                    "--net",
                    "--",
                    str(gateway.RUNTIME.parent / "framework/venv/bin/python"),
                    "-B",
                    "-m",
                    "deploy.phase1.namespace",
                    "__child",
                ],
                cwd=gateway.ROOT,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
        child_identity = _wait_namespace_launcher(lifecycle, child.pid, gateway.ROOT, parent_netns, 10)
        try:
            child_wait = min(CHILD_WAIT_LIMIT_SECONDS, _remaining(deadline) - CHILD_TERM_GRACE_SECONDS)
            checks.require(child_wait > 0)
            return_code = child.wait(timeout=child_wait)
        except subprocess.TimeoutExpired:
            # Signal only this just-created launcher by pidfd after comparing
            # every current /proc identity field.  Its handler runs finally;
            # never signal the manager, Redis, a process group, or host service.
            if child_identity is not None and _identity_is_current(lifecycle, child_identity):
                if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
                    raise NamespacePreparationBlocked("bounded child cleanup requires exact pidfd signaling")
                pidfd = os.pidfd_open(child.pid, 0)
                try:
                    checks.require(_identity_is_current(lifecycle, child_identity))
                    signal.pidfd_send_signal(pidfd, signal.SIGTERM)
                finally:
                    os.close(pidfd)
                try:
                    child.wait(timeout=min(CHILD_TERM_GRACE_SECONDS, _remaining(deadline)))
                except subprocess.TimeoutExpired:
                    raise NamespacePreparationBlocked("the isolated child did not finish its owned cleanup") from None
            return_code = child.returncode

        _require_parent_owner(lifecycle, marker, marker_payload)
        report = _read_child_report(attempt / "result.json", attempt, control)
        checks.require(report.get("project_id") == PROJECT_ID and report.get("attempt_id") == attempt_id)
        checks.require(report.get("parent_netns_inode") == parent_netns)
        checks.require(report.get("child_netns_inode") != parent_netns)
        checks.require(report.get("external_tcp_443_errno") == errno.ENETUNREACH)
        checks.require(report.get("loopback_tcp_echo") is True)
        checks.require(report.get("redis_sha256") == _locked_redis_binary(gateway.ROOT, gateway.RUNTIME)[1])
        checks.require(report.get("redis_authenticated_ping") is True and report.get("clean_profile_id") == "clean")
        checks.require(report.get("status") == "OBSERVED" and report.get("formal_p10_pass") is False)
        checks.require(report.get("observations_only") is True and report.get("cleanup_complete") is True)
        checks.require(type(report.get("assertions")) is int and report["assertions"] > 0)
        demo = report.get("demo")
        checks.require(isinstance(demo, dict))
        projection = demo.get("g04_projection")
        checks.require(isinstance(projection, dict))
        checks.require(projection.get("schema") == "P10_G04_SANITIZED_OBSERVATION_1" and projection.get("formal_pass") is False and demo.get("g04_projection_sha256") == _json_hash(projection))
        checks.require(len(demo.get("run_ids", [])) == 3 and len(set(demo.get("run_ids", []))) == 3)
        checks.require(len(demo.get("dataset_ids", [])) == 2 and len(set(demo.get("dataset_ids", []))) == 2)
        checks.require(demo.get("all_real_run_counts_match_database") is True)
        checks.require(demo.get("distinct_run_keys_proven_by_public_context") is True)
        checks.require(demo.get("historical_gets_left_result_acceptance_attempts_unchanged") is True)
        checks.require(demo.get("missing_resource_refused") is True)
        checks.require(return_code == 0)
        child_cleanup_proven = True
        _verify_baseline(lifecycle, baseline, checks)
        _remove_owned_attempt(attempt, control)
        attempt = None
        primary_success = True
    except BaseException as error:
        error_type = type(error).__name__
        if not manager.MARKER.exists() and not manager.SOCKET.exists():
            main_stopped = True
        if attempt is not None and child is not None and child.poll() is not None:
            try:
                report = _read_child_report(attempt / "result.json", attempt, control)
                child_cleanup_proven = report.get("cleanup_complete") is True
            except BaseException:
                child_cleanup_proven = False
    finally:
        if main_stopped and child is None:
            # A failed Popen did not create a namespace child; there can be no
            # clean-profile manager or Redis process from this attempt.
            child_cleanup_proven = True
        # Host services are restored only after the child proved its clean
        # manager and private Redis have exited and all baseline identities
        # are still unchanged. An uncertain namespace deliberately blocks
        # restoration rather than risking simultaneous P10 owners.
        if main_stopped and child_cleanup_proven and baseline is not None:
            try:
                _restore_main(manager, lifecycle, baseline, checks, deadline)
                restored = True
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__
        if attempt is not None and child_cleanup_proven and primary_success:
            try:
                _remove_owned_attempt(attempt, control)
                attempt = None
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__
        if not main_stopped or restored:
            try:
                _require_parent_owner(lifecycle, marker, marker_payload)
                _release_control_marker(marker, marker_payload)
                marker_released = True
            except BaseException as error:
                if error_type is None:
                    error_type = type(error).__name__

    if not restored or not primary_success or not marker_released:
        raise NamespacePreparationBlocked("main profile restoration was withheld or failed; inspect private lifecycle owners")
    if not isinstance(report, dict) or not isinstance(report.get("demo"), dict):
        raise NamespacePreparationBlocked("the isolated child report lacks its fixed demo observation")
    final_projection = report["demo"].get("g04_projection")
    final_projection_sha256 = report["demo"].get("g04_projection_sha256")
    if not isinstance(final_projection, dict) or final_projection_sha256 != _json_hash(final_projection):
        raise NamespacePreparationBlocked("the isolated child report lacks its bound G04 projection")
    safe_result = {
        "status": "OBSERVED",
        "formal_p10_pass": False,
        "observations_only": True,
        "assertions": checks.count,
        "project_id": PROJECT_ID,
        "child_report": report,
        "g04_projection": final_projection,
        "g04_projection_sha256": final_projection_sha256,
        "parent_preserved_listener_identity_sha256": _json_hash(baseline),
        "main_restored": restored,
        "private_values_emitted": False,
        "error_type": error_type,
    }
    return 0, safe_result


def run_offline_demo() -> dict[str, Any]:
    """Run the fixed isolated demonstration and return observations, never PASS."""
    code, result = _parent()
    if code != 0:
        raise NamespacePreparationBlocked("the fixed isolated namespace demonstration did not complete")
    if result.get("status") != "OBSERVED" or result.get("formal_p10_pass") is not False:
        raise NamespacePreparationBlocked("the namespace adapter returned an invalid observation contract")
    return result


def main() -> int:
    arguments = sys.argv[1:]
    try:
        if arguments == ["__child"]:
            return _child()
        if arguments:
            raise NamespacePreparationBlocked("the fixed namespace entry accepts no caller-selected arguments")
        code, result = _parent()
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return code
    except BaseException as error:
        # Do not print exception text: a failing adapter/library must not turn
        # credentials or private paths into the manager's public action reply.
        from .gates import _exception_diagnostic

        print(
            json.dumps(
                {"status": "BLOCKED", "formal_p10_pass": False, "error_type": type(error).__name__, "diagnostic": _exception_diagnostic(error, _runtime_modules()[0].ROOT)}, separators=(",", ":")
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
