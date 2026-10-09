"""One root-owned recovery through the fixed guarded clean-profile reset."""
import json
import os
from pathlib import Path

from deploy.phase1 import lifecycle, manager, namespace
from profiles.tls import gateway

ROOT = Path(__file__).resolve().parents[1]
destination = ROOT / ".plan/changes/P10-browser-dataset-recovery.json"
assert not destination.exists()
assert os.getuid() == os.geteuid() == 1000 and Path.cwd() == ROOT
claim = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text())
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P10"
assert not (manager.CONTROL / namespace.CONTROL_LOCK_NAME).exists()
assert not manager.MARKER.exists() and not manager.SOCKET.exists()
checks = namespace.Checks()
baseline = namespace._stable_baseline(lifecycle, checks)
started = manager.start("clean")
owner = manager._read_manager_owner()
assert owner["profile_id"] == "clean" and started["status"] == "running"
reset_result = None
try:
    reset_result = manager.request("reset-demo", yes_test_data=True)
    assert reset_result["status"] == "RESET" and reset_result["profile_id"] == "clean"
finally:
    current = manager._read_manager_owner()
    assert current == owner
    stopped = manager.request("stop-demo")
    assert stopped["status"] == "stopped"
assert not manager.MARKER.exists() and not manager.SOCKET.exists()
namespace._verify_baseline(lifecycle, baseline, checks)
result = {"status": "GUARDED_CLEAN_PROFILE_RECOVERED_NOT_ACCEPTANCE", "reset": reset_result, "original_listener_identities_preserved": True, "assertions": checks.count}
destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result))
