"""Release completed failed measurement after exact native fixture cleanup."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
path = ROOT / ".plan/claims/measurement.lock"
owner = json.loads((path / "owner.json").read_text(encoding="utf-8"))
assert owner["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and owner["plan_id"] == "P07"
assert sorted(p.name for p in path.iterdir()) == ["owner.json"]
assert owner["started_at"] == "2026-10-03T06:33:19.588059+00:00"
raw_path = ".plan/evidence/raw/P07/20261003T063636-7cee830661d3/P07-G05.json"
raw = json.loads((ROOT / raw_path).read_text(encoding="utf-8"))
assert raw["status"] == "FAIL" and raw["exit_code"] == 1 and raw["finished_at"]
assert raw["report"]["assertions"] == 86 and raw["report"]["skipped"] == 0
cleanup_path = ".plan/reviews/P07-G05-native-fixture-cleanup.json"
cleanup = json.loads((ROOT / cleanup_path).read_text(encoding="utf-8"))
assert all(cleanup[k] for k in ("no_nonterminal_runs", "no_active_lease", "worker_lock_free", "no_live_controlled_workspace_processes"))
assert json.loads((ROOT / ".plan/evidence/P07.json").read_text(encoding="utf-8"))["status"] == "BLOCKED"
record = {"status": "FOCUSED_GATE_FAILED_NATIVE_WORKER_IDENTITY", "raw": raw_path, "cleanup": cleanup_path,
    "observed": "Actual curl120 timeout conjunct passed before full native worker identity mismatch; cleanup initially refused. Later exact fixture metadata proved all4 Runs terminal, no active lease, no live controlled workspace process and free worker lock.",
    "root_cause_proven": False, "production_source_changed": False, "plan_status": "BLOCKED", "measurement_released": True}
(ROOT / ".plan/changes/P07-focused-native-worker-identity.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
(path / "owner.json").unlink()
path.rmdir()
print(json.dumps({"released": "measurement", "retained": "P07", "full_plan_status": "BLOCKED"}))
