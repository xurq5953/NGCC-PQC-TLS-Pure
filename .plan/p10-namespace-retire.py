"""Retain the one proven obsolete P10 concurrency marker without deleting bytes."""
from pathlib import Path
import fcntl
import hashlib
import json
import os
from uuid import uuid4

from deploy.phase1 import assets, lifecycle as life, manager, namespace
from profiles.tls import gateway

claim = json.loads((gateway.ROOT / ".plan/claims/P10.lock/owner.json").read_text())
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P10"
control = namespace._control_root(gateway)
assert not manager.MARKER.exists() and not manager.SOCKET.exists()
life._assert_port_free(19528)
life._assert_port_free(20999)
assert not list(control.glob("namespace-*")) or list(control.glob("namespace-*")) == [control / namespace.CONTROL_LOCK_NAME]
marker = control / namespace.CONTROL_LOCK_NAME
raw = namespace._private_file(marker, maximum=4096)
assert hashlib.sha256(raw).hexdigest() == "26653527818590a5bb299be068469b6007e11a848b04af2ada3efd2376b4901b"
value = namespace._strict_object(raw, maximum=4096)
assert set(value) == {"schema_version", "project_id", "attempt_id", "owner_identity", "parent_netns_inode"}
assert value["project_id"] == namespace.PROJECT_ID and value["schema_version"] == "1.0.0"
assert value["attempt_id"] == "8d96a01caf6a410e93f63efc85253463"
assert value["owner_identity"]["pid"] == 1242674 and value["owner_identity"]["start_time"] == "10716561"
assert value["parent_netns_inode"] == os.stat("/proc/self/ns/net").st_ino
assert not namespace._identity_is_current(life, value["owner_identity"])
assert not (Path("/proc") / str(value["owner_identity"]["pid"])).exists()
info = marker.lstat()
for profile in ("main", "clean"):
    config = assets.instance_config(profile)
    assert not (config.application_root / "process.json").exists()
    assert not (config.runs_root / "active-worker.json").exists()
    for name in ("static-ui.owner.json", "serial-worker.owner.json", "p07-api.owner.json"):
        assert not (config.service_root / name).exists()
for proc in Path("/proc").iterdir():
    if not proc.name.isdecimal() or proc.name == str(os.getpid()):
        continue
    try:
        cmd = (proc / "cmdline").read_bytes()
        assert not any(token in cmd for token in (b"deploy.phase1.namespace", b"deploy.phase1.manager", b"deploy.phase1.worker", value["attempt_id"].encode()))
    except (FileNotFoundError, ProcessLookupError):
        continue
checks = namespace.Checks()
baseline = namespace._stable_baseline(life, checks)
lock = control / "deployment.lock"
life._private_file(lock, maximum=4096)
fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    history = gateway.RUNTIME / "p10-recovery-private"
    life._private_tree(history, boundary=gateway.RUNTIME)
    directory = history / uuid4().hex
    life._private_tree(directory, boundary=history)
    current = marker.lstat()
    assert (current.st_dev, current.st_ino, current.st_size) == (info.st_dev, info.st_ino, len(raw))
    assert namespace._private_file(marker, maximum=4096) == raw
    assert not manager.MARKER.exists() and not manager.SOCKET.exists()
    target = directory / namespace.CONTROL_LOCK_NAME
    assert not target.exists() and target.parent.resolve() == directory.resolve()
    os.rename(marker, target)
    assert namespace._private_file(target, maximum=4096) == raw
    namespace._verify_baseline(life, baseline, checks)
    record = {"status": "EXACT_OBSOLETE_MARKER_RETAINED", "sha256": hashlib.sha256(raw).hexdigest(), "attempt_id": value["attempt_id"], "owner_absent": True, "associated_attempt_absent": True, "profiles_stopped": True, "original_listeners_preserved": True, "retained_path": target.relative_to(gateway.RUNTIME).as_posix()}
    (gateway.ROOT / ".plan/changes/P10-obsolete-namespace-marker.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record))
finally:
    os.close(fd)
