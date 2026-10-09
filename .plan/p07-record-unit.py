"""Record root's completed fixed Just/UV unit result; not a Plan PASS."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--passed", type=int, required=True)
parser.add_argument("--duration", type=float, required=True)
args = parser.parse_args()
assert args.passed >= 251 and args.duration > 0
path = ROOT / ".plan/changes/P07-C08-native-crash-stimulus.json"
value = json.loads(path.read_text(encoding="utf-8"))
assert json.loads((ROOT / ".plan/reviews/P07-native-crash-stimulus-final-review.json").read_text(encoding="utf-8"))["findings"] == []
value["status"] = "UNIT_AND_INDEPENDENT_SOURCE_REVIEW_PASS_FULL_FORMAL_PENDING"
value["unit_validation"] = {"command": "python .plan/wsl-run.py runs unit", "passed": args.passed, "skipped": 0, "exit_code": 0}
value["unit_duration_seconds"] = args.duration
if "tests/runs/test_worker_registration.py" not in value["files"]:
    value["files"].append("tests/runs/test_worker_registration.py")
value["unit_source_files_sha256"] = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in value["files"]}
value["target_execution"] = "Bounded strict private stdin contains only the gate-owned Run UUID and owner ID; test-only no-recovery flock lease rejects existing worker records and active Runs, then original set_state(PREFLIGHT) and engine.execute run that exact owner-scoped QUEUED target. No global FIFO claim or recovery of other Runs."
value["format_validation"] = {"command": "python .plan/wsl-run.py runs fmt", "exit_code": 0, "ruff_check": "PASS"}
value["independent_review"] = ".plan/reviews/P07-native-crash-stimulus-final-review.json"
path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
registration_path = ROOT / ".plan/changes/P07-C08-test-worker-registration.json"
registration = json.loads(registration_path.read_text(encoding="utf-8"))
assert json.loads((ROOT / ".plan/reviews/P07-test-worker-registration-review.json").read_text(encoding="utf-8"))["findings"] == []
registration.update(status="UNIT_AND_INDEPENDENT_REVIEW_PASS_FULL_FORMAL_PENDING",
    unit_validation=value["unit_validation"], unit_duration_seconds=args.duration,
    format_validation=value["format_validation"],
    independent_review=".plan/reviews/P07-test-worker-registration-review.json",
    unit_source_files_sha256={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in registration["files"]})
registration_path.write_text(json.dumps(registration, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"unit_passed": args.passed, "formal_plan_pass": False, "source_recorded": True}))
