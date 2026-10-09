"""PREPARATION ONLY: inspect/retire the exact stale native task set.

Not wired into deploy/phase1 or Just. ``inspect`` writes a private inventory;
``retire <inventory-uuid>`` moves the inventoried task directories to a private
same-filesystem sibling archive. It does not delete bytes, signal processes,
start/stop services, touch a database, or produce acceptance evidence.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from native.core.launcher import PRIVATE_ROOT

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
DATA_ROOT = PRIVATE_ROOT.parent
RUNTIME_ROOT = DATA_ROOT / "tls-payments"
CONTROL_ROOT = RUNTIME_ROOT / "p10-control"
DEPLOYMENT_LOCK = CONTROL_ROOT / "deployment.lock"
ACTIVE_PROFILE = RUNTIME_ROOT / "p10-active-profile.json"
MANAGER_SOCKET = CONTROL_ROOT / "ipc.sock"
ARCHIVE_ROOT = DATA_ROOT / "p10-recovery-private"
PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
MAX_JSON_BYTES = 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
TASK_DIR_RE = re.compile(r"task-[0-9a-f]{32}\Z")
TASK_FILE_RE = re.compile(r"task-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.json\Z")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")

# Exact 15-name authorization from the stopped manager's sanitized inventory.
APPROVED_TASK_DIRS = frozenset(
    {
        "task-085568574cde4e37a462497fab1c4d3b",
        "task-3f273db2ce45417ab96fe2503cc4d408",
        "task-58448a2c08f741b594fe312096433868",
        "task-5b8b42db11254c39bd9de7b8f411106e",
        "task-6571fcf77e584ab1aafd7bbd93e60951",
        "task-6e44b9b75d1f4d2aa203b7ac3cfc99cc",
        "task-7027dca1e21c4eb8be760061477c9a98",
        "task-7e3adf2006414bf69a5b70e6edd79c3d",
        "task-885d750a5d57494abf332ce21d290d32",
        "task-8ece593ef4174961940502bc0c03ee03",
        "task-9ed745edd7c84ee69833cfa3643333b6",
        "task-aed657cbb42a438589f4cc06d98594ae",
        "task-bf269699b1c74aebac32a7ebe4de1e5a",
        "task-daafa0860b45479cb1b2e7e3a05b234d",
        "task-e966bc8325a0480db78e8879643bc522",
    }
)


class RecoveryBlocked(RuntimeError):
    """Fixed fail-closed refusal; never carries private file contents."""


def _strict_json(raw: bytes, label: str) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise RecoveryBlocked(f"{label} contains duplicate JSON members")
            value[key] = item
        return value

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(RecoveryBlocked(f"{label} contains a non-finite value")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RecoveryBlocked(f"{label} is not strict UTF-8 JSON") from error


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _directory_identity(path: Path, *, parent: Path | None = None) -> dict[str, int]:
    try:
        info = path.lstat()
    except OSError as error:
        raise RecoveryBlocked("a fixed private directory is unavailable") from error
    if (
        stat.S_ISLNK(info.st_mode)
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != PRIVATE_DIR_MODE
        or path.resolve(strict=True) != path
        or (parent is not None and path.parent != parent)
    ):
        raise RecoveryBlocked("a fixed private directory has unsafe type, owner, mode, or location")
    # Directory ctime can change on a same-filesystem rename; dev/inode and
    # stable ownership/mode prove its identity across archive retirement.
    return {"device": info.st_dev, "inode": info.st_ino, "uid": info.st_uid, "mode": stat.S_IMODE(info.st_mode)}


def _file_snapshot(path: Path, *, parent: Path, maximum: int) -> dict[str, Any]:
    try:
        before = path.lstat()
    except OSError as error:
        raise RecoveryBlocked("a native task file is unavailable") from error
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or before.st_nlink != 1
        or stat.S_IMODE(before.st_mode) != PRIVATE_FILE_MODE
        or before.st_size > maximum
        or path.parent != parent
        or path.resolve(strict=True) != path
    ):
        raise RecoveryBlocked("a native task file has unsafe type, owner, mode, link count, size, or location")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    digest = hashlib.sha256()
    total = 0
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            opened = os.fstat(stream.fileno())
            initial = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != initial:
                raise RecoveryBlocked("a native task file changed while opening")
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                if total > maximum:
                    raise RecoveryBlocked("a native task file exceeded its fixed size bound")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        current = path.lstat()
    except RecoveryBlocked:
        raise
    except OSError as error:
        raise RecoveryBlocked("a native task file could not be read safely") from error
    identity_after = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
    if identity_after != initial or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != initial or total != before.st_size:
        raise RecoveryBlocked("a native task file changed during hashing")
    if after.st_uid != os.getuid() or after.st_nlink != 1 or stat.S_IMODE(after.st_mode) != PRIVATE_FILE_MODE or not stat.S_ISREG(after.st_mode):
        raise RecoveryBlocked("a native task file changed private metadata during hashing")
    return {
        "device": after.st_dev,
        "inode": after.st_ino,
        "uid": after.st_uid,
        "mode": stat.S_IMODE(after.st_mode),
        "nlink": after.st_nlink,
        "size": after.st_size,
        "mtime_ns": after.st_mtime_ns,
        "sha256": digest.hexdigest(),
    }


def _read_json_file(path: Path, *, parent: Path, maximum: int, label: str) -> tuple[Any, dict[str, Any]]:
    metadata = _file_snapshot(path, parent=parent, maximum=maximum)
    # Re-open only after the metadata/hash pass and verify that the strict-JSON
    # parse observes the same regular single-link file identity.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
                metadata["device"], metadata["inode"], metadata["size"], metadata["mtime_ns"]
            ):
                raise RecoveryBlocked(f"{label} changed before strict JSON parsing")
            raw = stream.read(maximum + 1)
    except RecoveryBlocked:
        raise
    except OSError as error:
        raise RecoveryBlocked(f"{label} could not be read safely") from error
    if len(raw) != metadata["size"] or hashlib.sha256(raw).hexdigest() != metadata["sha256"]:
        raise RecoveryBlocked(f"{label} changed between hashing and parsing")
    return _strict_json(raw, label), metadata


def _task_summary(path: Path, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    directory = _directory_identity(path)
    try:
        with os.scandir(path) as entries:
            names = sorted(entry.name for entry in entries)
    except OSError as error:
        raise RecoveryBlocked("a native task directory cannot be enumerated") from error
    if any("/" in item or "\\" in item for item in names) or len(names) != len(set(names)):
        raise RecoveryBlocked("a native task directory contains an invalid entry name")
    for child_name in names:
        child = path / child_name
        try:
            info = child.lstat()
        except OSError as error:
            raise RecoveryBlocked("a native task entry changed while listing") from error
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise RecoveryBlocked("native task trees may contain only direct regular files")
        if info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE:
            raise RecoveryBlocked("a native task file has unsafe owner, mode, or link count")

    task_names = [item for item in names if TASK_FILE_RE.fullmatch(item)]
    if len(task_names) != 1 or "result.json" not in names:
        raise RecoveryBlocked("each approved workspace must contain one task UUID file and result.json")
    task_name = task_names[0]
    task, task_meta = _read_json_file(path / task_name, parent=path, maximum=MAX_JSON_BYTES, label="native task")
    result, result_meta = _read_json_file(path / "result.json", parent=path, maximum=MAX_JSON_BYTES, label="native result")
    match = TASK_FILE_RE.fullmatch(task_name)
    assert match is not None
    if not isinstance(task, dict) or not isinstance(result, dict):
        raise RecoveryBlocked("native task and result JSON roots must be objects")
    task_id = task.get("task_id")
    try:
        canonical_task_id = str(UUID(task_id))
    except (ValueError, TypeError, AttributeError) as error:
        raise RecoveryBlocked("native task task_id is not a UUID") from error
    if canonical_task_id != task_id or task_id != match.group(1):
        raise RecoveryBlocked("native task UUID does not match its task filename")
    # The workspace UUID is generated independently from task_id by launcher;
    # require only the fixed task-* directory grammar and approved directory list.
    if result.get("task_id") != task_id:
        raise RecoveryBlocked("native result task_id does not match its task file")
    output_refs = task.get("output_refs")
    if not isinstance(output_refs, list) or any(not isinstance(ref, str) or not REF_RE.fullmatch(ref) for ref in output_refs):
        raise RecoveryBlocked("native task output_refs are not safe controlled filenames")
    if (
        len(output_refs) != len(set(output_refs))
        or any(ref not in names for ref in output_refs)
        or any(ref in {task_name, "result.json", "stdout.log", "stderr.log"} or ref.startswith("task-") for ref in output_refs)
    ):
        raise RecoveryBlocked("native task output_refs do not match present output files")

    files: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for child_name in names:
        maximum = MAX_JSON_BYTES if child_name in {task_name, "result.json"} else MAX_FILE_BYTES
        metadata = task_meta if child_name == task_name else result_meta if child_name == "result.json" else _file_snapshot(path / child_name, parent=path, maximum=maximum)
        files[child_name] = metadata
        total_bytes += metadata["size"]
    if total_bytes > MAX_TOTAL_BYTES:
        raise RecoveryBlocked("a native workspace exceeds the fixed total-size bound")
    operation = task.get("operation")
    triple = {key: task.get(key) for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    if not isinstance(operation, str) or any(not isinstance(value, str) for value in triple.values()):
        raise RecoveryBlocked("native task summary fields are malformed")
    summary = {
        "task_id": task_id,
        "operation": operation,
        **triple,
        "result_status": result.get("status"),
        "result_exit_code": result.get("exit_code"),
        "output_ref_count": len(output_refs),
    }
    return summary, {
        "name": name,
        "directory": directory,
        "task": summary,
        "files": files,
        "file_count": len(files),
        "total_bytes": total_bytes,
    }


def _workspace_names(root: Path) -> set[str]:
    try:
        with os.scandir(root) as entries:
            names = {entry.name for entry in entries if entry.name.startswith("task-")}
    except OSError as error:
        raise RecoveryBlocked("a fixed native/archive root cannot be enumerated") from error
    if names - APPROVED_TASK_DIRS:
        raise RecoveryBlocked("an unexpected task-* directory exists outside the explicit 15-name allowlist")
    return names


def _scan_source() -> dict[str, Any]:
    root_identity = _directory_identity(PRIVATE_ROOT, parent=DATA_ROOT)
    names = _workspace_names(PRIVATE_ROOT)
    if names != APPROVED_TASK_DIRS or len(names) != 15:
        raise RecoveryBlocked("native root differs from the exact 15-directory authorization")
    workspaces = [_task_summary(PRIVATE_ROOT / name, name)[1] for name in sorted(names)]
    return {
        "schema": "P10_NATIVE_RECOVERY_INVENTORY_1",
        "project_id": PROJECT_ID,
        "root_identity": root_identity,
        "task_directory_count": len(workspaces),
        "workspaces": workspaces,
    }


def _fixed_absent(path: Path) -> None:
    if path.exists() or path.is_symlink():
        raise RecoveryBlocked("a fixed P10/P07 owner or active-worker record remains")


def _check_stopped_and_lock(stack: ExitStack) -> list[Path]:
    if os.name != "posix" or Path.cwd().resolve(strict=True) != REPO.resolve(strict=True):
        raise RecoveryBlocked("recovery requires the fixed WSL repository cwd")
    if PRIVATE_ROOT != DATA_ROOT / "native" or PRIVATE_ROOT.resolve(strict=True) != PRIVATE_ROOT:
        raise RecoveryBlocked("launcher PRIVATE_ROOT differs from the frozen canonical sibling")
    _directory_identity(DATA_ROOT)
    _directory_identity(RUNTIME_ROOT, parent=DATA_ROOT)
    _directory_identity(CONTROL_ROOT, parent=RUNTIME_ROOT)

    # Serialize against any new P10 manager for the entire inspect/retire pass.
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        lock_fd = os.open(DEPLOYMENT_LOCK, flags, PRIVATE_FILE_MODE)
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE:
            os.close(lock_fd)
            raise RecoveryBlocked("the P10 deployment lock has unsafe metadata")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        raise RecoveryBlocked("a P10 manager still holds the deployment lock") from error
    except RecoveryBlocked:
        raise
    except OSError as error:
        raise RecoveryBlocked("the fixed P10 deployment lock cannot be held") from error
    stack.callback(os.close, lock_fd)
    stack.callback(fcntl.flock, lock_fd, fcntl.LOCK_UN)
    _fixed_absent(ACTIVE_PROFILE)
    _fixed_absent(MANAGER_SOCKET)

    owner_paths = [
        RUNTIME_ROOT / "application" / "process.json",
        RUNTIME_ROOT / "application" / "p07-bank-startup-recovery.json",
        RUNTIME_ROOT / "application-p10-main" / "process.json",
        RUNTIME_ROOT / "application-p10-clean" / "process.json",
    ]
    for profile in ("main", "clean"):
        service = RUNTIME_ROOT / f"p10-{profile}" / "services"
        owner_paths.extend(service / name for name in ("api.owner.json", "serial-worker.owner.json", "static-ui.owner.json"))
    for path in owner_paths:
        _fixed_absent(path)

    worker_lock_paths = [
        RUNTIME_ROOT / "runs" / "worker.lock",
        RUNTIME_ROOT / "runs-p10-main" / "worker.lock",
        RUNTIME_ROOT / "runs-p10-clean" / "worker.lock",
    ]
    run_roots = [path.parent for path in worker_lock_paths]
    for runs_root in run_roots:
        _fixed_absent(runs_root / "active-worker.json")
    for path in worker_lock_paths:
        if not path.exists() and not path.is_symlink():
            continue
        try:
            before = path.lstat()
            if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != PRIVATE_FILE_MODE:
                raise RecoveryBlocked("a fixed worker lock has unsafe metadata")
            descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
            opened = os.fstat(descriptor)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                os.close(descriptor)
                raise RecoveryBlocked("a fixed worker lock changed while opening")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                os.close(descriptor)
                raise RecoveryBlocked("a P07/P10 worker still holds its lease") from error
            stack.callback(os.close, descriptor)
            stack.callback(fcntl.flock, descriptor, fcntl.LOCK_UN)
        except RecoveryBlocked:
            raise
        except OSError as error:
            raise RecoveryBlocked("a fixed worker lock cannot be verified") from error

    _require_api_workers_stopped()
    return worker_lock_paths


def _require_api_workers_stopped() -> None:
    fragments = (
        (b"deploy.phase1.entrypoint:app", b"20999"),
        (b"worker.pqc.entrypoint:app", b"20999"),
        (b"deploy.phase1.worker",),
        (b"worker.pqc.engine",),
    )
    try:
        processes = tuple(Path("/proc").iterdir())
    except OSError as error:
        raise RecoveryBlocked("the fixed Linux process table cannot be inspected") from error
    for proc in processes:
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            argv = tuple(part for part in (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0") if part)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as error:
            raise RecoveryBlocked("a same-owner process command line cannot be checked") from error
        if any(all(fragment in argv for fragment in required) for required in fragments):
            raise RecoveryBlocked("a fixed P10/P07 API or worker process is still live")


def _proc_references(worker_lock_paths: list[Path]) -> None:
    current_cwd = Path.cwd().resolve(strict=True)
    if current_cwd == PRIVATE_ROOT or PRIVATE_ROOT in current_cwd.parents:
        raise RecoveryBlocked("the recovery process itself is inside PRIVATE_ROOT")
    boundaries = [PRIVATE_ROOT, *worker_lock_paths]

    def matches(raw: str) -> bool:
        if raw.endswith(" (deleted)"):
            raw = raw[: -len(" (deleted)")]
        candidate = Path(raw)
        if not candidate.is_absolute():
            return False
        for boundary in boundaries:
            try:
                candidate.relative_to(boundary)
                return True
            except ValueError:
                pass
        return False

    try:
        processes = tuple(Path("/proc").iterdir())
    except OSError as error:
        raise RecoveryBlocked("the Linux process table cannot be enumerated") from error
    for proc in processes:
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            before_stat = (proc / "stat").read_text(encoding="ascii")
            before_fields = before_stat[before_stat.rfind(")") + 2 :].split()
            uid = proc.stat().st_uid
            if uid != os.getuid():
                continue
            if len(before_fields) < 20:
                raise RecoveryBlocked("a same-owner process identity is malformed")
            start_time = before_fields[19]
            references = [os.readlink(proc / "cwd")]
            try:
                with os.scandir(proc / "fd") as descriptors:
                    for descriptor in descriptors:
                        try:
                            references.append(os.readlink(descriptor.path))
                        except (FileNotFoundError, ProcessLookupError):
                            continue
            except (FileNotFoundError, ProcessLookupError):
                continue
            with (proc / "maps").open("r", encoding="utf-8", errors="strict") as maps:
                for line in maps:
                    fields = line.rstrip("\n").split()
                    if len(fields) >= 6 and fields[-1].startswith("/"):
                        references.append(fields[-1].replace("\\040", " "))
            after_stat = (proc / "stat").read_text(encoding="ascii")
            after_fields = after_stat[after_stat.rfind(")") + 2 :].split()
            if len(after_fields) < 20 or proc.stat().st_uid != uid or after_fields[19] != start_time:
                raise RecoveryBlocked("a same-owner process changed identity during proc inspection")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as error:
            from deploy.phase1.proc_inspection import inspect_protected_process

            proof = inspect_protected_process(int(proc.name))
            if proof["start_time"] != start_time or proof["uid"] != uid or proof["cwd_is_private"] or proof["open_private_references"]:
                raise RecoveryBlocked("a protected same-owner process references recovery data") from error
            continue
        except (OSError, UnicodeError) as error:
            raise RecoveryBlocked("a same-owner proc reference table changed during inspection") from error
        if any(matches(reference) for reference in references):
            raise RecoveryBlocked("a same-owner process cwd, fd, or maps entry references recovery data")


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_new(path: Path, raw: bytes, *, parent: Path) -> None:
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), PRIVATE_FILE_MODE)
        with os.fdopen(descriptor, "wb", closefd=True) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE or path.parent != parent:
                raise RecoveryBlocked("a new inventory file has unsafe metadata")
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _sync_directory(parent)
    except RecoveryBlocked:
        raise
    except OSError as error:
        raise RecoveryBlocked("a private inventory file could not be created exclusively") from error


def _mkdir_private(path: Path, *, parent: Path) -> None:
    if path.parent != parent or path.is_symlink() or path.resolve(strict=False) != path:
        raise RecoveryBlocked("a fixed archive directory escaped its private parent")
    if not path.exists():
        try:
            path.mkdir(mode=PRIVATE_DIR_MODE)
        except OSError as error:
            raise RecoveryBlocked("a fixed archive directory could not be created") from error
    _directory_identity(path, parent=parent)


def _inventory_bytes(value: dict[str, Any]) -> bytes:
    return _canonical_json(value) + b"\n"


def _inspect() -> dict[str, Any]:
    with ExitStack() as stack:
        worker_locks = _check_stopped_and_lock(stack)
        _proc_references(worker_locks)
        inventory = _scan_source()
        inventory_id = uuid4().hex
        _mkdir_private(ARCHIVE_ROOT, parent=DATA_ROOT)
        attempt = ARCHIVE_ROOT / inventory_id
        _mkdir_private(attempt, parent=ARCHIVE_ROOT)
        inventory["inventory_id"] = inventory_id
        raw = _inventory_bytes(inventory)
        _write_new(attempt / "inventory.json", raw, parent=attempt)
    # Public console summary intentionally omits paths, file hashes, refs, and
    # all file bytes. The full inode/hash inventory remains mode 0600.
    return {
        "status": "INSPECTED_NOT_ACCEPTANCE",
        "inventory_id": inventory_id,
        "task_directory_count": 15,
        "tasks": [entry["task"] for entry in inventory["workspaces"]],
        "inventory_sha256": hashlib.sha256(raw).hexdigest(),
        "private_values_emitted": False,
    }


def _read_inventory(inventory_id: str) -> tuple[Path, dict[str, Any], bytes]:
    try:
        canonical = UUID(inventory_id).hex
    except (ValueError, TypeError, AttributeError) as error:
        raise RecoveryBlocked("inventory selector must be a fixed UUID hex value") from error
    if canonical != inventory_id or len(inventory_id) != 32 or any(char not in "0123456789abcdef" for char in inventory_id):
        raise RecoveryBlocked("inventory selector is not a canonical fixed UUID")
    _directory_identity(ARCHIVE_ROOT, parent=DATA_ROOT)
    attempt = ARCHIVE_ROOT / inventory_id
    _directory_identity(attempt, parent=ARCHIVE_ROOT)
    inventory, metadata = _read_json_file(attempt / "inventory.json", parent=attempt, maximum=16 * 1024 * 1024, label="private inventory")
    if (
        not isinstance(inventory, dict)
        or set(inventory) != {"schema", "project_id", "root_identity", "task_directory_count", "workspaces", "inventory_id"}
        or inventory.get("schema") != "P10_NATIVE_RECOVERY_INVENTORY_1"
        or inventory.get("project_id") != PROJECT_ID
        or inventory.get("inventory_id") != inventory_id
        or inventory.get("task_directory_count") != 15
        or not isinstance(inventory.get("workspaces"), list)
        or {entry.get("name") for entry in inventory["workspaces"] if isinstance(entry, dict)} != APPROVED_TASK_DIRS
    ):
        raise RecoveryBlocked("private inventory does not match the fixed 15-directory schema")
    if not isinstance(inventory.get("root_identity"), dict) or set(inventory["root_identity"]) != {"device", "inode", "uid", "mode"}:
        raise RecoveryBlocked("private inventory root identity has an unexpected schema")
    for entry in inventory["workspaces"]:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"name", "directory", "task", "files", "file_count", "total_bytes"}
            or entry.get("name") not in APPROVED_TASK_DIRS
            or not isinstance(entry.get("directory"), dict)
            or set(entry["directory"]) != {"device", "inode", "uid", "mode"}
            or not isinstance(entry.get("task"), dict)
            or set(entry["task"]) != {"task_id", "operation", "algorithm_id", "parameter_set_id", "implementation_id", "result_status", "result_exit_code", "output_ref_count"}
            or not isinstance(entry.get("files"), dict)
            or entry.get("file_count") != len(entry["files"])
        ):
            raise RecoveryBlocked("private inventory workspace entry has an unexpected schema")
    raw = _canonical_json(inventory) + b"\n"
    if len(raw) != metadata["size"] or hashlib.sha256(raw).hexdigest() != metadata["sha256"]:
        raise RecoveryBlocked("private inventory bytes are not canonical")
    return attempt, inventory, raw


def _current_locations(attempt: Path, inventory: dict[str, Any]) -> dict[str, str]:
    archive_native = attempt / "native"
    archived_names: set[str] = set()
    if archive_native.exists() or archive_native.is_symlink():
        _directory_identity(archive_native, parent=attempt)
        archived_names = _workspace_names(archive_native)
    source_names = _workspace_names(PRIVATE_ROOT)
    if source_names & archived_names or source_names | archived_names != APPROVED_TASK_DIRS:
        raise RecoveryBlocked("each authorized directory must exist in exactly one source/archive location")
    expected = {entry["name"]: entry for entry in inventory["workspaces"]}
    if set(expected) != APPROVED_TASK_DIRS:
        raise RecoveryBlocked("private inventory workspace list changed")
    locations: dict[str, str] = {}
    for name in sorted(APPROVED_TASK_DIRS):
        root = PRIVATE_ROOT if name in source_names else archive_native
        actual = _task_summary(root / name, name)[1]
        if actual != expected[name]:
            raise RecoveryBlocked("task directory no longer matches its inspected inode/metadata/hash inventory")
        locations[name] = "source" if root == PRIVATE_ROOT else "archive"
    return locations


def _retire(inventory_id: str) -> dict[str, Any]:
    attempt, inventory, raw = _read_inventory(inventory_id)
    with ExitStack() as stack:
        worker_locks = _check_stopped_and_lock(stack)
        _proc_references(worker_locks)
        source_identity = _directory_identity(PRIVATE_ROOT, parent=DATA_ROOT)
        original_identity = inventory.get("root_identity")
        if not isinstance(original_identity, dict) or any(source_identity.get(key) != original_identity.get(key) for key in ("device", "inode", "uid", "mode")):
            raise RecoveryBlocked("frozen PRIVATE_ROOT identity changed since inspection")
        _mkdir_private(attempt, parent=ARCHIVE_ROOT)
        archive_native = attempt / "native"
        _mkdir_private(archive_native, parent=attempt)
        if _directory_identity(archive_native, parent=attempt)["device"] != source_identity["device"]:
            raise RecoveryBlocked("source and archive are not on the same filesystem")
        locations = _current_locations(attempt, inventory)
        _proc_references(worker_locks)
        for name in sorted(APPROVED_TASK_DIRS):
            if locations[name] == "archive":
                continue
            source = PRIVATE_ROOT / name
            destination = archive_native / name
            if source.parent != PRIVATE_ROOT or destination.parent != archive_native or destination.exists() or destination.is_symlink():
                raise RecoveryBlocked("a fixed native task archive destination is occupied or escaped")
            if source.lstat().st_dev != archive_native.stat().st_dev:
                raise RecoveryBlocked("a native task crossed filesystems before retirement")
            try:
                os.rename(source, destination)
            except OSError as error:
                raise RecoveryBlocked("a verified task directory could not be moved into its private archive") from error
            _sync_directory(PRIVATE_ROOT)
            _sync_directory(archive_native)
        final = _current_locations(attempt, inventory)
        if any(location != "archive" for location in final.values()) or _workspace_names(PRIVATE_ROOT):
            raise RecoveryBlocked("retirement is incomplete; inventory and partial archive are preserved for retry")
        _proc_references(worker_locks)
    return {
        "status": "ARCHIVED_CONTENT_PRESERVED_NOT_ACCEPTANCE",
        "inventory_id": inventory_id,
        "task_directory_count": 15,
        "inventory_sha256": hashlib.sha256(raw).hexdigest(),
        "private_values_emitted": False,
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["inspect"]:
        result = _inspect()
    elif len(args) == 2 and args[0] == "retire":
        result = _retire(args[1])
    else:
        raise RecoveryBlocked("usage is the fixed `inspect` or `retire <inventory-uuid-hex>` action")
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RecoveryBlocked as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error), "private_values_emitted": False}, sort_keys=True))
        raise SystemExit(2)
