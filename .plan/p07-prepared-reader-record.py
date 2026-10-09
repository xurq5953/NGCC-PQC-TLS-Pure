"""Root metadata for the test-only prepared native task reader correction."""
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
RECORD = ROOT / ".plan/changes/P07-C08-prepared-task-read-boundary.json"
FILES = ("tests/runs/gates.py", "tests/runs/test_prepared_task_reader.py", "tests/runs/sign_crash_worker.py", "tests/runs/fixtures.py")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def owned(name):
    path = ROOT / f".plan/claims/{name}.lock"
    value = read(path / "owner.json")
    assert value["agent_session"] == OWNER and value["plan_id"] == "P07"
    assert sorted(p.name for p in path.iterdir()) == ["owner.json"]
    return path


parser = argparse.ArgumentParser()
parser.add_argument("action", choices=("record", "unit", "freeze"))
parser.add_argument("--passed", type=int)
parser.add_argument("--duration", type=float)
args = parser.parse_args()
now = datetime.now(timezone.utc).isoformat()
owned("P07")
measurement = ROOT / ".plan/claims/measurement.lock"
if args.action == "record":
    assert not RECORD.exists()
    evidence = read(ROOT / ".plan/evidence/P07.json")
    assert evidence["status"] == "BLOCKED" and len(evidence["gates"]) == 7
    assert [g["id"] for g in evidence["gates"] if g["status"] != "PASS"] == ["P07-G05"]
    log = ".plan/evidence/raw/P07/20261003T085347-10f5c1eb1421/P07-G05.json"
    assert evidence["gates"][4]["log"] == log
    failed = read(ROOT / log)
    assert failed["report"]["assertions"] == 135 and "PRIVATE_FILE_PATH" in failed["report"]["failures"][0]
    claim = owned("measurement")
    (claim / "owner.json").unlink()
    claim.rmdir()
    failure = {"plan_id": "P07", "status": "FULL_FORMAL_FAILED_TEST_READER_CORRECTION_PENDING", "recorded_at": now,
        "raw_root": ".plan/evidence/raw/P07/20261003T085347-10f5c1eb1421", "failed_gate": "P07-G05",
        "gate_assertions": {g["id"]: g["assertions"] for g in evidence["gates"]},
        "actual_failure": failed["report"]["failures"], "formal_blocker": evidence["blocker"],
        "snapshot_change": "Root dispatched the new two-case regression file after G05 failed but before G07 ended; source guard correctly rejected the overall run. No running gate imports this pytest module. Retain the complete failed raw result and freeze all source before the next full run.",
        "no_partial_PASS": True, "measurement_released": True, "P07_retained": True}
    write(ROOT / ".plan/changes/P07-fifth-full-failure.json", failure)
    write(RECORD, {"plan_id": "P07", "status": "TEST_READER_CORRECTION_UNIT_REVIEW_PENDING", "recorded_at": now,
        "responsible_plan": "P07", "affected_plans": ["P07"], "files": list(FILES),
        "change": "Prepared-window G05 reuses the existing native _read_child_task(prepared) validator instead of reading a native task with the sibling TLS runtime boundary. No boundary or assertion is relaxed.",
        "source_diagnosis": ".plan/reviews/P07-prepared-native-task-root-source-review.json", "failed_raw": log,
        "schema_version": "1.0.0", "schema_changes": [], "production_source_changes": [],
        "upstream_revalidation": "None required: only P07 tests change; current P01-P06 snapshots remain valid."})
    with (ROOT / ".plan/handoffs/P07.md").open("a", encoding="utf-8") as stream:
        stream.write(f"\n## Fifth full revalidation {now}\n\nSix gates PASS, G05 FAIL135 at the prepared native task path check. Raw `{failure['raw_root']}` preserved. Worker crash recovery now passed; G06 PASS128 and G07 PASS54. The root dispatched a new pytest regression file before the failed full run ended, so source-change guard additionally invalidated the overall result. Root released completed measurement and retainsP07. Next freeze all source; reuse existing strict native task reader, unit/review, then rerun fullP07. No production/upstream source repair is required.\n")
elif args.action == "unit":
    assert not measurement.exists() and args.passed >= 267 and args.duration > 0
    review = ".plan/reviews/P07-prepared-native-task-root-final-review.json"
    assert read(ROOT / review)["findings"] == []
    value = read(RECORD)
    value["unit_validation"] = {"command": "python .plan/wsl-run.py runs unit", "passed": args.passed, "skipped": 0,
        "exit_code": 0, "duration_seconds": args.duration, "recorded_at": now}
    value["unit_source_files_sha256"] = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in FILES}
    value["independent_review"] = review
    value["status"] = "UNIT_REVIEW_PASS_FULL_P07_PENDING"
    write(RECORD, value)
elif args.action == "freeze":
    assert not measurement.exists()
    value = read(RECORD)
    assert value["unit_validation"]["exit_code"] == 0
    assert value["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in FILES}
    assert read(ROOT / value["independent_review"])["findings"] == []
    states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
    assert all(states[p]["status"] == "PASS" for p in ("P01", "P02", "P03", "P04", "P05", "P06"))
    native = read(ROOT / ".plan/changes/P07-C08-native-crash-stimulus.json")
    assert native["unit_validation"]["passed"] == value["unit_validation"]["passed"]
    assert native["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in native["files"]}
    precision = read(ROOT / ".plan/changes/P07-C08-attempt-timestamp-precision.json")
    assert precision["upstream_revalidation"]["P06"]["evidence_sha256"] == ctl.router.sha_file(ROOT / ".plan/evidence/P06.json")
    assert precision["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in precision["files"]}
    clock = read(ROOT / ".plan/changes/P07-C08-curl-deadline-clock.json")
    assert clock["unit_source_files_sha256"] == {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in clock["files"]}
    measurement.mkdir()
    write(measurement / "owner.json", {"agent_session": OWNER, "plan_id": "P07", "started_at": now,
        "purpose": "Full P07 after test-only strict prepared native reader correction; all source frozen",
        "source_snapshot": ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P07"), ctl.INDEX)})
print(json.dumps({"action": args.action, "record": RECORD.relative_to(ROOT).as_posix()}))
