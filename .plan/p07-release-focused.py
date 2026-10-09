"""Release root's completed focused measurement without promoting failed evidence."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / ".plan/claims/measurement.lock"
owner = json.loads((path / "owner.json").read_text(encoding="utf-8"))
assert owner["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and owner["plan_id"] == "P07"
assert sorted(p.name for p in path.iterdir()) == ["owner.json"]
raw = json.loads((ROOT / ".plan/evidence/raw/P07/20261003T061020-c72c009acc0b/P07-G05.json").read_text(encoding="utf-8"))
assert raw["status"] == "FAIL" and raw["exit_code"] == 1 and raw["finished_at"]
assert raw["report"]["assertions"] == 90 and raw["report"]["skipped"] == 0
diag = json.loads((ROOT / ".plan/reviews/P07-G05-focused-timeout-actual-diagnostic.json").read_text(encoding="utf-8"))
assert diag["transport"]["curl_exit_code"] == 28 and diag["transport"]["outcome"] == "UNKNOWN"
assert diag["counts"]["accepted"] == 100 and diag["attempts"][0]["state"] == "UNKNOWN"
assert json.loads((ROOT / ".plan/evidence/P07.json").read_text(encoding="utf-8"))["status"] == "BLOCKED"
(path / "owner.json").unlink()
path.rmdir()
record = {"status": "FOCUSED_GATE_FAILED_NATIVE_TASK_READ_BOUNDARY", "plan_status": "BLOCKED",
    "raw": ".plan/evidence/raw/P07/20261003T061020-c72c009acc0b/P07-G05.json",
    "actual_timeout_diagnostic": ".plan/reviews/P07-G05-focused-timeout-actual-diagnostic.json",
    "observed": "Without source change, curl naturally exited28; UNKNOWN Attempt and100accepted retained. Gate then failed at the test-only native task read's wrong tls-payments boundary.",
    "not_claimed": "No native-crash PASS, no full-plan PASS, no proven explanation for preceding full-run timeout failures.",
    "planned_test_only_correction": "Use existing strict native-task reader bound to native PRIVATE_ROOT; keep full identity, sign_batch1000 and exactSIGKILL requirements.",
    "production_source_changed": False, "measurement_released": True}
(ROOT / ".plan/changes/P07-focused-native-task-boundary.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"released": "measurement", "retained": "P07", "full_plan_status": "BLOCKED"}))
