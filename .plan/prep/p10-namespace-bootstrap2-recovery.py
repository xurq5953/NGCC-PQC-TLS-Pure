"""PREPARATION ONLY: preserve one exact failed P10 namespace attempt.

Fixed one-shot recovery; no caller-selected paths, commands, signals, or deletes.
Review before use. This file has not been executed.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import sys
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from profiles.tls import gateway
from deploy.phase1 import lifecycle, manager, namespace

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
ATTEMPT_ID = "e90949e983be4176ad01d433dbe0ee2b"
OWNER_PID, OWNER_START = 1314603, "11946331"
MARKER_SHA = "1c4466a8ab361fc1e5804d296e9320015d12e4fe4e7610246078f01c0571fe55"
LOG_SHA, LOG_SIZE = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", 0
REPORT_SHA = "c6822f4721a3735ef1d3f5093304e7b9b41fca795c7a8537006d2132a2da53a9"
DIR_MODE, FILE_MODE = 0o700, 0o600


class Blocked(RuntimeError):
    pass


def _snapshot(path: Path, parent: Path, maximum: int) -> tuple[bytes, tuple[int, ...], str]:
    if path.parent != parent or path.is_symlink() or path.resolve(strict=True) != path:
        raise Blocked("fixed file path changed")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != FILE_MODE or before.st_size > maximum:
        raise Blocked("fixed private file metadata changed")
    raw = namespace._private_file(path, maximum=maximum)
    after = path.lstat()
    identity = (after.st_dev, after.st_ino, after.st_uid, after.st_nlink, stat.S_IMODE(after.st_mode), after.st_size, after.st_mtime_ns)
    if identity != (before.st_dev, before.st_ino, before.st_uid, before.st_nlink, stat.S_IMODE(before.st_mode), before.st_size, before.st_mtime_ns) or len(raw) != after.st_size:
        raise Blocked("fixed private file changed while reading")
    return raw, identity, hashlib.sha256(raw).hexdigest()


def _owner_gone(marker: dict) -> None:
    from deploy.phase1.lifecycle import ProcessIdentity

    owner = marker.get("owner_identity")
    if not isinstance(owner, dict) or set(owner) != set(ProcessIdentity.__dataclass_fields__) or (owner.get("pid"), owner.get("start_time"), owner.get("uid")) != (OWNER_PID, OWNER_START, os.getuid()):
        raise Blocked("fixed namespace marker owner identity changed")
    proc = Path("/proc") / str(OWNER_PID)
    if proc.exists():
        try:
            fields = (proc / "stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            return
        if len(fields) < 20 or fields[19] == OWNER_START:
            raise Blocked("fixed namespace owner process is still live")


def _child_gone() -> None:
    tokens = (ATTEMPT_ID.encode("ascii"), b"deploy.phase1.namespace", b"deploy.phase1.manager", b"deploy.phase1.worker", b"deploy.phase1.entrypoint")
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            if proc.stat().st_uid == os.getuid() and any(token in (proc / "cmdline").read_bytes() for token in tokens):
                raise Blocked("fixed namespace child process is still live")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as error:
            raise Blocked("same-owner process cannot be checked for the fixed namespace child") from error


def _owners_absent() -> None:
    runtime = gateway.RUNTIME
    paths = [manager.MARKER, manager.SOCKET, runtime / "p10-active-profile.json"]
    for profile in ("main", "clean"):
        instance = runtime / f"p10-{profile}"
        application = runtime / f"application-p10-{profile}"
        runs = runtime / f"runs-p10-{profile}"
        paths.extend((instance / "services" / f"{role}.owner.json" for role in ("api", "serial-worker", "static-ui")))
        paths.extend((application / "process.json", application / "p07-bank-startup-recovery.json", runs / "active-worker.json"))
    if any(path.exists() or path.is_symlink() for path in paths):
        raise Blocked("a P10 manager, service, or worker owner record remains")


def _locks(stack: ExitStack) -> None:
    runtime = gateway.RUNTIME
    paths = (runtime / "p10-control" / "deployment.lock", runtime / "runs-p10-main" / "worker.lock", runtime / "runs-p10-clean" / "worker.lock")
    for path in paths:
        try:
            before = path.lstat()
            if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != FILE_MODE:
                raise Blocked("fixed lock file metadata changed")
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                os.close(fd)
                raise Blocked("fixed lock file changed while opening")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Blocked("P10 deployment or worker lease is still held") from error
        except OSError as error:
            raise Blocked("fixed P10 lock cannot be verified") from error
        stack.callback(os.close, fd)
        stack.callback(fcntl.flock, fd, fcntl.LOCK_UN)


def _attempt(path: Path, parent: Path) -> tuple[tuple[int, ...], bytes]:
    if path.parent != parent or path.is_symlink() or path.resolve(strict=True) != path:
        raise Blocked("fixed attempt path changed")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != DIR_MODE:
        raise Blocked("fixed attempt directory metadata changed")
    with os.scandir(path) as entries:
        if sorted(entry.name for entry in entries) != ["child.log", "result.json"]:
            raise Blocked("attempt is not the inspected fixed two-file tree")
    raw, file_identity, digest = _snapshot(path / "child.log", path, 4096)
    if len(raw) != LOG_SIZE or digest != LOG_SHA:
        raise Blocked("fixed child log hash or size changed")
    report_raw, report_identity, report_sha = _snapshot(path / "result.json", path, 4096)
    report = namespace._strict_object(report_raw, maximum=4096)
    if len(report_raw) != 573 or report_sha != REPORT_SHA or report.get("attempt_id") != ATTEMPT_ID or report.get("project_id") != PROJECT_ID or report.get("status") != "BLOCKED" or report.get("cleanup_complete") is not True:
        raise Blocked("the exact child cleanup report changed")
    return (info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode), *file_identity, *report_identity), raw + report_raw


def recover() -> dict:
    if os.name != "posix" or os.getuid() != 1000 or os.geteuid() != 1000 or Path.cwd().resolve(strict=True) != ROOT.resolve(strict=True):
        raise Blocked("recovery requires the fixed WSL project user and repository cwd")
    claim = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text(encoding="utf-8"))
    if claim.get("plan_id") != "P10" or claim.get("agent_session") != "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4":
        raise Blocked("recovery requires the actual root-owned P10 claim")
    runtime, control = gateway.RUNTIME, gateway.RUNTIME / "p10-control"
    namespace._private_directory(runtime, parent=runtime.parent)
    namespace._private_directory(control, parent=runtime)
    marker_path = control / namespace.CONTROL_LOCK_NAME
    attempt_path = control / f"namespace-{ATTEMPT_ID}"
    marker_raw, marker_identity, marker_hash = _snapshot(marker_path, control, 4096)
    if marker_hash != MARKER_SHA:
        raise Blocked("fixed namespace marker hash changed")
    marker = namespace._strict_object(marker_raw, maximum=4096)
    if set(marker) != {"schema_version", "project_id", "attempt_id", "owner_identity", "parent_netns_inode"} or marker.get("schema_version") != "1.0.0" or marker.get("project_id") != PROJECT_ID or marker.get("attempt_id") != ATTEMPT_ID or type(marker.get("parent_netns_inode")) is not int:
        raise Blocked("fixed namespace marker schema changed")
    _owner_gone(marker)
    _child_gone()
    _owners_absent()
    checks = namespace.Checks()
    baseline = namespace._stable_baseline(lifecycle, checks)
    evidence_root = runtime / "p10-evidence"
    evidence_run = evidence_root / "20261003T185300-856a9b2e64d0"
    namespace._private_directory(evidence_root, parent=runtime)
    namespace._private_directory(evidence_run, parent=evidence_root)
    baseline_raw, _, baseline_sha = _snapshot(evidence_run / "P10-G02-restart.json", evidence_run, 65536)
    if baseline_sha != "961cb0568dbdf579810aef4b85d93682ee9256e66228df17ff73776e9dde0b73" or json.loads(baseline_raw)["baseline_listener_identities"] != baseline:
        raise Blocked("the original G02 listener identities changed")
    down_ports = tuple(port for port in namespace.NAMESPACE_RELEASE_PORTS if port != 16379)
    if any(namespace._listener_identities(lifecycle, down_ports).values()):
        raise Blocked("P10 release service listeners remain active")
    attempt_identity, child_log = _attempt(attempt_path, control)
    archive = runtime / f"p10-namespace-recovery-{ATTEMPT_ID}"
    if archive.exists() or archive.is_symlink():
        raise Blocked("fixed one-shot recovery destination already exists")

    with ExitStack() as stack:
        _locks(stack)
        _owners_absent()
        _owner_gone(marker)
        _child_gone()
        namespace._verify_baseline(lifecycle, baseline, checks)
        if _snapshot(marker_path, control, 4096)[1:] != (marker_identity, marker_hash) or _attempt(attempt_path, control)[0] != attempt_identity:
            raise Blocked("fixed marker or attempt changed before archival")
        if runtime.stat().st_dev != control.stat().st_dev or attempt_path.stat().st_dev != control.stat().st_dev:
            raise Blocked("fixed recovery rename would cross filesystems")
        archive.mkdir(mode=DIR_MODE)
        namespace._private_directory(archive, parent=runtime)
        if archive.stat().st_dev != control.stat().st_dev:
            raise Blocked("private recovery directory is on another filesystem")
        attempt_target, marker_target = archive / attempt_path.name, archive / marker_path.name
        os.rename(attempt_path, attempt_target)
        os.rename(marker_path, marker_target)
        for parent in (control, archive):
            descriptor = os.open(parent, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        marker_after = _snapshot(marker_target, archive, 4096)
        attempt_after = _attempt(attempt_target, archive)
        if marker_after != (marker_raw, marker_identity, marker_hash) or attempt_after != (attempt_identity, child_log) or marker_path.exists() or attempt_path.exists():
            raise Blocked("archived marker or attempt bytes did not verify")
        _owners_absent()
        namespace._verify_baseline(lifecycle, baseline, checks)
    return {"status": "ARCHIVED_CONTENT_PRESERVED_NOT_ACCEPTANCE", "attempt_id": ATTEMPT_ID, "marker_sha256": MARKER_SHA, "child_log_sha256": LOG_SHA, "child_log_bytes": LOG_SIZE, "private_values_emitted": False}


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv) != ["retire"]:
        raise Blocked("the only fixed action is `retire`")
    print(json.dumps(recover(), sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Blocked as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error), "private_values_emitted": False}, sort_keys=True))
        raise SystemExit(2)
    except Exception:
        print(json.dumps({"status": "BLOCKED", "reason": "fixed recovery prerequisite or identity check failed", "private_values_emitted": False}, sort_keys=True))
        raise SystemExit(2)
