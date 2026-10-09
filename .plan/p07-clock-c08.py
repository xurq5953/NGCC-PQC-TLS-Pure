"""Root-owned metadata for the minimal curl clock-domain correction."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
RECORD = ROOT / ".plan/changes/P07-C08-curl-deadline-clock.json"
PLANS = ("P03", "P06", "P04", "P05")

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

def owned(name):
    claim = ROOT / f".plan/claims/{name}.lock"
    value = read(claim / "owner.json")
    assert value["agent_session"] == OWNER and value["plan_id"] == name
    assert sorted(p.name for p in claim.iterdir()) == ["owner.json"]
    return claim

def release(name):
    claim = owned(name)
    (claim / "owner.json").unlink()
    claim.rmdir()

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=("record", "claim", "complete", "unit"))
parser.add_argument("--plan", choices=PLANS)
parser.add_argument("--passed", type=int)
parser.add_argument("--duration", type=float)
args = parser.parse_args()
now = datetime.now(timezone.utc).isoformat()
owned("P07")
measurement = ROOT / ".plan/claims/measurement.lock"
if args.action != "complete":
    assert not measurement.exists()
if args.action == "record":
    assert not RECORD.exists()
    write(RECORD, {
        "plan_id": "P07", "responsible_upstream": ["P03", "P05"],
        "status": "SOURCE_REPAIR_UNIT_AND_UPSTREAM_CLOSURE_PENDING", "recorded_at": now,
        "files": ["native/core/process_control.py", "app/business/pqc/transport/client.py", "tests/runs/test_deadline_clock.py"],
        "change": "Internal wait deadline clock defaults to MONOTONIC; only the frozen Linux curl caller uses CLOCK_MONOTONIC_RAW. Cleanup remains MONOTONIC. No configurable clock, retries or timeout changes.",
        "actual_clock_probe": ".plan/reviews/P07-clock-source-actual-probe.json",
        "actual_curl_binary_proof": ".plan/reviews/P07-frozen-curl-clock-build-proof.json",
        "source_design_review": ".plan/reviews/P07-clock-domain-repair-source-review.json",
        "failed_raw_root": ".plan/evidence/raw/P07/20261003T071232-a1e89dfbc20b",
        "causal_limit": "Current clock-domain divergence is verified; paired full-interval RAW timing was not captured for the failed child.",
        "network_timeout_s": 120, "process_watchdog_s": 125,
        "unchanged": ["contract1.0.0", "connect10", "run600", "native30", "UNKNOWN/no resend", "G05 real curl28 expectation"],
        "affected_plans": [*PLANS, "P07"], "schema_changes": [], "upstream_revalidation": {},
        "independent_review": ".plan/reviews/P07-deadline-clock-final-review.json",
    })
    old = ROOT / ".plan/changes/P07-C08-curl-exit-grace.json"
    prior = read(old)
    prior["superseding_diagnostic"] = str(RECORD.relative_to(ROOT)).replace("\\", "/")
    prior["historical_inference_status"] = "The original generic two-second HTTPS shutdown explanation was not supported; current linked libcurl RAW versus parent MONOTONIC is verified. Historical failed evidence retained."
    write(old, prior)
elif args.action == "unit":
    assert args.passed >= 251 and args.duration > 0
    value = read(RECORD)
    assert read(ROOT / value["independent_review"])["findings"] == []
    value["unit_validation"] = {"command": "python .plan/wsl-run.py runs unit", "exit_code": 0, "passed": args.passed, "skipped": 0, "duration_seconds": args.duration, "recorded_at": now}
    value["unit_source_files_sha256"] = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in value["files"]}
    value["status"] = "UNIT_AND_REVIEW_PASS_UPSTREAM_CLOSURE_PENDING"
    write(RECORD, value)
elif args.action == "claim":
    assert args.plan
    value = read(RECORD)
    assert value["unit_validation"]["exit_code"] == 0
    assert value["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in value["files"]}
    assert read(ROOT / value["independent_review"])["findings"] == []
    assert not any((ROOT/f".plan/claims/{p}.lock").exists() for p in PLANS)
    states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
    plan = ctl.plan_for(args.plan)
    assert all(states[p]["status"] == "PASS" for p in plan["depends_on"])
    claim = ROOT/f".plan/claims/{args.plan}.lock"
    claim.mkdir()
    write(claim/"owner.json", {"agent_session": OWNER, "plan_id": args.plan, "started_at": now,
        "purpose": "P07 clock-domain C08 affected upstream regression", "work_roots": plan["scope_keys"],
        "base_source_digest": ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)})
    measurement.mkdir()
    write(measurement/"owner.json", {"agent_session": OWNER, "plan_id": args.plan,
        "started_at": now, "purpose": "Serial affected upstream clock-domain regression",
        "source_snapshot": ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)})
elif args.action == "complete":
    assert args.plan
    owned(args.plan)
    measurement_owner = read(measurement / "owner.json")
    assert measurement_owner["agent_session"] == OWNER and measurement_owner["plan_id"] == args.plan
    assert sorted(p.name for p in measurement.iterdir()) == ["owner.json"]
    plan = ctl.plan_for(args.plan)
    states = ctl.router.inspect(ROOT, ctl.INDEX)["plans"]
    completed = {p["id"]: p for p in states if p["status"] == "PASS"}
    result, reasons = ctl.router.check_evidence(ROOT, plan, ctl.INDEX, completed)
    assert result == "PASS", reasons
    evidence = read(ROOT/f".plan/evidence/{args.plan}.json")
    value = read(RECORD)
    value["upstream_revalidation"][args.plan] = {"status": "PASS", "tested_at": evidence["tested_at"],
        "evidence_sha256": ctl.router.sha_file(ROOT/f".plan/evidence/{args.plan}.json"),
        "assertions": sum(g["assertions"] for g in evidence["gates"]), "skipped": 0,
        "raw_logs": [g["log"] for g in evidence["gates"]]}
    write(RECORD, value)
    release(args.plan)
    (measurement / "owner.json").unlink()
    measurement.rmdir()
print(json.dumps({"action": args.action, "plan": args.plan, "record": str(RECORD.relative_to(ROOT)).replace("\\", "/")}))
