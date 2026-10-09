#!/usr/bin/env python3
"""Read-only status and registered, fail-closed Plan verification."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("pqfin_readonly_router", ROOT / "Plan/tools/route_plan.py")
router = importlib.util.module_from_spec(spec)
spec.loader.exec_module(router)
INDEX = router.read_json(ROOT / "Plan/plan_index.json")
LOG_LIMIT = 10 * 1024 * 1024


def atomic_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError("refusing symlinked evidence destination")
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        if os.name == "posix":
            os.fchmod(stream.fileno(), 0o600)
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def now():
    return datetime.now(timezone.utc).isoformat()


def plan_for(plan_id: str):
    for plan in INDEX["plans"]:
        if plan["id"] == plan_id:
            return plan
    raise ValueError("unknown Plan: " + plan_id)


def git_head(root: Path):
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD^{commit}"],
                            capture_output=True, text=True, timeout=10)
    head = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        raise ValueError("cannot verify a valid Git HEAD commit; PASS is forbidden")
    return head


def redact_output(value: str):
    value, keys = re.subn(r"-----BEGIN (?:[A-Z0-9 ]* )?PRIVATE KEY-----.*?-----END (?:[A-Z0-9 ]* )?PRIVATE KEY-----",
                         "[REDACTED PRIVATE KEY; gate rejected]", value, flags=re.S)
    value, tokens = re.subn(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"\\]+", r"\1[REDACTED; gate rejected]", value)
    value, jwt = re.subn(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b", "[REDACTED JWT; gate rejected]", value)
    return value, keys + tokens + jwt


def registration(root: Path, plan: dict):
    path = router.safe_path(root, f".plan/gates/{plan['id']}.json")
    document = router.read_json(path)
    if document.get("plan_id") != plan["id"] or document.get("pack_version") != INDEX["pack_version"]:
        raise ValueError("gate registration identity/version mismatch")
    gates = document.get("gates")
    if not isinstance(gates, list):
        raise ValueError("gate registration must contain a gates array")
    table = {}
    for gate in gates:
        if not isinstance(gate, dict) or gate.get("id") not in plan["required_gates"]:
            raise ValueError("unrecognized required gate")
        if gate["id"] in table:
            raise ValueError("duplicate gate registration")
        argv = gate.get("command")
        if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) and arg for arg in argv):
            raise ValueError("gate requires a nonempty argv array; shell strings are forbidden")
        cwd = gate.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            raise ValueError("gate cwd must be explicit")
        work = root if cwd == "." else router.safe_path(root, cwd)
        if not work.is_dir():
            raise ValueError("gate cwd does not exist")
        timeout = gate.get("timeout_seconds")
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError("gate timeout_seconds must be an integer in 1..3600")
        table[gate["id"]] = gate
    if set(table) != set(plan["required_gates"]):
        raise ValueError("missing required gate: " + ", ".join(sorted(set(plan["required_gates"]) - set(table))))
    return table


def run_gate(root: Path, gate: dict, run_id: str):
    command = [arg.replace("{python}", sys.executable).replace("{repo}", str(root)) for arg in gate["command"]]
    cwd = root if gate["cwd"] == "." else router.safe_path(root, gate["cwd"])
    relative = f".plan/evidence/raw/{gate['id'][:3]}/{run_id}/{gate['id']}.json"
    log = router.safe_path(root, relative)
    log.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["UV_OFFLINE"] = "1"
    env["PLAN_GATE_ID"] = gate["id"]
    env["PLAN_GATE_RUN_ID"] = run_id
    started = now()
    error = None
    report = None
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as diagnostic:
        try:
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=diagnostic, shell=False,
                                       start_new_session=(os.name == "posix"))
            deadline = time.monotonic() + gate["timeout_seconds"]
            exceeded = False
            while process.poll() is None and time.monotonic() < deadline:
                if os.fstat(output.fileno()).st_size + os.fstat(diagnostic.fileno()).st_size > LOG_LIMIT:
                    exceeded = True
                    break
                time.sleep(0.02)
            if process.poll() is None:
                if os.name == "posix":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    process.kill()
                process.wait(timeout=10)
                exit_code = 125 if exceeded else 124
                error = "gate output exceeded limit; producer terminated" if exceeded else "required gate timed out"
            else:
                exit_code = process.returncode
        except OSError as exc:
            exit_code = 127
            error = "gate could not start: " + str(exc)
        output.seek(0)
        diagnostic.seek(0)
        stdout_size = os.fstat(output.fileno()).st_size
        stderr_size = os.fstat(diagnostic.fileno()).st_size
        stdout_bytes = output.read(LOG_LIMIT)
        stderr_bytes = diagnostic.read(max(0, LOG_LIMIT - len(stdout_bytes)))
    artifacts = []
    if stdout_size + stderr_size > LOG_LIMIT:
        error = error or "gate output exceeded limit; bounded output saved and PASS forbidden"
        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")
    else:
        try:
            stdout = stdout_bytes.decode("utf-8", errors="strict")
            stderr = stderr_bytes.decode("utf-8", errors="strict")
            lines = [line for line in stdout.splitlines() if line.strip()]
            if not lines:
                raise ValueError("gate did not emit a final JSON report")
            def pairs(items):
                result = {}
                for key, value in items:
                    if key in result:
                        raise ValueError("duplicate report key: " + key)
                    result[key] = value
                return result
            report = json.loads(lines[-1], object_pairs_hook=pairs)
            if not isinstance(report, dict):
                raise ValueError("final report must be an object")
        except (ValueError, UnicodeError) as exc:
            stdout = stdout_bytes.decode("utf-8", errors="replace")
            stderr = stderr_bytes.decode("utf-8", errors="replace")
            error = error or "invalid gate report: " + str(exc)
    stdout, redacted_stdout = redact_output(stdout)
    stderr, redacted_stderr = redact_output(stderr)
    if redacted_stdout or redacted_stderr:
        error = "gate emitted private key or authentication material; redacted and rejected"
        report = None
    assertions = report.get("assertions", 0) if isinstance(report, dict) else 0
    skipped = report.get("skipped") if isinstance(report, dict) else None
    if (exit_code != 0 or not isinstance(report, dict) or report.get("status") != "PASS"
            or report.get("gate_id") != gate["id"] or type(assertions) is not int or assertions < 1
            or type(skipped) is not int or skipped != 0):
        error = error or "gate failed, has zero assertions, skipped requirements, or an invalid report identity"
    if not error:
        try:
            reported_artifacts = report.get("artifacts", [])
            if not isinstance(reported_artifacts, list):
                raise ValueError("artifacts must be an array of relative paths")
            for name in reported_artifacts:
                path = router.safe_path(root, name)
                if not path.is_file():
                    raise ValueError("reported artifact is missing: " + name)
                artifacts.append(name)
        except (ValueError, TypeError) as exc:
            error = str(exc)
    status = "PASS" if not error else "FAIL"
    atomic_json(log, {"gate_id": gate["id"], "command": command, "cwd": str(cwd),
                      "timeout_seconds": gate["timeout_seconds"], "started_at": started, "finished_at": now(),
                      "exit_code": exit_code, "status": status, "error": error,
                      "output_bytes": {"stdout": stdout_size, "stderr": stderr_size},
                      "stdout": stdout, "stderr": stderr, "report": report})
    artifacts.append(relative)
    return {"id": gate["id"], "status": status, "exit_code": exit_code,
            "assertions": assertions if type(assertions) is int else 0,
            "command": command, "cwd": str(cwd), "log": relative, "error": error}, artifacts, report


def verify(root: Path, plan_id: str, case: str | None = None):
    plan = plan_for(plan_id)
    before_head = git_head(root)
    project = router.read_json(root / ".plan/project.json")
    if project.get("pack_version") != INDEX["pack_version"] or not project.get("project_id"):
        raise ValueError("missing/mismatched project identity")
    states = router.inspect(root, INDEX)["plans"]
    table = {entry["id"]: entry for entry in states}
    dependencies = {}
    for dependency in plan["depends_on"]:
        if table[dependency]["status"] != "PASS":
            raise ValueError("prerequisite is not current PASS: " + dependency)
        dependencies[dependency] = router.sha_file(root / f".plan/evidence/{dependency}.json")
    gates = registration(root, plan)
    if case and case not in gates:
        raise ValueError("case is not a registered required gate: " + case)
    before = router.snapshot_for_plan(root, plan, INDEX)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:12]
    results, artifact_paths, limits = [], [], []
    selected = [case] if case else plan["required_gates"]
    for gate_id in selected:
        result, artifacts, report = run_gate(root, gates[gate_id], run_id)
        results.append(result)
        artifact_paths.extend(artifacts)
        if isinstance(report, dict):
            supplied_limits = report.get("known_limits", [])
            if isinstance(supplied_limits, list):
                limits.extend(str(item) for item in supplied_limits)
        print(json.dumps({"gate": gate_id, "status": result["status"], "assertions": result["assertions"],
                          "exit_code": result["exit_code"], "log": result["log"]}), flush=True)
    after = router.snapshot_for_plan(root, plan, INDEX)
    after_head = git_head(root)
    changed = before != after
    changed = changed or before_head != after_head
    changed_dependencies = any(router.sha_file(root / f".plan/evidence/{dependency}.json") != digest
                               for dependency, digest in dependencies.items())
    passed = all(result["status"] == "PASS" for result in results) and not changed and not changed_dependencies
    if case:
        print(json.dumps({"plan_id": plan_id, "partial": True, "status": "PASS" if passed else "FAIL",
                          "evidence_written": False}))
        return passed
    evidence = {"plan_id": plan_id, "pack_version": INDEX["pack_version"],
                "status": "PASS" if passed else "BLOCKED", "project_id": project["project_id"],
                "tested_at": now(), "tested_head": after_head,
                "source_snapshot": after, "dependency_evidence_sha256": dependencies,
                "gates": results, "artifacts": [{"path": name, "sha256": router.sha_file(router.safe_path(root, name))}
                                                for name in sorted(set(artifact_paths))],
                "known_limits": sorted(set(limits))}
    if not passed:
        evidence["blocker"] = "source/dependency changed during verification" if changed or changed_dependencies else "required gates failed: " + ", ".join(r["id"] for r in results if r["status"] != "PASS")
    atomic_json(router.safe_path(root, f".plan/evidence/{plan_id}.json"), evidence)
    if passed:
        completed = {entry["id"]: entry for entry in states if entry["status"] == "PASS"}
        state, reasons = router.check_evidence(root, plan, INDEX, completed)
        if state != "PASS":
            evidence["status"] = "BLOCKED"
            evidence["blocker"] = "generated evidence failed router validation: " + "; ".join(reasons)
            atomic_json(root / f".plan/evidence/{plan_id}.json", evidence)
            passed = False
    print(json.dumps({"plan_id": plan_id, "partial": False, "status": "PASS" if passed else "BLOCKED",
                      "evidence": f".plan/evidence/{plan_id}.json"}))
    return passed


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    check = commands.add_parser("verify")
    check.add_argument("plan_id")
    check.add_argument("--case")
    check.add_argument("--all-predecessors", action="store_true")
    args = parser.parse_args()
    root = args.repo.resolve(strict=True)
    if args.action == "status":
        print(json.dumps(router.inspect(root, INDEX), ensure_ascii=False, indent=2))
        return 0
    try:
        plan = plan_for(args.plan_id)
        if args.all_predecessors and args.case:
            raise ValueError("--case and --all-predecessors cannot be combined")
        if args.all_predecessors:
            required = set()
            def visit(pid):
                for dependency in plan_for(pid)["depends_on"]:
                    if dependency not in required:
                        required.add(dependency)
                        visit(dependency)
            visit(plan["id"])
            for predecessor in INDEX["plans"]:
                if predecessor["id"] in required and not verify(root, predecessor["id"]):
                    return 1
        return 0 if verify(root, args.plan_id, args.case) else 1
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc), "evidence_written": False}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
