"""Bound entry point. Each gate reports its actual outcome, never fixture PASS."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def command(*argv):
    return subprocess.run(list(argv), cwd=ROOT, check=False).returncode


def module(name, *args):
    return command(sys.executable, "-B", "-m", name, *args)


def main():
    target = sys.argv[1]
    if target == "readers":
        return module("tests.experiments.test_readers")
    if target == "recheck":
        return module("tests.experiments.test_recheck")
    if target == "resume-checks":
        return module("tests.experiments.evidence", "--resume")
    if target == "live-process":
        return module("tests.experiments.test_live_process")
    if target == "target-fault-start":
        from tests.experiments.target_runtime import start_fault_bank

        print(json.dumps(start_fault_bank()))
        return 0
    if target == "browser-options":
        return subprocess.run(
            [str(ROOT / ".runtime/tools/just"), "--justfile", str(ROOT / "tests/ui/pqc/Justfile"), "gate", "P08-G03"],
            cwd=ROOT,
            env={**os.environ, "PLAN_GATE_ID": "P08-G03", "PLAN_GATE_RUN_ID": "experiment-options-" + uuid4().hex},
            check=False,
        ).returncode
    if target == "abort-browser":
        return module("tests.experiments.target_runtime", target)
    if target in {"target-backup", "target-migrate", "target-start", "target-restart", "target-progress"}:
        return module("tests.experiments.target_runtime", target.removeprefix("target-"))
    if target == "generate":
        for name in ("define_common", "define_experiments", "assemble_schema", "generate_types", "freeze"):
            code = module("tools.contracts." + name)
            if code:
                return code
        return 0
    if target in {"fmt", "check"}:
        return command(str(ROOT / ".runtime/tools/just"), target)
    if target == "history":
        binding = json.loads((ROOT / ".plan/repo_binding.local.json").read_text())
        application = Path(binding["runtime_data_root"]) / "tls-payments/application"
        settings = application / "settings.json"
        if not settings.is_file() or settings.is_symlink():
            print(json.dumps(dict(status="BLOCKED", reason="Bound application settings unavailable")))
            return 2
        env = {**os.environ, **json.loads(settings.read_text()), "PYTHONPATH": str(ROOT) + os.pathsep + str(application)}
        env.pop("TORTOISE_ORM", None)
        return subprocess.run(
            [
                str(ROOT / ".runtime/tools/uv"),
                "run",
                "--project",
                str(Path(binding["runtime_data_root"]) / "framework/project"),
                "--no-sync",
                "--offline",
                "--python",
                sys.executable,
                "tortoise",
                "--config",
                "app.core.config.TORTOISE_ORM",
                "history",
            ],
            cwd=application,
            env=env,
            check=False,
        ).returncode
    if target == "migration":
        return module("tests.experiments.migration")
    if target == "format-sources":
        paths = ("app/business/pqc", "worker/pqc", "tests/experiments", "tools/contracts/define_experiments.py", "tools/contracts/experiment_validation.py")
        code = module("ruff", "format", *paths)
        return code or module("ruff", "check", "--fix", *paths)
    if target == "typecheck":
        return command(str(ROOT / ".runtime/tools/uv"), "run", "basedpyright", "--pythonpath", sys.executable, "app")
    if target == "frontend-format":
        from tests.ui.pqc import runtime

        runtime.sync_sources()
        raw = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all", "--", "web/src/service/pqc", "web/src/views/pqc"], cwd=ROOT, text=True)
        relatives = [Path(row[3:]) for row in raw.splitlines() if "generated" not in Path(row[3:]).parts and Path(row[3:]).suffix in {".ts", ".vue"}]
        runtime.call([str(runtime.TOOLS / "pnpm"), "exec", "oxlint", "--fix", *[str(path.relative_to("web")) for path in relatives]])
        runtime.call([str(runtime.TOOLS / "pnpm"), "exec", "eslint", "--fix", *[str(path.relative_to("web")) for path in relatives]])
        runtime.call([str(runtime.TOOLS / "pnpm"), "exec", "oxfmt", "--write", *[str(path.relative_to("web")) for path in relatives]])
        for row in raw.splitlines():
            relative = Path(row[3:])
            if "generated" not in relative.parts and relative.suffix in {".ts", ".vue"}:
                shutil.copyfile(runtime.WEB / relative.relative_to("web"), ROOT / relative)
        return 0
    if target == "sources":
        from deploy.phase1 import package_material

        value = package_material._source_allowlist(ROOT, project_id=package_material.PROJECT_ID)
        (ROOT / "deploy/phase1/source-files.json").write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(dict(status="GENERATED", files=len(value["files"]), release_gates_revalidated=False)))
        prior = json.loads(subprocess.check_output(["git", "show", "HEAD:contracts/v1/contract.lock.json"], cwd=ROOT))
        current = json.loads((ROOT / "contracts/v1/contract.lock.json").read_text())
        target_record = ROOT / ".plan/changes/experiment-settings-01-target.json"
        changes = dict(
            plan_id="EXPERIMENT-SETTINGS-01",
            core_schema_version="1.0.0",
            control_contract_version="1.1.0",
            old_contract_sha256=prior["contract_sha256"],
            new_contract_sha256=current["contract_sha256"],
            migration="app/business/pqc/business/migrations/0003_experiment_settings.py",
            sql=".plan/changes/experiment-settings-01.sql",
            target_applied=bool(target_record.exists() and json.loads(target_record.read_text()).get("migrated")),
            modified_files=subprocess.check_output(["git", "diff", "--name-only"], cwd=ROOT, text=True).splitlines(),
            new_files=subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT, text=True).splitlines(),
        )
        (ROOT / ".plan/changes/experiment-settings-01.json").write_text(json.dumps(changes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    if target == "contracts":
        for name in ("assemble_schema", "generate_types", "freeze"):
            code = module("tools.contracts." + name, "--check")
            if code:
                return code
        for gate in range(1, 7):
            code = module("tools.contracts.test_contracts", f"P02-G{gate:02d}")
            if code:
                return code
        return 0
    if target == "integration":
        return module("tests.experiments.test_integration") or module("tests.experiments.test_process")
    if target in {"unit", "e2e", "process"}:
        return module("tests.experiments.test_" + target)
    if target == "all":
        return module("tests.experiments.evidence")
    if target == "repair":
        return module("tests.experiments.evidence", "--failed")
    if target == "live":
        return module("tests.experiments.evidence", "--live")
    if target == "source-check":
        node = str(ROOT / ".runtime/tools/node-v24.16.0-linux-x64/bin/node")
        for path in ("tests/experiments/experiment-flow.mjs", "tests/ui/pqc/browser/driver.mjs", "tests/ui/pqc/frontend.mjs", "deploy/phase1/browser_driver.mjs"):
            code = command(node, "--check", path)
            if code:
                return code
        code = command("git", "diff", "--check")
        return code or module("tools.planctl", "status")
    raise ValueError("Unknown gate")


if __name__ == "__main__":
    raise SystemExit(main())
