"""Read-only, one-attempt P10 Redis cleanup/archive proposal.

This helper deliberately sends no signal, renames no file, and writes no
inventory. A successful result is a review plan only; root must perform the
listed actions separately and revalidate every identity at action time.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
ATTEMPT_ID = "5dee87d0ddb247b492c010637ee76a9d"
MARKER_SHA256 = "a2655166164c5716f6daa3e59008255871ed41d367f58327ab76112927d615ce"
NETNS_INODE = 4026532381
REDIS_IDENTITY = {
    "pid": 1329738,
    "start_time": "12094036",
    "uid": 1000,
    "pgid": 1329738,
    "session": 1329738,
    "executable": "<fixed-runtime-redis-server>",
    "cwd": "<fixed-attempt>/redis-data",
    "command_sha256": "1e37fb571121bf109f0404ad77db18d2cfd8d62ee4a9f1e25dbc85707705f3c1",
    "netns_inode": NETNS_INODE,
}
CLAIM_SHA256 = "942c802edae4a5e9809bba7ac51d29b49670a98637bd17555cac6a05b0e8b80d"
G02_RELATIVE = Path(".plan/evidence/raw/P10/20261003T195007-30d3a0b9d07b/P10-G02-restart.json")
G02_SHA256 = "49865869ce3df8b43cf19eca6e93a7ff13edfff1be435c55054647719996bbd8"
FILE_LIMITS = {"child.log": 8 * 1024 * 1024, "result.json": 65536, "redis.log": 8 * 1024 * 1024, "redis.pid": 128}
DIR_MODE, FILE_MODE = 0o700, 0o600


class Blocked(RuntimeError):
    pass


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _stable_file(path: Path, *, maximum: int, uid: int) -> tuple[bytes, dict[str, Any]]:
    before = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_uid != uid or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != FILE_MODE or before.st_size > maximum:
        raise Blocked("a fixed private file failed its type, owner, mode, link, or size bound")
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise Blocked("a fixed private file changed while opening")
        raw = os.read(fd, maximum + 1)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if len(raw) != before.st_size or len(raw) > maximum or (after.st_dev, after.st_ino, after.st_uid, after.st_nlink, stat.S_IMODE(after.st_mode), after.st_size, after.st_mtime_ns) != (before.st_dev, before.st_ino, before.st_uid, before.st_nlink, stat.S_IMODE(before.st_mode), before.st_size, before.st_mtime_ns):
        raise Blocked("a fixed private file changed while reading")
    return raw, {"device": before.st_dev, "inode": before.st_ino, "uid": before.st_uid, "mode": stat.S_IMODE(before.st_mode), "nlink": before.st_nlink, "size": before.st_size, "mtime_ns": before.st_mtime_ns, "sha256": _sha(raw)}


def _tree_inventory(attempt: Path, uid: int) -> list[dict[str, Any]]:
    root_info = attempt.lstat()
    if attempt.is_symlink() or not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != uid or stat.S_IMODE(root_info.st_mode) != DIR_MODE:
        raise Blocked("the fixed attempt directory failed its private identity check")
    rows: list[dict[str, Any]] = [{"path": ".", "device": root_info.st_dev, "inode": root_info.st_ino, "uid": root_info.st_uid, "mode": stat.S_IMODE(root_info.st_mode)}]
    with os.scandir(attempt) as entries:
        names = sorted(entry.name for entry in entries)
    allowed = {"child.log", "result.json", "redis.log", "redis.pid", "redis-data"}
    if not {"child.log", "result.json", "redis.log", "redis-data"}.issubset(names) or set(names) - allowed or "redis.conf" in names:
        raise Blocked("the fixed attempt contains missing, unexpected, or credential-bearing files")
    if "redis-data" in names:
        data = attempt / "redis-data"
        info = data.lstat()
        if data.is_symlink() or not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != DIR_MODE:
            raise Blocked("the fixed Redis data directory failed its private identity check")
        with os.scandir(data) as children:
            if next(children, None) is not None:
                raise Blocked("the no-persistence Redis data directory is not empty")
        rows.append({"path": "redis-data", "device": info.st_dev, "inode": info.st_ino, "uid": info.st_uid, "mode": stat.S_IMODE(info.st_mode)})
    for name in sorted(names):
        if name == "redis-data":
            continue
        raw, metadata = _stable_file(attempt / name, maximum=FILE_LIMITS[name], uid=uid)
        if name == "redis.pid" and raw.strip() != str(REDIS_IDENTITY["pid"]).encode("ascii"):
            raise Blocked("the fixed Redis pidfile does not name the bound child")
        if name == "result.json":
            report = json.loads(raw)
            if not isinstance(report, dict) or report.get("schema_version") != "1.0.0" or report.get("project_id") != PROJECT_ID or report.get("attempt_id") != ATTEMPT_ID or report.get("cleanup_complete") is not False or report.get("formal_p10_pass") is not False:
                raise Blocked("the fixed failed result report does not match the intended recovery case")
        rows.append({"path": name, **metadata})
    return rows


def _check_dead_parent(marker: dict[str, Any], lifecycle) -> None:
    owner = marker.get("owner_identity")
    expected_fields = set(lifecycle.ProcessIdentity.__dataclass_fields__)
    if not isinstance(owner, dict) or set(owner) != expected_fields:
        raise Blocked("the fixed marker owner identity schema changed")
    proc = Path("/proc") / str(owner.get("pid"))
    try:
        raw = (proc / "stat").read_text(encoding="ascii")
    except (FileNotFoundError, ProcessLookupError):
        return
    fields = raw[raw.rfind(")") + 2 :].split()
    if len(fields) < 20 or fields[19] == owner.get("start_time"):
        raise Blocked("the fixed namespace parent process is still live")


def _check_no_namespace_child(uid: int) -> None:
    forbidden = (ATTEMPT_ID.encode("ascii"), b"deploy.phase1.namespace", b"deploy.phase1.manager", b"deploy.phase1.worker", b"deploy.phase1.entrypoint")
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or int(proc.name) in {os.getpid(), REDIS_IDENTITY["pid"]}:
            continue
        try:
            status = (proc / "status").read_text(encoding="ascii")
            uid_line = next(line for line in status.splitlines() if line.startswith("Uid:"))
            if int(uid_line.split()[1]) != uid:
                continue
            argv = (proc / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (PermissionError, StopIteration, OSError) as error:
            raise Blocked("a same-owner process command line could not be verified") from error
        if any(token in argv for token in forbidden):
            raise Blocked("another process still references this P10 namespace attempt")


def _live_group_members(pgid: int) -> list[int]:
    members: list[int] = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            raw = (proc / "stat").read_text(encoding="ascii")
        except (FileNotFoundError, ProcessLookupError):
            continue
        fields = raw[raw.rfind(")") + 2 :].split()
        if len(fields) < 20:
            raise Blocked("a process stat record is malformed during group inspection")
        if fields[0] != "Z" and int(fields[2]) == pgid:
            members.append(int(proc.name))
    return sorted(members)


def proposal() -> dict[str, Any]:
    if os.name != "posix" or os.getuid() != 1000 or os.geteuid() != 1000 or Path.cwd().resolve(strict=True) != ROOT.resolve(strict=True):
        raise Blocked("inspection requires the fixed WSL UID and repository cwd")
    if _sha((ROOT / ".plan/claims/P10.lock/owner.json").read_bytes()) != CLAIM_SHA256:
        raise Blocked("the fixed root-owned P10 claim changed")
    claim = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_bytes())
    if claim.get("plan_id") != "P10" or claim.get("agent_session") != "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4":
        raise Blocked("the fixed P10 claim identity changed")

    from deploy.phase1 import assets, lifecycle, manager, namespace
    from profiles.tls import gateway

    if gateway._PROJECT_ID != PROJECT_ID:
        raise Blocked("the fixed project binding changed")
    control = gateway.RUNTIME / "p10-control"
    namespace._private_directory(gateway.RUNTIME, parent=gateway.RUNTIME.parent)
    namespace._private_directory(control, parent=gateway.RUNTIME)
    marker_path = control / namespace.CONTROL_LOCK_NAME
    attempt = control / f"namespace-{ATTEMPT_ID}"
    marker_raw, marker_meta = _stable_file(marker_path, maximum=4096, uid=1000)
    if marker_meta["sha256"] != MARKER_SHA256:
        raise Blocked("the fixed namespace marker changed")
    marker = json.loads(marker_raw)
    if set(marker) != {"schema_version", "project_id", "attempt_id", "owner_identity", "parent_netns_inode"} or marker.get("schema_version") != "1.0.0" or marker.get("project_id") != PROJECT_ID or marker.get("attempt_id") != ATTEMPT_ID or marker.get("parent_netns_inode") != 4026531840:
        raise Blocked("the fixed namespace marker schema or binding changed")
    _check_dead_parent(marker, lifecycle)
    _check_no_namespace_child(1000)

    expected = dict(REDIS_IDENTITY)
    expected["executable"] = str((gateway.RUNTIME.parent / namespace.REDIS_RELATIVE).resolve(strict=True))
    expected["cwd"] = str((attempt / "redis-data").resolve(strict=True))
    actual = namespace._identity_value(lifecycle, REDIS_IDENTITY["pid"])
    if actual != expected:
        raise Blocked("the exact private Redis PID/start/UID/group/session/argv/executable/cwd/netns identity changed")
    if actual["netns_inode"] != NETNS_INODE or actual["pgid"] != actual["pid"] or actual["session"] != actual["pid"]:
        raise Blocked("the private Redis process is no longer in its fixed isolated group")
    group_members = _live_group_members(actual["pgid"])
    if group_members != [actual["pid"]]:
        raise Blocked("the private Redis process group contains an unexpected live member")

    baseline_path = ROOT / G02_RELATIVE
    baseline_raw = baseline_path.read_bytes()
    if _sha(baseline_raw) != G02_SHA256:
        raise Blocked("the fixed G02 restart evidence changed")
    baseline_report = json.loads(baseline_raw)
    if baseline_report.get("schema") != "P10_G02_RESTART_1" or baseline_report.get("profile_id") != "main" or baseline_report.get("project_id") != PROJECT_ID:
        raise Blocked("the fixed G02 baseline report identity changed")
    checks = namespace.Checks()
    before = namespace._stable_baseline(lifecycle, checks)
    if baseline_report.get("baseline_listener_identities") != before:
        raise Blocked("the original five-port G02 listener baseline changed")
    occupied = namespace._listener_identities(lifecycle, tuple(port for port in namespace.NAMESPACE_RELEASE_PORTS if port != 16379))
    if any(occupied.values()):
        raise Blocked("a P10 release service listener remains active in the parent namespace")

    manager_paths = [manager.MARKER, manager.SOCKET, gateway.RUNTIME / "p10-active-profile.json"]
    for profile in ("main", "clean"):
        config = assets.instance_config(profile)
        manager_paths.extend(lifecycle._owner_path(config, role) for role in ("serial-worker", "static-ui"))
        manager_paths.extend((config.service_root / "api.owner.json", config.application_root / "process.json", config.runs_root / "active-worker.json"))
    if any(path.exists() or path.is_symlink() for path in manager_paths):
        raise Blocked("a P10 manager owner/socket record remains")
    archive = gateway.RUNTIME / f"p10-namespace-recovery-{ATTEMPT_ID}"
    if archive.exists() or archive.is_symlink() or attempt.stat().st_dev != gateway.RUNTIME.stat().st_dev:
        raise Blocked("the fixed same-filesystem archive destination is unavailable")
    files = _tree_inventory(attempt, 1000)
    if namespace._stable_baseline(lifecycle, checks) != before:
        raise Blocked("the five-port baseline changed during read-only inspection")
    return {
        "status": "PROPOSAL_ONLY_NOT_EXECUTED",
        "attempt_id": ATTEMPT_ID,
        "namespace_netns_inode": NETNS_INODE,
        "root_claim_sha256": CLAIM_SHA256,
        "g02_restart_evidence_sha256": G02_SHA256,
        "marker": {"sha256": MARKER_SHA256, "device": marker_meta["device"], "inode": marker_meta["inode"], "mode": marker_meta["mode"]},
        "redis_identity": actual,
        "redis_live_group_members": group_members,
        "baseline_listener_identities": before,
        "attempt_files": files,
        "same_filesystem_archive_target": str(archive),
        "proposed_actions_for_root": [
            "Acquire the P10 deployment lock and both profile worker locks; recheck the fixed claim, marker, G02 five-port baseline, owner records, and exact Redis identity.",
            "Open a pidfd for PID 1329738, recheck the full identity and that its isolated PGID has no other live member, then send SIGTERM through that pidfd; wait boundedly.",
            "If the exact same identity remains, recheck the full identity and isolated PGID before any SIGKILL; otherwise send no further signal. Confirm the PID is gone and port 16379 is absent in the fixed netns.",
            "Recheck the five-port G02 baseline and every attempt file hash/inode. Rename only this attempt directory and exact marker into the reported private same-filesystem archive; verify all archived bytes and inodes afterward.",
        ],
        "required_postconditions": ["exact Redis identity gone", "no P10 namespace child/manager/service owner remains", "all five G02 listener identities unchanged", "archived marker and attempt file hashes equal this proposal", "no file deleted"],
        "private_values_emitted": False,
    }


def main() -> int:
    if sys.argv[1:]:
        raise Blocked("this fixed helper accepts no action or path arguments")
    print(json.dumps(proposal(), sort_keys=True, separators=(",", ":"), allow_nan=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Blocked as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error), "private_values_emitted": False}, sort_keys=True))
        raise SystemExit(2)
    except Exception:
        print(json.dumps({"status": "BLOCKED", "reason": "fixed identity or prerequisite check failed", "private_values_emitted": False}, sort_keys=True))
        raise SystemExit(2)
