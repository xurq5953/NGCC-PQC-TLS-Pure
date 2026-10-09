"""Close root integration findings only against completed formal P10 evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    path = ROOT / ".plan/evidence/P10.json"
    raw = path.read_bytes()
    evidence = json.loads(raw)
    assert evidence["status"] == "PASS"
    gates = evidence["gates"]
    assert len(gates) == 6
    assert {gate["id"] for gate in gates} == {f"P10-G0{i}" for i in range(1, 7)}
    assert all(gate["status"] == "PASS" and gate["exit_code"] == 0 and gate["assertions"] > 0 for gate in gates)
    for number in range(1, 10):
        assert json.loads((ROOT / f".plan/evidence/P{number:02d}.json").read_bytes())["status"] == "PASS"
    reviews = [
        "P10-platform-integration.json", "P10-startup-correction.json",
        "P10-health-contract-review.json", "P10-lifecycle-final-adapter-audit.json",
        "P10-user-steps-audit.json", "P10-browser-redis-correction.json",
        "P10-browser-budget-correction.json", "P10-finite-startup-proofs.json",
        "P10-unstarted-verify-interruption.json",
        "P10-finalization-audit.json",
        "P10-runtime-policy-correction.json",
        "P10-independent-audit-correction.json",
        "P10-browser-dispatch-count-correction.json",
        "P10-raw-deadline-correction.json",
    ]
    record = {
        "schema": "P10_ROOT_FINAL_INTEGRATION_1",
        "status": "CLOSED_BY_ACTUAL_SIX_GATE_PASS",
        "formal_evidence": ".plan/evidence/P10.json",
        "formal_evidence_sha256": hashlib.sha256(raw).hexdigest(),
        "tested_at": evidence["tested_at"],
        "gates": [{key: gate[key] for key in ("id", "status", "exit_code", "assertions", "log")} for gate in gates],
        "earlier_reviews": [{"path": ".plan/reviews/" + name,
                             "sha256": hashlib.sha256((ROOT / ".plan/reviews" / name).read_bytes()).hexdigest()} for name in reviews],
        "resolved_user_steps": [
            "Final deploy/phase1 Justfile contains all documented operational and gate recipes",
            "OPERATIONS places the explicit reset before stop and states that reset requires an active manager",
        ],
        "resolved_browser_findings": [
            "Real API dispatch pacing respects unchanged Guard budget",
            "Historical result object is initialized before details are written",
            "Bounded real-request quiet waits precede history and refresh assertions",
            "Repeated reads observe the actual terminal RunResult GET endpoint",
            "Outstanding counts observe actual route dispatch while idle waits retain queued requests",
        ],
        "resolved_adapter_finding": "Persisted fault policy is read through the existing runtime_files.policy API",
        "resolved_independent_audit_findings": "Exact browser attempt selection, two repeated historical Run IDs, three-Run ORM audit and one bounded RAW audit deadline",
        "resolved_clock_finding": "Validate the same fixed RAW deadline addition without subtractive floating-point equality; every timeout budget is unchanged",
        "tests_added_for_closure": "none; mandatory P10 gates and defect-specific finite checks only",
        "predecessor_suites_repeated_in_final_p10": False,
        "claims_release_and_final_route": "performed after the handoff; authoritative final route is P10-final-route.json",
        "known_limits": evidence["known_limits"],
        "source_committed_or_pushed": False,
    }
    destination = ROOT / ".plan/reviews/P10-final-integration.json"
    assert not destination.exists()
    destination.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"review": destination.relative_to(ROOT).as_posix(), "status": record["status"]}))


if __name__ == "__main__":
    main()
