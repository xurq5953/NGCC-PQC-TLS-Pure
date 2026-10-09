"""Root-only P07 evidence handoff, owned-claim release and P08/P09 allocation."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
evidence = json.loads((ROOT / ".plan/evidence/P07.json").read_text())
assert evidence["plan_id"] == "P07" and evidence["status"] == "PASS"
assert len(evidence["gates"]) == 7 and all(g["status"] == "PASS" and g["assertions"] > 0 for g in evidence["gates"])
expected = {"P07-G01": 4, "P07-G02": 1, "P07-G03": 1, "P07-G04": 1,
            "P07-G05": 6, "P07-G06": 1, "P07-G07": 2}
assert {g["id"] for g in evidence["gates"]} == set(expected)
catalog = json.loads((ROOT / ".plan/reviews/P07-current-formal-run-catalog.json").read_text())
assert catalog["tested_at"] == evidence["tested_at"] and len(catalog["runs"]) == 16
assert catalog["metadata_only"] is True and catalog["no_resend"] is True and catalog["no_mutation"] is True
assert catalog["formal_evidence_sha256"] == hashlib.sha256((ROOT / ".plan/evidence/P07.json").read_bytes()).hexdigest()
assert len({r["run_id"] for r in catalog["runs"]}) == 16
assert {g: sum(r["gate_id"] == g for r in catalog["runs"]) for g in expected} == expected
claims = []
claim_contents = {}
for name in ("P07", "measurement"):
    claim = ROOT / f".plan/claims/{name}.lock"
    assert sorted(p.name for p in claim.iterdir()) == ["owner.json"]
    value = json.loads((claim / "owner.json").read_text())
    assert value["agent_session"] == OWNER and value["plan_id"] == "P07"
    claims.append(claim)
    claim_contents[claim] = (claim / "owner.json").read_bytes()
assert ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P07"), ctl.INDEX) == evidence["source_snapshot"]
bank_status = json.loads((ROOT / ".plan/reviews/P07-restored-production-bank.json").read_text())
assert bank_status["status"] == "running" and bank_status["entrypoint"] == "worker.pqc.entrypoint:app"
assert type(bank_status["pid"]) is int and bank_status["pid"] > 0
assert all(bank_status[key] is True for key in ("identity_verified", "metadata_only", "no_mutation", "production_routes_verified"))
assert bank_status["health_origin"] == "http://127.0.0.1:20999" and bank_status["health_status"] == "ok"
assert bank_status["identity"]["pid"] == bank_status["pid"]
assert datetime.fromisoformat(bank_status["recorded_at"]) >= datetime.fromisoformat(evidence["tested_at"])
assert 0 <= (datetime.now(timezone.utc) - datetime.fromisoformat(bank_status["recorded_at"])).total_seconds() <= 900
# Validate the chain before any mutation, ignoring only our already checked P07 claim.
preflight_states = {}
for plan in ctl.INDEX["plans"]:
    if plan["id"] not in {"P01", "P02", "P03", "P04", "P05", "P06", "P07"}:
        continue
    if plan["id"] != "P07":
        assert not (ROOT / f".plan/claims/{plan['id']}.lock").exists()
    state, reasons = ctl.router.check_evidence(ROOT, plan, ctl.INDEX, preflight_states)
    assert state == "PASS", (plan["id"], reasons)
    preflight_states[plan["id"]] = {"status": state}
repo_map = json.loads((ROOT / ".plan/repo-map.json").read_text())
next_claim_values = {}
now = datetime.now(timezone.utc).isoformat()
for next_id in ("P08", "P09"):
    plan = ctl.plan_for(next_id)
    assert all(preflight_states[p]["status"] == "PASS" for p in plan["depends_on"])
    assert not (ROOT / f".plan/claims/{next_id}.lock").exists()
    next_state, _ = ctl.router.check_evidence(ROOT, plan, ctl.INDEX, preflight_states)
    assert next_state in {"NOT_STARTED", "RECONCILE_EXISTING", "STALE"}
    next_claim_values[next_id] = {"agent_session": OWNER, "plan_id": next_id, "started_at": now,
        "purpose": "User-authorized parallel P08/P09 development, serial formal measurements",
        "work_roots": [p for key in plan["scope_keys"] for p in repo_map["scopes"][key]],
        "base_source_digest": ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)}
change_values = {}
for name in ("P07-C08-artifact-resource-ids", "P07-C08-curl-exit-grace", "P07-C08-native-crash-stimulus", "P07-C08-validation-cost", "P07-C08-fixture-commit-response", "P07-C08-test-worker-registration", "P07-C08-curl-deadline-clock", "P07-C08-attempt-timestamp-precision", "P07-C08-prepared-task-read-boundary"):
    path = ROOT / f".plan/changes/{name}.json"
    change_values[path] = json.loads(path.read_text())
counts = {g["id"]: g["assertions"] for g in evidence["gates"]}
handoff = f"""# P07 current complete handoff

P07 full seven-gate PASS, {sum(counts.values())} assertions, zero skips, tested {evidence['tested_at']}. All current P01–P06 dependencies were verified before this run. The report is one complete execution, not a combination of historical gate results.

Repository: C:/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS. Runtime: /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS, Ubuntu-24.04. Private runtime data remains in the frozen Linux runtime root. Branch codex/phase1-baseline; HEAD {evidence['tested_head']}; no commit/push and user source preserved.

## Actual validation and evidence

Command: `python .plan/wsl-run.py verify P07`, fixed frozen Just/UV commands registered in `.plan/gates/P07.json`. Per-gate assertions: {json.dumps(counts, sort_keys=True)}. Evidence: `.plan/evidence/P07.json`; each gate's exact command, exit code, report and source/dependency digests are retained there. Metadata-only current catalog: `.plan/reviews/P07-current-formal-run-catalog.json`, correlating16 actual Runs to this run's gate windows and fixed synthetic Dataset seeds. No payment rows, credentials or key bytes are copied into the catalog.

Four genuine100-payment algorithm/TLS configurations, standard PQC/hybrid1000 with ten sequential packets, real99/1 mutation, repeat/conflict handling, queued and in-flight cancellation, natural120s curl timeout, exact native SIGKILL, worker and prepared-launch recovery, seven exact-byte public artifacts, and two queued1000-item Runs were exercised. C/native computation, OQS curl/Nginx TLS and sealed persistent bank acceptance remain production paths. UNKNOWN/recovery does not resend.

## Changes and independent review

P07 source scopes: worker/pqc, app/business/pqc/orchestration, tests/runs. Root integrated the worker/lease/state/route implementation and shared gates; Luna xhigh subtasks implemented and independently reviewed disjoint CLI/read/storage/fixture/test files. Exact artifact resource IDs avoid Guard's sensitive-file detection while preserving owner-first authorization and one-read DB-verified result bytes. Event test reads honor the actual RunEvent array contract. Fixed test stimuli only hold genuine accepted responses or exact owned native process/lifecycle boundaries; no cryptographic or acceptance values are synthesized.

C08 records under `.plan/changes/` document the compiled immutable-schema optimization with upstream P02/P03/P06/P04/P05 closure, artifact IDs, events/fixture fixes, child lifecycle changes, curl deadline clock alignment, native crash synchronization, and persisted Attempt timestamp precision. The verified Linux libcurl uses CLOCK_MONOTONIC_RAW; its parent watchdog now uses that same domain while native waits and cleanup retain MONOTONIC. Transfer120 and watchdog125 seconds are unchanged. The historical generic two-second HTTPS shutdown inference was unsupported and is explicitly superseded in the retained change record. The fourth failed run demonstrated loss of221805 microseconds in the recovery DTO; dedicated Attempt serialization now preserves stored precision without weakening immutable comparisons. Exact-owned recovery retained100 accepted, UNKNOWN Attempt and no resend, with cleanup proof `.plan/reviews/P07-fourth-failure-owned-recovery-cleanup.json`. Independent reviews include `.plan/reviews/P07-deadline-clock-final-review.json` and `.plan/reviews/P07-attempt-precision-final-review.json`. Mandatory full P07 provides actual integration closure; unit count and commands are recorded in the change records.

The final test-only prepared-window correction reuses the existing strict native task reader rather than the sibling TLS runtime boundary. Directory ownership/mode, file no-follow/nlink/size/JSON/UUID checks and exact native argv digest checks remain intact. Independent review `.plan/reviews/P07-prepared-native-task-root-final-review.json` found no remaining source issue. The frozen unit run passed267 tests with zero skips; the same final source completed all seven formal gates. The fifth failed run's premature regression-file addition was retained as an invalidated failure, and no later formal source mutation occurred.

## Runtime and limitations

The approved fixed fault-bank wrapper was stopped through the owned identity lifecycle. Production20999 bank restored as PID{bank_status['pid']}, entrypoint worker.pqc.entrypoint:app. Owned Nginx20443/21443 and P01 baseline services remain. No new migration/reset occurred in this closure. Root released only its own P07 and measurement claims after evidence and restoration checks.

Missing implementation/certificate/timing measurements remain null with reasons. After a host boot change an old monotonic timer cannot be invented; recovery can require manual resolution. The prototype accepts simulated instructions, not real funds or banking ledgers. Offline packaging, UI browser validation and the full cross-layer negative matrix remain P08/P09/P10 work.

## Next execution

P08 and P09 are ready after the current readonly router check. User explicitly authorized continuing all Plans and parallel Plan work. Root allocates both disjoint stages, with GPT-6-luna xhigh execution/review and the existing GPT-6.1-sol xhigh Plan schedule `.plan/reviews/P08-P09-root-execution-schedule.json`. Concrete writers obey file ownership; shared API/types/router/scopes/registrations are integrated by root. Actual runtime concurrency is root plus three subagents. Formal measurements stay serial. P10 waits for current P08 and P09 PASS.

Historical failed raw reports and their diagnostics are retained. This handoff supersedes earlier permission and incomplete-stage notes; no past failure was deleted or relabeled PASS.
"""
for value in change_values.values():
    value["status"] = "CURRENT_FULL_P07_REVALIDATION_PASS"
    value["p07_closure"] = {"tested_at": evidence["tested_at"], "evidence": ".plan/evidence/P07.json", "assertions": sum(counts.values()), "skipped": 0}
handoff_path = ROOT / ".plan/handoffs/P07.md"
status_path = ROOT / ".plan/status-after-P07.json"
saved_files = {path: path.read_bytes() if path.exists() else None for path in [handoff_path, status_path, *change_values]}
created_claims = []
try:
    for claim in claims:
        assert (claim / "owner.json").read_bytes() == claim_contents[claim]
        (claim / "owner.json").unlink()
        claim.rmdir()
    status = ctl.router.inspect(ROOT, ctl.INDEX)
    states = {p["id"]: p for p in status["plans"]}
    assert all(states[p]["status"] == "PASS" for p in preflight_states)
    for next_id in next_claim_values:
        assert states[next_id]["status"] in {"NOT_STARTED", "RECONCILE_EXISTING", "STALE"}
        assert not (ROOT / f".plan/claims/{next_id}.lock").exists()
    for next_id, value in next_claim_values.items():
        claim = ROOT / f".plan/claims/{next_id}.lock"
        claim.mkdir()
        created_claims.append(claim)
        (claim / "owner.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    for path, value in change_values.items():
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    handoff_path.write_text(handoff, encoding="utf-8")
except BaseException:
    for claim in reversed(created_claims):
        assert sorted(p.name for p in claim.iterdir()) in ([], ["owner.json"])
        if (claim / "owner.json").exists():
            value = json.loads((claim / "owner.json").read_text(encoding="utf-8"))
            assert value == next_claim_values[claim.name.removesuffix(".lock")]
            (claim / "owner.json").unlink()
        claim.rmdir()
    for claim, raw in claim_contents.items():
        if not claim.exists():
            claim.mkdir()
        assert sorted(p.name for p in claim.iterdir()) in ([], ["owner.json"])
        if (claim / "owner.json").exists():
            assert (claim / "owner.json").read_bytes() == raw
        else:
            (claim / "owner.json").write_bytes(raw)
    for path, raw in saved_files.items():
        if raw is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(raw)
    raise
print(json.dumps({"completed": "P07", "assertions": sum(counts.values()), "claimed": ["P08", "P09"]}))
