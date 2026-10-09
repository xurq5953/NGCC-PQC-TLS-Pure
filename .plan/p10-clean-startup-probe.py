"""Real isolated clean startup, deliberately stops before browser/business demo."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from deploy.phase1 import lifecycle, manager, namespace
from profiles.tls import gateway

ROOT = Path(__file__).resolve().parents[1]
if sys.argv[1:] == ["__child"]:
    class StartupReachedDemo(RuntimeError):
        pass

    real_request = manager.request
    def request(action, **kwargs):
        if action == "demo":
            raise StartupReachedDemo("diagnostic ends before business operations")
        return real_request(action, **kwargs)
    manager.request = request
    namespace._child()
else:
    assert not sys.argv[1:]
    assert os.getuid() == os.geteuid() == 1000 and Path.cwd() == ROOT
    claim = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text())
    assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
    checks = namespace.Checks()
    baseline = namespace._stable_baseline(lifecycle, checks)
    control = namespace._control_root(gateway)
    attempt_id = uuid4().hex
    marker, marker_payload = namespace._acquire_control_marker(control, lifecycle, attempt_id)
    attempt = namespace._private_attempt(control, attempt_id)
    owner = manager._read_manager_owner()
    assert owner["profile_id"] == "main"
    assert manager.request("stop-demo")["status"] == "stopped"
    deadline = namespace._raw_now() + 300
    environment = namespace._child_environment(ROOT, os.stat("/proc/self/ns/net").st_ino, os.getpid(), attempt, attempt_id, deadline)
    child = subprocess.Popen([str(namespace.UNSHARE), "--keep-caps", "--user", "--map-current-user", "--net", "--", str(gateway.RUNTIME.parent / "framework/venv/bin/python"), "-B", str(Path(__file__).resolve()), "__child"], cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, start_new_session=True, umask=0o077)
    stdout, stderr = child.communicate(timeout=200)
    assert not stdout and not stderr
    report = namespace._read_child_report(attempt / "result.json", attempt, control)
    assert report["cleanup_complete"] is True
    namespace._require_parent_owner(lifecycle, marker, marker_payload)
    namespace._verify_baseline(lifecycle, baseline, checks)
    namespace._restore_main(manager, lifecycle, baseline, checks, deadline)
    namespace._release_control_marker(marker, marker_payload)
    print(json.dumps({"formal_p10_pass": False, "attempt_id": attempt_id, "reached_demo_without_running_it": report["error_type"] == "StartupReachedDemo", "cleanup_complete": report["cleanup_complete"], "failure_diagnostic": report["failure_diagnostic"], "child_assertions": report["assertions"], "main_restored": True, "business_demo_called": False}))
