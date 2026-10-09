"""Root-reviewed fixed bridge for preserving the exact native recovery inventory."""
from pathlib import Path
import hashlib
import importlib.util
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
claim = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text())
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P10"
spec = importlib.util.spec_from_file_location("p10_native_recovery_reviewed", ROOT / ".plan/prep/p10-native-recovery.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
record = ROOT / ".plan/changes/P10-native-recovery-inspection.json"
assert sys.argv[1:] in (["inspect"], ["retire"])
if sys.argv[1] == "inspect":
    assert not record.exists()
    result = module._inspect()
    record.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
else:
    expected = json.loads(record.read_text(encoding="utf-8"))
    assert expected["status"] == "INSPECTED_NOT_ACCEPTANCE" and expected["task_directory_count"] == 15
    _directory, _value, raw = module._read_inventory(expected["inventory_id"])
    assert hashlib.sha256(raw).hexdigest() == expected["inventory_sha256"]
    result = module._retire(expected["inventory_id"])
    assert result["inventory_sha256"] == expected["inventory_sha256"]
    (ROOT / ".plan/changes/P10-native-recovery-completed.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result))
