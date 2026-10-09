"""Preserve this full run's paired-clock observation without claiming PASS."""
from datetime import datetime
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
claim = json.loads((ROOT/".plan/claims/measurement.lock/owner.json").read_text(encoding="utf-8"))
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P07"
source = ROOT/".plan/reviews/P07-curl-timeout-process-observation.json"
raw = source.read_bytes()
observed = json.loads(raw)
assert observed["status"] == "OWNED_CHILD_GONE" and observed["samples"]
assert datetime.fromisoformat(observed["first_observed_at"]) > datetime.fromisoformat(claim["started_at"])
assert all("raw_seconds_from_first_seen" in item for item in observed["samples"])
destination = ROOT/".plan/reviews/P07-clock-aligned-full-curl-observation.json"
assert not destination.exists()
destination.write_bytes(raw)
record = ROOT/".plan/changes/P07-C08-curl-deadline-clock.json"
value = json.loads(record.read_text(encoding="utf-8"))
value["actual_paired_clock_observation"] = {
    "artifact": str(destination.relative_to(ROOT)).replace("\\", "/"),
    "sha256": hashlib.sha256(raw).hexdigest(), "run_id": observed["run_id"],
    "monotonic_seconds_from_first_seen_to_gone": observed["gone_seconds_from_first_seen"],
    "raw_seconds_from_first_seen_to_gone": observed["gone_raw_seconds_from_first_seen"],
    "limits": "First observation starts after child launch; neither exact timer origin nor exit code is inferred from process disappearance. G05 must independently check natural curl28 and UNKNOWN."
}
record.write_text(json.dumps(value, indent=2)+"\n", encoding="utf-8")
print(json.dumps({"paired_clock_observation_preserved": True, "formal_pass_claimed": False}))
