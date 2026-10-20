"""Record actual increment commands, source hashes and blocked real dependencies."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / ".plan/evidence/raw/experiment-settings-01"
SCOPES = (
    "app/business/pqc",
    "worker/pqc",
    "profiles/algorithms",
    "profiles/tls",
    "contracts/v1",
    "tools/contracts",
    "tests/experiments",
    "tests/ui/pqc",
    "tests/business/pqc",
    "tests/runs",
    "web/src/service/pqc",
    "web/src/views/pqc",
    "docs/phase1",
    "deploy/phase1",
)


def snapshot() -> dict:
    names = set()
    for scope in SCOPES:
        for path in (ROOT / scope).rglob("*"):
            if path.is_file() and not any(part in {"__pycache__", ".pytest_cache", "node_modules", "dist", "public-runtime"} for part in path.parts):
                names.add(path.relative_to(ROOT).as_posix())
    names.update(("ruff.toml", "justfile", "pyproject.toml", "web/.oxfmtrc.json", ".plan/repo-map.json"))
    rows = [dict(path=name, sha256=hashlib.sha256((ROOT / name).read_bytes()).hexdigest()) for name in sorted(names)]
    return dict(files=rows, sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())


def record(name: str, argv: list[str]) -> dict:
    RAW.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    tested_sources_sha256 = snapshot()["sha256"]
    result = subprocess.run(argv, cwd=ROOT, text=True, capture_output=True, check=False)
    output = result.stdout + result.stderr
    # No request bodies or auth material are intentionally collected. Redact
    # defensive URL/JWT patterns before persisting diagnostics.
    output = re.sub(r"redis://[^\s]+", "redis://[REDACTED]", output)
    output = re.sub(r"Bearer\s+[^\s,]+", "Bearer [REDACTED]", output, flags=re.I)
    output = re.sub(r"[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{16,}", "[REDACTED_JWT]", output)
    path = RAW / (name + ".log")
    path.write_text(output, encoding="utf-8")
    reports = []
    for line in result.stdout.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            reports.append(value)
    assertions = [value["assertions"] for value in reports if type(value.get("assertions")) is int]
    status = "PASS" if result.returncode == 0 else "BLOCKED" if any(value.get("status") == "BLOCKED" for value in reports) else "FAIL"
    value = dict(
        id=name,
        started_at=started_at,
        finished_at=datetime.now(timezone.utc).isoformat(),
        tested_sources_sha256=tested_sources_sha256,
        command=argv,
        exit_code=result.returncode,
        status=status,
        assertions=sum(assertions) if name in {"contracts", "integration"} else max(assertions, default=0),
        log=path.relative_to(ROOT).as_posix(),
        log_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        reports=reports,
    )
    print(json.dumps({key: value[key] for key in ("id", "exit_code", "status", "assertions")}), flush=True)
    return value


def main() -> int:
    just = str(ROOT / ".runtime/tools/just")
    ours = str(ROOT / "tests/experiments/Justfile")
    ui = str(ROOT / "tests/ui/pqc/Justfile")
    destination = ROOT / ".plan/evidence/experiment-settings-01.json"
    previous = json.loads(destination.read_text()) if any(flag in sys.argv for flag in ("--failed", "--live", "--resume")) and destination.exists() else None
    prior_commands = {row["id"]: row for row in previous["commands"]} if previous else {}
    rows = []
    for name, argv in (
        ("contracts", [just, "--justfile", ours, "contracts"]),
        ("unit", [just, "--justfile", ours, "unit"]),
        ("integration", [just, "--justfile", ours, "integration"]),
        ("backend-typecheck", [just, "--justfile", ours, "typecheck"]),
        ("frontend-typecheck", [just, "--justfile", ui, "typecheck"]),
        ("frontend-unit", [just, "--justfile", ui, "unit"]),
        ("frontend-build", [just, "--justfile", ui, "build"]),
        ("run-regressions", [just, "--justfile", str(ROOT / "tests/runs/Justfile"), "unit"]),
        ("project-check", [just, "--justfile", ours, "check"]),
        ("history", [just, "--justfile", ours, "history"]),
        ("source-check", [just, "--justfile", ours, "source-check"]),
        ("browser-options", [just, "--justfile", ours, "browser-options"]),
        ("e2e", [just, "--justfile", ours, "recheck" if "--resume" in sys.argv else "e2e"]),
    ):
        if "--live" in sys.argv and name != "e2e" and name in prior_commands:
            rows.append(prior_commands[name])
            continue
        force = {"contracts", "source-check", "history", "frontend-unit", "frontend-typecheck", "frontend-build"}
        if "--resume" in sys.argv:
            force.update({"project-check", "browser-options", "e2e"})
        if previous and name not in force and name in prior_commands and prior_commands[name]["exit_code"] == 0:
            rows.append(prior_commands[name])
        else:
            rows.append(record(name, argv))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    for row in rows:
        log_bytes = (ROOT / row["log"]).read_bytes()
        if hashlib.sha256(log_bytes).hexdigest() != row["log_sha256"]:
            raise RuntimeError("Recorded command log changed: " + row["id"])
        output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", log_bytes.decode("utf-8"))
        test_counts = {}
        for framework, pattern in (("vitest", r"\bTests\s+(\d+) passed"), ("pytest", r"\b(\d+) passed, \d+ skipped")):
            match = re.search(pattern, output)
            if match:
                test_counts[framework] = int(match.group(1))
        row["test_cases_passed"] = test_counts
    current_snapshot = snapshot()
    live_path = ROOT / ".plan/evidence/experiment-settings-01-live-process.json"
    live = json.loads(live_path.read_text()) if live_path.exists() else None
    states = {row["id"]: row["status"] for row in rows}
    if live:
        current_hashes = {row["path"]: row["sha256"] for row in current_snapshot["files"]}
        scopes = ("app/business/pqc/", "worker/pqc/", "tests/runs/", "profiles/", "tests/experiments/test_live_process.py", "tests/experiments/live_child.py")
        live_source_matches = all(current_hashes.get(row["path"]) == row["sha256"] for row in live["source_snapshot"]["files"] if row["path"].startswith(scopes))
        states["live-process"] = live["status"] if live_source_matches else "STALE"
    gates = []
    dependencies = [
        ("contracts", "unit", "run-regressions"),
        ("unit", "integration", "e2e"),
        ("integration", "live-process", "e2e"),
        ("contracts", "unit", "integration", "browser-options", "e2e"),
        ("integration", "frontend-unit", "e2e"),
        ("integration", "run-regressions", "live-process"),
        ("integration", "live-process", "e2e"),
        ("frontend-unit", "frontend-typecheck", "frontend-build", "browser-options", "e2e"),
        ("unit", "integration", "frontend-unit", "e2e"),
        ("e2e",),
    ]
    for index, names in enumerate(dependencies, start=1):
        values = [states.get(name, "IN_PROGRESS") for name in names]
        status = "PASS" if all(value == "PASS" for value in values) else "FAIL" if "FAIL" in values else "BLOCKED" if "BLOCKED" in values else "IN_PROGRESS"
        gates.append(dict(id=f"G{index:02d}", status=status, command_dependencies=list(names), observed_dependency_states=dict(zip(names, values))))
    evidence = dict(
        plan_id="EXPERIMENT-SETTINGS-01",
        status="PASS"
        if all(gate["status"] == "PASS" for gate in gates)
        else "FAIL"
        if any(gate["status"] == "FAIL" for gate in gates)
        else "BLOCKED"
        if any(gate["status"] == "BLOCKED" for gate in gates)
        else "IN_PROGRESS",
        tested_at=datetime.now(timezone.utc).isoformat(),
        tested_head=head,
        runtime="bound Ubuntu-24.04/private uv environment",
        source_snapshot=current_snapshot,
        live_process_evidence=None
        if not live
        else dict(
            path=live_path.relative_to(ROOT).as_posix(),
            sha256=hashlib.sha256(live_path.read_bytes()).hexdigest(),
            status=states["live-process"],
            assertions=live["assertions"],
            source_scope="business, worker, profiles, legacy process gates and this live process gate",
        ),
        commands=rows,
        gates=gates,
        artifacts=[dict(path=row["log"], sha256=row["log_sha256"]) for row in rows],
        known_limits=[
            "Target operations, if approved, are recorded separately in .plan/changes/experiment-settings-01-target.json; no Git commit or push was performed",
            "P01-P10 historic evidence is not rewritten; affected stages may be STALE",
            "Live process evidence is checked against its business/worker/process-gate source scopes; UI and control-validation edits require their separate commands",
            "When e2e invokes recheck, G10 resumes the real 32-Run execution after a verified GET-only patch. "
            "The original browser failure remains preserved; fresh reader/API/database/TLS artifact checks must pass without repeating crypto",
        ],
    )
    (ROOT / ".plan/evidence/experiment-settings-01.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(evidence["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
