"""Root-owned P10 stage and serial measurement claims after read-only routing."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
PROJECT = "75254d37-4d73-4381-a770-e906c23fa76c"


def start() -> None:
    route_path = ROOT / ".plan/reviews/P10-S01-current-route.json"
    route = json.loads(route_path.read_text(encoding="utf-8-sig"))
    states = {item["id"]: item["status"] for item in route["plans"]}
    assert all(states[f"P{i:02d}"] == "PASS" for i in range(1, 10)), states
    assert datetime.now(timezone.utc).timestamp() - route_path.stat().st_mtime < 900
    assert not (ROOT / "deploy/phase1").exists()
    mapping = json.loads((ROOT / ".plan/repo-map.json").read_text(encoding="utf-8"))
    assert mapping["project_id"] == PROJECT
    started = datetime.now(timezone.utc).isoformat()
    targets = [ROOT / ".plan/claims/P10.lock", ROOT / ".plan/claims/measurement.lock"]
    assert all(not path.exists() for path in targets)
    for path in targets:
        path.mkdir()
        value = {
            "agent_session": OWNER, "plan_id": "P10", "started_at": started,
            "purpose": "Final release integration and mandatory serial real offline acceptance",
            "work_roots": mapping["scopes"]["release"],
            "predecessor_evidence_sha256": {f"P{i:02d}": hashlib.sha256((ROOT / f".plan/evidence/P{i:02d}.json").read_bytes()).hexdigest() for i in range(1, 10)},
        }
        (path / "owner.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")
    freeze = {
        "plan_id": "P10", "project_id": PROJECT, "status": "S01_PREDECESSORS_CURRENT_PASS",
        "started_at": started, "route_report": route_path.relative_to(ROOT).as_posix(),
        "route_sha256": hashlib.sha256(route_path.read_bytes()).hexdigest(),
        "predecessor_evidence_sha256": value["predecessor_evidence_sha256"],
        "scope": mapping["scopes"]["release"], "formal_pass": False,
    }
    (ROOT / ".plan/changes/P10-release.json").write_text(json.dumps(freeze, indent=2) + "\n", encoding="utf-8", newline="\n")


def finish() -> None:
    evidence = json.loads((ROOT / ".plan/evidence/P10.json").read_text(encoding="utf-8"))
    assert evidence["status"] == "PASS"
    gates = evidence["gates"]
    assert len(gates) == 6 and {gate["id"] for gate in gates} == {f"P10-G0{i}" for i in range(1, 7)}
    assert all(gate["status"] == "PASS" and gate["exit_code"] == 0 and gate["assertions"] > 0 for gate in gates)
    assert all(json.loads((ROOT / f".plan/evidence/P{number:02d}.json").read_text(encoding="utf-8"))["status"] == "PASS" for number in range(1, 10))
    for name in ("measurement", "P10"):
        path = ROOT / f".plan/claims/{name}.lock"
        owner = json.loads((path / "owner.json").read_text(encoding="utf-8"))
        assert owner["agent_session"] == OWNER and owner["plan_id"] == "P10"
        assert [item.name for item in path.iterdir()] == ["owner.json"]
        (path / "owner.json").unlink()
        path.rmdir()
    change = ROOT / ".plan/changes/P10-release.json"
    value = json.loads(change.read_text(encoding="utf-8"))
    value.update(status="FORMAL_PASS", formal_pass=True, tested_at=evidence["tested_at"], assertions=sum(gate["assertions"] for gate in evidence["gates"]), evidence=".plan/evidence/P10.json")
    change.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    assert sys.argv[1:] in (["start"], ["finish"])
    {"start": start, "finish": finish}[sys.argv[1]]()
    print(json.dumps({"claim_action": sys.argv[1], "plan_id": "P10", "owner": OWNER}))
