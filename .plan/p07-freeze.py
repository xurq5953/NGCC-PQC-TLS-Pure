"""Root-owned measurement claim for a complete P07 revalidation."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
claim = ROOT / ".plan/claims/P07.lock"
owner = json.loads((claim / "owner.json").read_text())
assert owner["agent_session"] == OWNER and owner["plan_id"] == "P07"
assert sorted(p.name for p in claim.iterdir()) == ["owner.json"]
states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
assert all(states[p]["status"] == "PASS" for p in ("P01", "P02", "P03", "P04", "P05", "P06"))
clock_record = json.loads((ROOT / ".plan/changes/P07-C08-curl-deadline-clock.json").read_text(encoding="utf-8"))
assert json.loads((ROOT / clock_record["independent_review"]).read_text(encoding="utf-8"))["findings"] == []
assert clock_record["unit_source_files_sha256"] == {
    name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in clock_record["files"]}
assert all(clock_record["upstream_revalidation"][p]["evidence_sha256"] ==
    ctl.router.sha_file(ROOT/f".plan/evidence/{p}.json") for p in ("P03", "P06", "P04", "P05"))
review = ROOT / ".plan/reviews/P07-artifact-final-acceptance.json"
assert review.is_file()
review_value = json.loads(review.read_text())
assert review_value["findings"] == []
native_review = ROOT / ".plan/reviews/P07-native-crash-stimulus-final-review.json"
assert json.loads(native_review.read_text(encoding="utf-8"))["findings"] == []
boundary_review = ROOT / ".plan/reviews/P07-native-boundary-and-timeout-monitor-review.json"
assert json.loads(boundary_review.read_text(encoding="utf-8"))["findings"] == []
native_record = ROOT / ".plan/changes/P07-C08-native-crash-stimulus.json"
native_value = json.loads(native_record.read_text())
unit = native_value["unit_validation"]
assert unit["command"] == "python .plan/wsl-run.py runs unit" and unit["exit_code"] == 0
assert type(unit["passed"]) is int and unit["passed"] >= 201 and unit["skipped"] == 0
assert clock_record["unit_validation"]["passed"] == unit["passed"] and clock_record["unit_validation"]["exit_code"] == 0
assert native_value["unit_source_files_sha256"] == {
    name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    for name in native_value["files"]
}
registration = json.loads((ROOT / ".plan/changes/P07-C08-test-worker-registration.json").read_text(encoding="utf-8"))
assert json.loads((ROOT / registration["independent_review"]).read_text(encoding="utf-8"))["findings"] == []
assert registration["unit_validation"] == unit
assert registration["unit_source_files_sha256"] == {
    name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in registration["files"]}
snapshot = ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P07"), ctl.INDEX)
measurement = ROOT / ".plan/claims/measurement.lock"
assert not measurement.exists()
measurement.mkdir()
(measurement / "owner.json").write_text(json.dumps({
    "agent_session": OWNER, "plan_id": "P07",
    "started_at": datetime.now(timezone.utc).isoformat(),
    "purpose": "Complete P07 real-chain validation after upstream C08 closure",
    "source_snapshot": snapshot,
}, indent=2) + "\n")
record = ROOT / ".plan/changes/P07-C08-artifact-resource-ids.json"
value = json.loads(record.read_text())
value["status"] = "UNIT_AND_INDEPENDENT_REVIEW_COMPLETE_FORMAL_PENDING"
value["unit_validation"] = unit
value["independent_review"] = ".plan/reviews/P07-artifact-final-acceptance.json"
value["result_bytes"] = "One read; the identical DB-verified bytes are returned, preventing a second-read replacement race"
record.write_text(json.dumps(value, indent=2) + "\n")
native_value["status"] = "UNIT_AND_INDEPENDENT_REVIEW_COMPLETE_FULL_FORMAL_PENDING"
native_value["independent_review"] = ".plan/reviews/P07-native-crash-stimulus-final-review.json"
native_value["boundary_and_monitor_review"] = ".plan/reviews/P07-native-boundary-and-timeout-monitor-review.json"
native_record.write_text(json.dumps(native_value, indent=2) + "\n")
print(json.dumps({"claimed": "measurement", "plan": "P07", "source_frozen": True}))
