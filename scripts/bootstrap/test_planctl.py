#!/usr/bin/env python3
"""Exercise planctl in disposable fixture repositories; never live PASS evidence."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("planctl_under_test", ROOT / "tools/planctl.py")
ctl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctl)
assertions = 0


def check(condition, message):
    global assertions
    if not condition:
        raise AssertionError(message)
    assertions += 1


FIXTURE = '''import json,os,sys,time
from pathlib import Path
gate,scenario=sys.argv[1:3]
n=0
assert gate.startswith("P01-G");n+=1
assert os.environ.get("UV_OFFLINE")=="1";n+=1
if scenario=="timeout":time.sleep(2)
if scenario=="source-change":Path("scripts/bootstrap/changed-during-test.txt").write_text("changed")
if scenario=="no-report":print("no JSON report");sys.exit(0)
if scenario=="secret":print("-----BEGIN PRIVATE KEY-----\\nTEST SECRET ONLY\\n-----END PRIVATE KEY-----")
if scenario=="output-limit":print("a"*11000000)
print(json.dumps({"gate_id": "P01-G99" if scenario=="wrong-identity" else gate,
 "status":"PASS","assertions":True if scenario=="boolean-count" else 0 if scenario=="zero" else n,
 "skipped":1 if scenario=="skip" else 0,
 "artifacts":["../outside-sentinel"] if scenario=="escape-artifact" else []}))
sys.exit(1 if scenario=="failure" else 0)
'''


def fixture(root, scenario):
    def write(name, value):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value), encoding="utf-8")
    write(".plan/project.json", {"project_id": str(uuid.uuid4()), "pack_version": ctl.INDEX["pack_version"]})
    write(".plan/repo-map.json", {"version": 1, "project_id": ctl.router.read_json(root / ".plan/project.json")["project_id"],
                                  "scopes": ctl.INDEX["scope_defaults"]})
    write(".plan/environment.lock.json", {"purpose": "isolated controller fixture, no cryptography evidence"})
    source = root / "scripts/bootstrap/fixture.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(FIXTURE, encoding="utf-8")
    deploy = root / "deploy/pqfin-base/fixture.txt"
    deploy.parent.mkdir(parents=True, exist_ok=True)
    deploy.write_text("isolated controller test", encoding="ascii")
    gates = [{"id": gate_id, "command": ["{python}", "{repo}/scripts/bootstrap/fixture.py", gate_id, scenario],
              "cwd": ".", "timeout_seconds": 1 if scenario == "timeout" else 30}
             for gate_id in ctl.plan_for("P01")["required_gates"]]
    if scenario == "missing":
        gates.pop()
    if scenario == "missing-program":
        for gate in gates:
            gate["command"] = [str(root / "missing-program")]
    write(".plan/gates/P01.json", {"plan_id": "P01", "pack_version": ctl.INDEX["pack_version"], "gates": gates})
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Controller Fixture", "-c", "user.email=fixture@invalid",
                    "commit", "-q", "--allow-empty", "-m", "Isolated controller test fixture"], check=True)


def invoke(root, *args):
    return subprocess.run([sys.executable, "-B", str(ROOT / "tools/planctl.py"), "--repo", str(root), *args],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def main():
    if os.name != "posix":
        raise RuntimeError("controller regression runs in bound Linux to preserve test directory permissions")
    scenarios = ("failure", "zero", "missing", "skip", "missing-program", "no-report", "wrong-identity",
                 "boolean-count", "escape-artifact", "source-change", "timeout", "secret", "output-limit", "success")
    with tempfile.TemporaryDirectory(prefix="pqfin-planctl-tests-") as directory:
        for scenario in scenarios:
            root = Path(directory) / scenario
            fixture(root, scenario)
            before = ctl.router.snapshot_for_plan(root, ctl.plan_for("P01"), ctl.INDEX)
            status = invoke(root, "status")
            check(status.returncode == 0, "status command failed")
            check(json.loads(status.stdout)["read_only"] is True, "status is not marked read-only")
            check(ctl.router.snapshot_for_plan(root, ctl.plan_for("P01"), ctl.INDEX) == before, "status mutated source")
            result = invoke(root, "verify", "P01")
            file = root / ".plan/evidence/P01.json"
            if scenario == "success":
                check(result.returncode == 0, "success control case failed: " + result.stderr)
                evidence = ctl.router.read_json(file)
                check(evidence["status"] == "PASS", "controller did not produce success evidence")
                check(evidence["tested_head"] == ctl.git_head(root), "Git commit identity missing from PASS")
                state, reasons = ctl.router.check_evidence(root, ctl.plan_for("P01"), ctl.INDEX, {})
                check(state == "PASS", "evidence is incompatible with readonly router: " + str(reasons))
                check(len(evidence["gates"]) == 6 and all(g["assertions"] == 2 for g in evidence["gates"]), "actual fixture assertion counts lost")
                (root / "scripts/bootstrap/fixture.py").write_text(FIXTURE + "\n# modified after PASS\n", encoding="utf-8")
                check(ctl.router.check_evidence(root, ctl.plan_for("P01"), ctl.INDEX, {})[0] == "STALE", "source modification after PASS was accepted")
            else:
                check(result.returncode != 0, "unsafe control case accepted: " + scenario)
                check(not file.exists() or ctl.router.read_json(file)["status"] != "PASS", "unsafe case produced PASS: " + scenario)
                if file.exists():
                    check(all((root / a["path"]).is_file() for a in ctl.router.read_json(file)["artifacts"]), "failure output not preserved")
                    if scenario == "secret":
                        check(all("TEST SECRET ONLY" not in (root / a["path"]).read_text() for a in ctl.router.read_json(file)["artifacts"]), "private material escaped redaction")
        root = Path(directory) / "partial"
        fixture(root, "success")
        partial = invoke(root, "verify", "P01", "--case", "P01-G01")
        check(partial.returncode == 0, "single gate validation failed")
        check(not (root / ".plan/evidence/P01.json").exists(), "partial validation generated Plan PASS")
        dependency = invoke(root, "verify", "P02")
        check(dependency.returncode != 0 and "prerequisite" in dependency.stderr, "unmet dependency accepted")
        check(not (root / ".plan/evidence/P02.json").exists(), "dependency failure created P02 evidence")
        root = Path(directory) / "no-git"
        fixture(root, "success")
        (root / ".git").rename(root / "fixture-git-hidden")
        missing_head = invoke(root, "verify", "P01")
        check(missing_head.returncode != 0 and "Git HEAD" in missing_head.stderr, "missing Git HEAD was accepted")
        check(not (root / ".plan/evidence/P01.json").exists(), "missing Git HEAD produced evidence")
    print(json.dumps({"gate_id": "P01-G05", "status": "PASS", "assertions": assertions, "skipped": 0,
                      "scenarios": list(scenarios), "fixture_evidence_removed": True}))


if __name__ == "__main__":
    main()
