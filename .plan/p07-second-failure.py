"""Record the completed third full P07 failure; release only root measurement."""
from datetime import datetime, timezone
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
evidence = json.loads((ROOT / ".plan/evidence/P07.json").read_text(encoding="utf-8"))
assert evidence["status"] == "BLOCKED" and len(evidence["gates"]) == 7
assert [g["id"] for g in evidence["gates"] if g["status"] != "PASS"] == ["P07-G05"]
assert evidence["gates"][4]["log"] == ".plan/evidence/raw/P07/20261003T071232-a1e89dfbc20b/P07-G05.json"
diag_path = ".plan/reviews/P07-G05-third-full-timeout-actual-diagnostic.json"
diag = json.loads((ROOT / diag_path).read_text(encoding="utf-8"))
assert diag["run_id"] == "a5a5430d-faf0-4cfd-9505-bfb897aff65b"
assert diag["transport"]["curl_exit_code"] == -15
assert diag["attempts"][0]["state"] == "UNKNOWN" and diag["counts"]["accepted"] == 100
assert diag["no_mutation"] and diag["no_resend"]
for name in ("P07", "measurement"):
    path = ROOT / f".plan/claims/{name}.lock"
    claim = json.loads((path / "owner.json").read_text(encoding="utf-8"))
    assert claim["agent_session"] == OWNER and claim["plan_id"] == "P07"
    assert sorted(p.name for p in path.iterdir()) == ["owner.json"]
measurement = ROOT / ".plan/claims/measurement.lock"
(measurement / "owner.json").unlink()
measurement.rmdir()
now = datetime.now(timezone.utc).isoformat()
record = {
    "plan_id": "P07", "status": "FULL_FORMAL_FAILED_DIAGNOSIS_IN_PROGRESS",
    "recorded_at": now, "tested_at": evidence["tested_at"],
    "raw_root": ".plan/evidence/raw/P07/20261003T071232-a1e89dfbc20b",
    "gate_assertions": {g["id"]: g["assertions"] for g in evidence["gates"]},
    "failed_gates": ["P07-G05"], "diagnostic": diag_path,
    "observed": {"curl_exit_code": -15, "attempt_state": "UNKNOWN", "accepted": 100},
    "clock_probe": ".plan/reviews/P07-clock-source-actual-probe.json",
    "binary_clock_proof": ".plan/reviews/P07-frozen-curl-clock-build-proof.json",
    "unproven": "Per-failed-child RAW origin/delta was not measured; clock domain divergence is demonstrated independently.",
    "scope_policy": "No expectation, timeout, retry or source change yet; preserve current source and full failure evidence.",
    "claims": "Root released its completed measurement; P07 stage remains owned for diagnosis. P08/P09 are not started."
}
(ROOT / ".plan/changes/P07-third-full-failure.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
with (ROOT / ".plan/handoffs/P07.md").open("a", encoding="utf-8") as stream:
    stream.write(f"\n## Third full revalidation {now}\n\nSeven gates executed: six PASS, G05 FAIL (73 assertions; frozen curl was stopped with -15 instead of natural28). Raw `.plan/evidence/raw/P07/20261003T071232-a1e89dfbc20b/`, actual diagnostic `{diag_path}`. Owned Run retains100 accepted and one UNKNOWN Attempt, no resend. Read-only clock probe measuresMONOTONIC6.365s versusRAW5.955s; actual linked libcurl disassembly selectsRAW first while parent wait selectsMONOTONIC. Exact per-child RAW clock offset is still unmeasured. Root released measurement and retainsP07 for source repair and affected upstream closure; no partial-planPASS.\n")
print(json.dumps({"plan": "P07", "status": "BLOCKED", "released": "measurement", "retained": "P07"}))
