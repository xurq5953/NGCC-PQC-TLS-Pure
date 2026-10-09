"""Inspect fixed owner records; optionally retain verified dead state in a private archive."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from deploy.phase1 import lifecycle as life, manager
from profiles.tls import gateway

REPORT = gateway.ROOT / ".plan/changes/P10-runtime-recovery-20261009-inspect.json"
PORTS = (19528, 20999, 20443, 21443)


def private_parent(path: Path) -> None:
    assert path.is_relative_to(gateway.RUNTIME) and path.resolve() == path
    current = path.parent
    while current.is_relative_to(gateway.RUNTIME):
        info = current.lstat()
        assert stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700
        current = current.parent


def metadata(path: Path) -> dict:
    private_parent(path)
    info = path.lstat()
    assert not stat.S_ISLNK(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
    return dict(device=info.st_dev, inode=info.st_ino, size=info.st_size, mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, mtime_ns=info.st_mtime_ns)


def snapshot(*, hold: bool = False) -> tuple[dict, list[int]]:
    assert os.getuid() == os.geteuid() == 1000 and Path.cwd() == gateway.ROOT
    paths = {"manager": manager.MARKER, "socket": manager.SOCKET, "tls": gateway.RUNTIME / "process.json", "tls-pid": gateway.RUNTIME / "nginx.pid"}
    locks = [manager.CONTROL / "deployment.lock"]
    for profile in ("main", "clean"):
        services = gateway.RUNTIME / f"p10-{profile}/services"
        paths.update({f"{profile}-api": services / "api.owner.json", f"{profile}-application": gateway.RUNTIME / f"application-p10-{profile}/process.json", f"{profile}-worker": services / "serial-worker.owner.json", f"{profile}-ui": services / "static-ui.owner.json", f"{profile}-ui-pid": services / "static-ui/nginx.pid", f"{profile}-active-worker": gateway.RUNTIME / f"runs-p10-{profile}/active-worker.json"})
        locks.extend([services / "serial-worker.lifecycle.lock", services / "static-ui.lifecycle.lock", gateway.RUNTIME / f"runs-p10-{profile}/worker.lock"])
    entries = []
    identities = {}
    blockers = []
    pids = set()
    groups = set()
    for name, path in paths.items():
        if not path.exists() and not path.is_symlink():
            continue
        item = dict(name=name, path=path.relative_to(gateway.RUNTIME).as_posix(), **metadata(path))
        if name == "socket":
            assert stat.S_ISSOCK(path.lstat().st_mode) and item["mode"] == 0o600
        else:
            raw = life._private_file(path, maximum=65536)
            item["sha256"] = hashlib.sha256(raw).hexdigest()
            if name.endswith("-pid"):
                assert raw.strip().isdigit()
                identity = {"pid": int(raw.strip())}
            else:
                value = json.loads(raw)
                assert isinstance(value, dict)
                item["keys"] = sorted(value)
                if name == "manager":
                    assert set(value) == {"schema_version", "project_id", "profile_id", "owner_identity"}
                    assert value["schema_version"] == "1.0.0" and value["project_id"] == life.PROJECT_ID and value["profile_id"] in {"main", "clean"}
                    identity = value["owner_identity"]
                    assert set(identity) == set(manager.FIELDS) and identity["uid"] == 1000 and identity["cwd"] == str(gateway.ROOT)
                    expected = [str(gateway.RUNTIME.parent / "framework/venv/bin/python"), "-B", "-m", "deploy.phase1.manager", "__serve", "--profile", value["profile_id"]]
                    assert identity["command_sha256"] == hashlib.sha256(b"\0".join(os.fsencode(part) for part in expected) + b"\0").hexdigest()
                elif name.endswith(("-worker", "-ui")) and not name.endswith("-active-worker"):
                    assert set(value) == {"schema_version", "owner", "instance_id", "role", "process", "resource_sha256"}
                    profile = name.split("-", 1)[0]
                    role = "serial-worker" if name.endswith("-worker") else "static-ui"
                    assert value["schema_version"] == 1 and value["owner"] == "p10-lifecycle" and value["instance_id"] == profile and value["role"] == role
                    identity = value["process"]
                    assert set(identity) == set(life.ProcessIdentity.__dataclass_fields__) and identity["uid"] == 1000
                    expected_exe = gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx" if role == "static-ui" else gateway.RUNTIME.parent / "framework/venv/bin/python"
                    assert identity["executable"] == str(expected_exe.resolve())
                    assert identity["cwd"] == str(gateway.ROOT if role == "static-ui" else gateway.RUNTIME / f"application-p10-{profile}")
                    resource = gateway.RUNTIME / f"p10-{profile}/services/static-ui/nginx.conf" if role == "static-ui" else expected_exe
                    assert value["resource_sha256"] == hashlib.sha256(resource.read_bytes()).hexdigest()
                elif name.endswith("-active-worker"):
                    blockers.append("protected interrupted Run recovery record: " + name)
                    identity = value["worker"]
                else:
                    identity = value
                    if name == "tls":
                        assert set(value) == {"pid", "starttime", "pgid", "session", "exe", "command"}
                        assert value["exe"] == str((gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx").resolve())
                        assert str(gateway.RUNTIME / "nginx.conf") in value["command"]
                    else:
                        assert set(value) == (set(manager.FIELDS) if name.endswith("-application") else set(life.ProcessIdentity.__dataclass_fields__))
                        assert identity["uid"] == 1000 and identity["cwd"] == str(gateway.ROOT)
                        assert identity["executable"] == str((gateway.RUNTIME.parent / "framework/venv/bin/python").resolve())
            assert type(identity["pid"]) is int and identity["pid"] > 1
            if "pgid" in identity:
                assert identity["pgid"] == identity["pid"]
            if "session" in identity:
                assert identity["session"] == identity["pid"]
            identities[name] = identity
            pid = identity["pid"]
            pids.add(pid)
            if "pgid" in identity:
                groups.add(identity["pgid"])
            item.update(pid=pid, pid_absent=not (Path("/proc") / str(pid)).exists())
            if not item["pid_absent"]:
                blockers.append("recorded PID still exists: " + name)
        entries.append(item)
    for profile in ("main", "clean"):
        api = identities.get(profile + "-api")
        application = identities.get(profile + "-application")
        assert (api is None) == (application is None)
        if api is not None:
            assert application == {key: api[key] for key in manager.FIELDS}
        ui = identities.get(profile + "-ui")
        ui_pid = identities.get(profile + "-ui-pid")
        if ui_pid is not None:
            assert ui is not None and ui_pid["pid"] == ui["pid"]
    if "tls-pid" in identities:
        assert "tls" in identities and identities["tls-pid"]["pid"] == identities["tls"]["pid"]
    namespace_marker = manager.CONTROL / "namespace-demo.active.json"
    if namespace_marker.exists() or namespace_marker.is_symlink():
        blockers.append("namespace recovery marker remains")
    unix_paths = {line.split()[-1] for line in Path("/proc/net/unix").read_text().splitlines()[1:] if len(line.split()) >= 8}
    ipc_in_kernel = str(manager.SOCKET) in unix_paths
    if ipc_in_kernel:
        blockers.append("control socket still has a kernel endpoint")
    listeners = []
    for table in ("tcp", "tcp6"):
        for line in (Path("/proc/net") / table).read_text().splitlines()[1:]:
            fields = line.split()
            port = int(fields[1].split(":")[1], 16)
            if fields[3] == "0A" and port in (*PORTS, 16379, 19999, 19527, 18443, 19443):
                listeners.append(dict(port=port, uid=int(fields[7]), inode=fields[9]))
                if port in PORTS:
                    blockers.append("project release listener still exists: " + str(port))
    live_groups = []
    project_processes = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            text = (proc / "stat").read_text()
            fields = text[text.rfind(")") + 2:].split()
            if fields[0] in {"Z", "X", "x"}:
                continue
            if int(fields[2]) in groups or int(fields[3]) in groups:
                live_groups.append(int(proc.name))
            command = (proc / "cmdline").read_bytes()
            if any(tag in command for tag in (b"deploy.phase1.manager", b"deploy.phase1.worker", b"deploy.phase1.namespace", b"deploy.phase1.entrypoint")) or (b"nginx" in command and os.fsencode(gateway.RUNTIME) in command):
                project_processes.append(int(proc.name))
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            blockers.append("process metadata inaccessible: " + proc.name)
    if live_groups or project_processes:
        blockers.append("project process or recorded group still executing")
    handles = []
    lock_status = []
    try:
        for path in locks:
            if not path.exists() and not path.is_symlink():
                continue
            life._private_file(path, maximum=65536)
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            handles.append(descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                free = True
            except BlockingIOError:
                free = False
                blockers.append("active lock: " + path.relative_to(gateway.RUNTIME).as_posix())
            lock_status.append(dict(path=path.relative_to(gateway.RUNTIME).as_posix(), free=free, **metadata(path)))
        result = dict(schema="P10_DEAD_RUNTIME_INSPECTION_1", read_only=True, project_id=life.PROJECT_ID, records=entries, locks=lock_status, control_socket_in_kernel=ipc_in_kernel, listeners=listeners, live_recorded_groups=live_groups, live_project_processes=project_processes, blockers=blockers, safe_to_archive=not blockers, business_data_read=False)
        if not hold:
            for descriptor in handles:
                os.close(descriptor)
            handles = []
        return result, handles
    except BaseException:
        for descriptor in handles:
            os.close(descriptor)
        raise


if __name__ == "__main__":
    if sys.argv[1:] != ["retire"]:
        assert not sys.argv[1:]
        result, _ = snapshot()
        REPORT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result))
    else:
        from uuid import uuid4

        expected = json.loads(REPORT.read_bytes())
        result, handles = snapshot(hold=True)
        try:
            assert result == expected and result["safe_to_archive"]
            assert {entry["name"] for entry in result["records"]} == {"manager", "socket", "tls", "tls-pid", "main-api", "main-application", "main-worker", "main-ui", "main-ui-pid"}
            life._private_tree(gateway.RUNTIME / "p10-recovery-private", boundary=gateway.RUNTIME)
            archive = gateway.RUNTIME / "p10-recovery-private" / ("restart-" + uuid4().hex)
            archive.mkdir(mode=0o700)
            assert archive.resolve() == archive and archive.parent == gateway.RUNTIME / "p10-recovery-private"
            completed = []
            journal = gateway.ROOT / ".plan/changes/P10-runtime-recovery-20261009-retired.json"
            for item in result["records"]:
                source = gateway.RUNTIME / item["path"]
                assert metadata(source) == {key: item[key] for key in ("device", "inode", "size", "mode", "uid", "mtime_ns")}
                if "sha256" in item:
                    assert hashlib.sha256(life._private_file(source)).hexdigest() == item["sha256"]
                if "pid" in item:
                    assert not (Path("/proc") / str(item["pid"])).exists()
                assert str(manager.SOCKET) not in {line.split()[-1] for line in Path("/proc/net/unix").read_text().splitlines()[1:] if len(line.split()) >= 8}
                for port in PORTS:
                    life._assert_port_free(port)
                target = archive / item["path"]
                life._private_tree(target.parent, boundary=archive)
                assert not target.exists() and not target.is_symlink() and target.resolve().is_relative_to(archive)
                os.rename(source, target)
                assert metadata(target) == {key: item[key] for key in ("device", "inode", "size", "mode", "uid", "mtime_ns")}
                if "sha256" in item:
                    assert hashlib.sha256(life._private_file(target)).hexdigest() == item["sha256"]
                completed.append(item["path"])
                journal.write_text(json.dumps(dict(status="IN_PROGRESS", archive_relative_to_runtime=archive.relative_to(gateway.RUNTIME).as_posix(), retained=completed, databases_keys_results_or_locks_modified=False), indent=2) + "\n", encoding="utf-8")
            journal.write_text(json.dumps(dict(status="EXACT_DEAD_OWNER_RECORDS_RETAINED", archive_relative_to_runtime=archive.relative_to(gateway.RUNTIME).as_posix(), retained=completed, source_inspection=REPORT.relative_to(gateway.ROOT).as_posix(), databases_keys_results_or_locks_modified=False, processes_signalled=False), indent=2) + "\n", encoding="utf-8")
            print(json.dumps(dict(status="EXACT_DEAD_OWNER_RECORDS_RETAINED", count=len(completed), archive_relative_to_runtime=archive.relative_to(gateway.RUNTIME).as_posix(), business_data_modified=False)))
        finally:
            for descriptor in handles:
                os.close(descriptor)
