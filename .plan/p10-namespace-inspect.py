"""Bounded read-only inspection of this project's P10 namespace owners."""
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import os
import re

from deploy.phase1 import lifecycle as life, manager, namespace
from profiles.tls import gateway

clock_sample = namespace._raw_now()
clock_deadline = clock_sample + namespace.CASE_DEADLINE_SECONDS
print(json.dumps({"kind": "raw-deadline-arithmetic", "read_only": True, "budget_seconds": namespace.CASE_DEADLINE_SECONDS, "addition_subtraction_difference": clock_deadline - clock_sample, "old_exact_check": clock_deadline - clock_sample == namespace.CASE_DEADLINE_SECONDS, "finite_deadline": clock_deadline > clock_sample}))

control = namespace._control_root(gateway)
marker = control / namespace.CONTROL_LOCK_NAME
if marker.exists():
    raw = namespace._private_file(marker, maximum=4096)
    value = namespace._strict_object(raw, maximum=4096)
    expected = value.get("owner_identity")
    current = namespace._identity_is_current(life, expected) if isinstance(expected, dict) else None
    print(json.dumps({"kind": "namespace-marker", "sha256": hashlib.sha256(raw).hexdigest(), "marker": value, "owner_current": current}))
else:
    print(json.dumps({"kind": "namespace-marker", "exists": False}))
for attempt in sorted(control.glob("namespace-*")):
    if attempt.name == namespace.CONTROL_LOCK_NAME:
        continue
    namespace._private_directory(attempt, parent=control)
    entries = [{"name": p.name, "directory": p.is_dir(), "symlink": p.is_symlink(), "size": p.lstat().st_size} for p in sorted(attempt.iterdir())]
    report = None
    if (attempt / "result.json").exists():
        report_raw = namespace._private_file(attempt / "result.json", maximum=65536)
        print(json.dumps({"kind": "namespace-report-metadata", "bytes": len(report_raw), "sha256": hashlib.sha256(report_raw).hexdigest()}))
        report = namespace._strict_object(report_raw)
        report = {key: report.get(key) for key in ("attempt_id", "status", "cleanup_complete", "assertions", "error_type", "failure_diagnostic", "parent_netns_inode", "child_netns_inode", "redis_authenticated_ping", "redis_identity_sha256", "manager_identity_sha256")}
    print(json.dumps({"kind": "namespace-attempt", "name": attempt.name, "entries": entries, "report": report}))
    if (attempt / "child.log").exists():
        child_raw = namespace._private_file(attempt / "child.log", maximum=1024 * 1024)
        fixed_labels = [label for label in (b"unshare", b"Operation not permitted", b"Permission denied", b"failed to execute", b"uid_map", b"setgroups", b"shared libraries", b"Traceback", b"ModuleNotFoundError", b"No such file", b"ValueError", b"RuntimeError", b"mprotect", b"ip:") if label in child_raw]
        print(json.dumps({"kind": "namespace-child-log-classification", "bytes": len(child_raw), "sha256": hashlib.sha256(child_raw).hexdigest(), "known_safe_labels": [label.decode("ascii") for label in fixed_labels], "messages_included": False}))
        for line in child_raw.splitlines():
            if line.startswith(b"{"):
                result = namespace._strict_object(line, maximum=65536)
                if result.get("status") == "BLOCKED":
                    print(json.dumps({"kind": "namespace-child-error-type", "error_type": result.get("error_type"), "diagnostic": result.get("diagnostic"), "messages_included": False}))
matches = []
for proc in Path("/proc").iterdir():
    if not proc.name.isdecimal():
        continue
    try:
        command = (proc / "cmdline").read_bytes()
        if not any(token in command for token in (b"deploy.phase1.namespace", b"deploy.phase1.manager", b"deploy.phase1.acceptance", b"deploy.phase1.worker")):
            continue
        ident = asdict(life._identity(int(proc.name)))
        if ident["uid"] == os.getuid():
            matches.append(ident)
    except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
        continue
print(json.dumps({"kind": "same-uid-p10-process-identities", "identities": matches}))
for profile in ("main", "clean"):
    services = gateway.RUNTIME / ("p10-" + profile) / "services"
    for action in ("demo", "reset-sentinel-seed", "reset-boundary-probes", "reset-sentinel-audit", "reset-demo"):
        logs = sorted(services.glob("action-" + action + "-*.log"), key=lambda p: p.stat().st_mtime)[-1:]
        for path in logs:
            raw = life._private_file(path, maximum=1024 * 1024)
            text = raw.decode("utf-8", errors="replace")
            frames = [{"file": Path(file).name, "line": int(line), "function": function} for file, line, function in re.findall(r'File "([^"\n]+)", line ([0-9]+), in ([^\n]+)', text)]
            blocked = []
            for line in text.splitlines():
                if line.startswith("{"):
                    val = json.loads(line)
                    if isinstance(val, dict) and val.get("status") == "BLOCKED":
                        blocked.append({"error_type": val.get("error_type"), "diagnostic": val.get("diagnostic")})
            safe_labels = [label for label in ("asyncio.run() cannot be called from a running event loop", "was never awaited", "Traceback", "RuntimeError", "SAFE") if label in text]
            print(json.dumps({"kind": "action-log", "profile": profile, "action": action, "bytes": len(raw), "frames": frames[-12:], "blocked": blocked, "known_safe_labels": safe_labels, "messages_included": False}))
from native.core.launcher import PRIVATE_ROOT
# Read only the locked component's public source to verify its actual role.
component = gateway.RUNTIME.parent / "framework/p08-stage/project/web/node_modules/naive-ui/es/checkbox/src/Checkbox.mjs"
if component.is_file():
    source = component.read_text(encoding="utf-8")
    lines = source.splitlines()
    matches = [i for i, line in enumerate(lines) if "aria-checked" in line or "role:" in line or 'role=' in line]
    for i in matches:
        print(json.dumps({"kind": "naive-checkbox-role-source", "lines": lines[max(0, i - 3):i + 5]}))
for profile in ("main", "clean"):
    parent = gateway.RUNTIME / ("application-p10-" + profile) / "p10-demo-observations"
    if not parent.exists():
        continue
    paths = sorted(parent.glob("*/create/browser-observation.json"), key=lambda p: p.stat().st_mtime)[-1:]
    for path in paths:
        raw = life._private_file(path, maximum=1024 * 1024)
        value = json.loads(raw)
        failures = [item.get("name") for item in value.get("assertions", []) if item.get("passed") is False]
        print(json.dumps({"kind": "browser-failure-observation", "profile": profile, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "status": value.get("status"), "assertion_count": len(value.get("assertions", [])), "failed_assertions": failures, "errors": value.get("errors", []), "run_count": len(value.get("run_ids", [])), "dataset_count": len(value.get("dataset_ids", [])), "overlapping_interfaces": {re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "{run}", key): count for key, count in value.get("max_outstanding_by_interface", {}).items() if count > 1}}))
if marker.exists():
    attempt_path = control / ("namespace-" + namespace._strict_object(namespace._private_file(marker, maximum=4096))["attempt_id"])
    pidfile = attempt_path / "redis.pid"
    if pidfile.exists():
        redis_pid = int(namespace._private_file(pidfile, maximum=16).strip())
        try:
            redis_identity = asdict(life._identity(redis_pid))
            print(json.dumps({"kind": "attempt-private-redis", "identity": redis_identity, "current_command": (Path("/proc") / str(redis_pid) / "cmdline").read_bytes().decode("utf-8").replace("\u0000", " ").strip()}))
        except (FileNotFoundError, ProcessLookupError):
            print(json.dumps({"kind": "attempt-private-redis", "pid": redis_pid, "exists": False}))
if PRIVATE_ROOT.exists():
    life._private_tree(PRIVATE_ROOT, boundary=PRIVATE_ROOT.parent)
    for item in sorted(PRIVATE_ROOT.glob("task-*")):
        life._private_tree(item, boundary=PRIVATE_ROOT)
        names = [{"name": p.name, "size": p.lstat().st_size, "directory": p.is_dir(), "symlink": p.is_symlink()} for p in sorted(item.iterdir())]
        print(json.dumps({"kind": "native-task-metadata", "name": item.name, "entries": names}))
    cwd_matches = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            cwd = Path(os.readlink(proc / "cwd"))
            if cwd.is_relative_to(PRIVATE_ROOT):
                ident = asdict(life._identity(int(proc.name)))
                cwd_matches.append(ident)
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
            continue
    print(json.dumps({"kind": "native-task-process-identities", "identities": cwd_matches}))
