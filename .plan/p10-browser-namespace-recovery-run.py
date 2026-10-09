"""Root-reviewed, identity-bound recovery of one failed private namespace."""
from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
import select
import signal

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

proposal = load("p10_live_redis_proposal", ".plan/prep/p10-namespace-browser-failure-recovery.py")
previous = load("p10_prior_lock_helpers", ".plan/prep/p10-namespace-bootstrap2-recovery.py")
from deploy.phase1 import lifecycle, manager, namespace
from profiles.tls import gateway

destination = ROOT / ".plan/changes/P10-browser-namespace-recovery.json"
assert not destination.exists()
control = namespace._control_root(gateway)
attempt = control / ("namespace-" + proposal.ATTEMPT_ID)
marker = control / namespace.CONTROL_LOCK_NAME
archive = gateway.RUNTIME / ("p10-namespace-recovery-" + proposal.ATTEMPT_ID)
namespace._private_directory(gateway.RUNTIME, parent=gateway.RUNTIME.parent)
namespace._private_directory(attempt, parent=control)

with ExitStack() as stack:
    previous._locks(stack)
    previous._owners_absent()
    initial = proposal.proposal()
    assert not archive.exists() and not archive.is_symlink()
    expected = initial["redis_identity"]
    marker_raw, marker_identity = proposal._stable_file(marker, maximum=4096, uid=1000)
    assert proposal._stable_file(attempt / "result.json", maximum=4096, uid=1000)[1]["sha256"] == "cf837c21fee910c0a880f7f70d7ad7ddd52ff0e71065062e1ebc84a4e80aabb7"
    log_raw, _ = proposal._stable_file(attempt / "redis.log", maximum=8 * 1024 * 1024, uid=1000)
    pid_raw, _ = proposal._stable_file(attempt / "redis.pid", maximum=16, uid=1000)
    descriptor = os.pidfd_open(expected["pid"], 0)
    stack.callback(os.close, descriptor)
    assert proposal.proposal() == initial
    archive.mkdir(mode=0o700)
    namespace._private_directory(archive, parent=gateway.RUNTIME)
    # Retain mutable shutdown log and pidfile bytes before Redis may update them.
    namespace._write_private_once(archive / "redis-before-stop.log", log_raw)
    namespace._write_private_once(archive / "redis-before-stop.pid", pid_raw)
    assert namespace._identity_value(lifecycle, expected["pid"]) == expected
    poller = select.poll()
    poller.register(descriptor, select.POLLIN)
    signal.pidfd_send_signal(descriptor, signal.SIGTERM)
    if not poller.poll(30000):
        assert namespace._identity_value(lifecycle, expected["pid"]) == expected
        assert proposal.proposal()["redis_identity"] == expected
        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
        assert poller.poll(5000)
    checks = namespace.Checks()
    namespace._verify_baseline(lifecycle, initial["baseline_listener_identities"], checks)
    previous._owners_absent()
    proposal._check_no_namespace_child(1000)
    proc = Path("/proc") / str(expected["pid"])
    if proc.exists():
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        assert fields[0] in {"Z", "X"} and fields[19] == expected["start_time"]
    after_log = namespace._private_file(attempt / "redis.log", maximum=8 * 1024 * 1024)
    assert after_log.startswith(log_raw)
    after = proposal._tree_inventory(attempt, 1000)
    before_by_name = {row["path"]: row for row in initial["attempt_files"]}
    for row in after:
        if row["path"] == "redis.log":
            assert all(row[key] == before_by_name[row["path"]][key] for key in ("device", "inode", "uid", "mode", "nlink"))
        else:
            assert row == before_by_name[row["path"]]
    assert proposal._stable_file(marker, maximum=4096, uid=1000) == (marker_raw, marker_identity)
    assert archive.stat().st_dev == control.stat().st_dev == attempt.stat().st_dev
    os.rename(attempt, archive / attempt.name)
    os.rename(marker, archive / marker.name)
    assert proposal._tree_inventory(archive / attempt.name, 1000) == after
    assert proposal._stable_file(archive / marker.name, maximum=4096, uid=1000) == (marker_raw, marker_identity)
    for parent in (archive, control):
        fd = os.open(parent, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    namespace._verify_baseline(lifecycle, initial["baseline_listener_identities"], checks)
    result = {"status": "OWNED_REDIS_STOPPED_AND_FAILED_ATTEMPT_ARCHIVED_NOT_ACCEPTANCE", "attempt_id": proposal.ATTEMPT_ID, "redis_identity": expected, "marker_sha256": proposal.MARKER_SHA256, "original_five_listener_identities_preserved": True, "files_before": initial["attempt_files"], "files_after": after, "pre_stop_log_and_pid_bytes_retained": True, "private_values_emitted": False}
destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"status": result["status"], "attempt_id": proposal.ATTEMPT_ID, "original_five_listener_identities_preserved": True, "pre_stop_log_and_pid_bytes_retained": True}))
