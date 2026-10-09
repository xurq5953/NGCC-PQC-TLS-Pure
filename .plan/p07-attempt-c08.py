"""Root metadata for the observed persisted Attempt precision correction."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
RECORD = ROOT / ".plan/changes/P07-C08-attempt-timestamp-precision.json"
DIAG = ".plan/reviews/P07-G05-fourth-recovery-actual-diagnostic.json"
FILES = ("app/business/pqc/business/repository.py", "tests/runs/test_attempt_timestamp_recovery.py")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def owned(name, plan):
    path = ROOT / f".plan/claims/{name}.lock"
    claim = read(path / "owner.json")
    assert claim["agent_session"] == OWNER and claim["plan_id"] == plan
    assert sorted(p.name for p in path.iterdir()) == ["owner.json"]
    return path


def release(name, plan):
    path = owned(name, plan)
    (path / "owner.json").unlink()
    path.rmdir()


parser = argparse.ArgumentParser()
parser.add_argument("action", choices=("record", "unit", "claim", "complete", "freeze"))
parser.add_argument("--passed", type=int)
parser.add_argument("--duration", type=float)
args = parser.parse_args()
now = datetime.now(timezone.utc).isoformat()
owned("P07", "P07")
measurement = ROOT / ".plan/claims/measurement.lock"
if args.action == "record":
    assert not RECORD.exists()
    evidence = read(ROOT / ".plan/evidence/P07.json")
    assert evidence["status"] == "BLOCKED"
    assert [g["id"] for g in evidence["gates"] if g["status"] != "PASS"] == ["P07-G05", "P07-G06", "P07-G07"]
    assert evidence["gates"][4]["log"] == ".plan/evidence/raw/P07/20261003T081726-d9cdf8e07e66/P07-G05.json"
    diag = read(ROOT / DIAG)
    assert diag["timestamp_delta_microseconds"] == 221805 and diag["other_immutable_fields_equal"]
    assert diag["run_id"] == "cce7ca18-5e87-4aef-a23b-404a0f9805e8" and diag["no_mutation"]
    release("measurement", "P07")
    failure = {"plan_id": "P07", "recorded_at": now, "status": "FULL_FORMAL_FAILED_RECOVERY_PRECISION_REPAIR_PENDING",
        "raw_root": ".plan/evidence/raw/P07/20261003T081726-d9cdf8e07e66", "diagnostic": DIAG,
        "gate_assertions": {g["id"]: g["assertions"] for g in evidence["gates"]},
        "failure": "G05 crash recovery immutable Attempt time mismatch; G06/G07 precondition-blocked",
        "actual_time_loss_microseconds": 221805, "real_curl_timeout_and_native_crash_checks": "passed within this failed G05, not a Plan PASS",
        "measurement_released": True, "P07_retained": True}
    write(ROOT / ".plan/changes/P07-fourth-full-failure.json", failure)
    write(RECORD, {"plan_id": "P07", "responsible_upstream": ["P06"], "affected_plans": ["P06", "P07"],
        "recorded_at": now, "status": "SOURCE_UNIT_REVIEW_AND_P06_REGRESSION_PENDING", "files": list(FILES),
        "actual_diagnostic": DIAG, "source_review": ".plan/reviews/P07-recovery-attempt-source-review.json",
        "change": "Serialize only persisted Attempt timestamps with full microsecond precision, preserving the exact immutable time comparison and bank outcome authority.",
        "schema_version": "1.0.0", "schema_changes": [], "migration_changes": [],
        "unchanged": ["all immutable correlation checks", "no retries/resend", "network timeout120/run600/native30", "bank acceptance CAS"],
        "upstream_revalidation": {}})
    with (ROOT / ".plan/handoffs/P07.md").open("a", encoding="utf-8") as stream:
        stream.write(f"\n## Fourth full revalidation {now}\n\nFour gates PASS, G05 FAIL112, G06/G07 precondition-blocked3 each. Raw `{failure['raw_root']}` retained. Exact owned crash Run `{diag['run_id']}` is RUNNING with SENT Attempt; persisted started_at has221805 microseconds lost by seconds-only DTO. Other immutable fields match. Actual curl28 timeout and native SIGKILL checks passed, but fullP07 is BLOCKED. Root released completed measurement, retainsP07, and performs minimalP06 C08 precision repair and exact-owned recovery without resend.\n")
    plan = ctl.plan_for("P06")
    assert not (ROOT / ".plan/claims/P06.lock").exists()
    claim = ROOT / ".plan/claims/P06.lock"
    claim.mkdir()
    write(claim / "owner.json", {"agent_session": OWNER, "plan_id": "P06", "started_at": now,
        "purpose": "P07 observed immutable Attempt precision C08 upstream repair", "work_roots": ["app/business/pqc/business"],
        "base_source_digest": ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)})
elif args.action == "unit":
    assert not measurement.exists() and args.passed > 263 and args.duration > 0
    value = read(RECORD)
    review = ".plan/reviews/P07-attempt-precision-final-review.json"
    assert read(ROOT / review)["findings"] == []
    value["independent_review"] = review
    value["unit_validation"] = {"command": "python .plan/wsl-run.py runs unit", "exit_code": 0, "passed": args.passed,
        "skipped": 0, "duration_seconds": args.duration, "recorded_at": now}
    value["unit_source_files_sha256"] = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in FILES}
    value["status"] = "UNIT_REVIEW_PASS_P06_REGRESSION_PENDING"
    write(RECORD, value)
elif args.action == "claim":
    owned("P06", "P06")
    assert not measurement.exists()
    value = read(RECORD)
    assert value["unit_validation"]["exit_code"] == 0
    assert value["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in FILES}
    measurement.mkdir()
    write(measurement / "owner.json", {"agent_session": OWNER, "plan_id": "P06", "started_at": now,
        "purpose": "Serial full P06 Attempt precision C08 regression",
        "source_snapshot": ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P06"), ctl.INDEX)})
elif args.action == "complete":
    owned("P06", "P06")
    owned("measurement", "P06")
    states = ctl.router.inspect(ROOT, ctl.INDEX)["plans"]
    completed = {p["id"]: p for p in states if p["status"] == "PASS"}
    result, reasons = ctl.router.check_evidence(ROOT, ctl.plan_for("P06"), ctl.INDEX, completed)
    assert result == "PASS", reasons
    evidence = read(ROOT / ".plan/evidence/P06.json")
    value = read(RECORD)
    value["upstream_revalidation"]["P06"] = {"status": "PASS", "evidence_sha256": ctl.router.sha_file(ROOT / ".plan/evidence/P06.json"),
        "tested_at": evidence["tested_at"], "assertions": sum(g["assertions"] for g in evidence["gates"]), "skipped": 0,
        "raw_logs": [g["log"] for g in evidence["gates"]]}
    value["status"] = "P06_FULL_PASS_P07_PENDING"
    write(RECORD, value)
    with (ROOT / ".plan/handoffs/P06.md").open("a", encoding="utf-8") as stream:
        stream.write(f"\n## Attempt precision C08 closure {now}\n\nPreserved persisted Attempt started_at/ended_at microseconds; strict immutable correlation check unchanged. FullP06 PASS {value['upstream_revalidation']['P06']['assertions']} assertions,0skips. Evidence SHA `{value['upstream_revalidation']['P06']['evidence_sha256']}`. Change `.plan/changes/P07-C08-attempt-timestamp-precision.json`; exact-owned recovery and fullP07 remain pending.\n")
    release("measurement", "P06")
    release("P06", "P06")
elif args.action == "freeze":
    assert not measurement.exists() and not (ROOT / ".plan/claims/P06.lock").exists()
    states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
    assert all(states[p]["status"] == "PASS" for p in ("P01", "P02", "P03", "P04", "P05", "P06"))
    value = read(RECORD)
    assert value["upstream_revalidation"]["P06"]["evidence_sha256"] == ctl.router.sha_file(ROOT / ".plan/evidence/P06.json")
    assert value["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in FILES}
    assert read(ROOT / value["independent_review"])["findings"] == []
    cleanup = read(ROOT / ".plan/reviews/P07-fourth-failure-owned-recovery-cleanup.json")
    assert cleanup["no_nonterminal_runs"] and cleanup["no_active_lease"] and cleanup["marker_removed"] and cleanup["no_resend"]
    measurement.mkdir()
    write(measurement / "owner.json", {"agent_session": OWNER, "plan_id": "P07", "started_at": now,
        "purpose": "Full P07 validation after preserved Attempt precision and exact-owned cleanup",
        "source_snapshot": ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P07"), ctl.INDEX)})
print(json.dumps({"action": args.action, "record": RECORD.relative_to(ROOT).as_posix()}))
