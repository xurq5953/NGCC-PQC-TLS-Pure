"""Host stdlib bridge to this project's fixed WSL Just/Plan commands."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CHOICES = {
    "experiment": (".plan/experiment-validation-Justfile", {"syntax", "quality", "recovery-tests", "cycle", "start", "restart", "stop", "status"}),
    "ui-diagnostic": (".plan/pqc-ui-diagnostic-Justfile", {"inspect", "main-readcheck"}),
    "p10-diagnostic": (".plan/p10-startup-diagnostic-Justfile", {"inspect", "retire-configs", "progress", "namespace-inspect", "namespace-retire", "native-inspect", "native-retire", "proc-inspect", "proc-closed-inspect", "parent-proc-probe", "parent-binding-probe", "namespace-current-retire", "namespace-bootstrap2-retire", "clean-failure-logs", "clean-demo-recovery", "namespace-browser-recovery", "redis-readiness-probe", "clean-startup-probe", "browser-syntax", "unstarted-verify-stop", "dead-state-inspect", "dead-state-retire", "dead-state-confirm"}),
    "route": ("tools/planctl.py", {"status"}),
    "p10": ("deploy/phase1/Justfile", {"fmt", "prepare-assets", "prepare-package", "provision-main", "provision-clean", "start-demo", "stop-demo", "health-check", "status"}),
    "p08-recovery": (".plan/p08-exact-recovery-Justfile", {"inspect", "clear"}),
    "p09-diagnostic": (".plan/p09-diagnostic-Justfile", {"failure-inspect"}),
    "p10-preflight": (".plan/p10-preflight-Justfile", {"namespace-probe"}),
    "framework": ("scripts/bootstrap/framework/Justfile", {"start", "stop", "status", "selftest", "doctor"}),
    "p08": ("tests/ui/pqc/Justfile", {"fmt", "prepare", "sync", "unit", "smoke", "framework-diagnostic", "typecheck", "build", "tool-inspect", "export-routes", "generate-routes", "browser-install", "browser-curl-install", "browser-diagnose", "browser-library", "seed-actor", "seed-reconcile", "actor-cleanup", "install-status", "cleanup-failed-start"}),
    "p09": ("tests/phase1/Justfile", {"unit", "check", "fmt", "fault-bank-start", "fault-bank-restore", "fault-bank-status"}),
    "p05": (".plan/p05-c08-Justfile", {"fmt"}),
    "p07": (".plan/p07-catalog-Justfile", {"fixture-token-check", "jwt-inspect", "catalog", "timeout-inspect", "restored-inspect", "timeout-monitor", "native-inspect", "native-cleanup", "clock-probe", "curl-clock-inspect", "recovery-inspect", "recovery-cleanup", "attempt-fmt"}),
    "c08": (".plan/c08-Justfile", {"unit", "fmt"}),
    "runs": ("tests/runs/Justfile", {"unit", "check", "fmt", "fault-bank-start", "fault-bank-restore", "fault-bank-status"}),
    "bank": ("worker/pqc/Justfile", {"bank-start", "bank-stop", "bank-status"}),
    "gateway": ("deploy/pqfin-tls/Justfile", {"status"}),
}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("verify", *CHOICES))
    parser.add_argument("action")
    parser.add_argument("--case")
    args = parser.parse_args()
    binding = json.loads((ROOT / ".plan/repo_binding.local.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / ".plan/environment.lock.json").read_text(encoding="utf-8"))
    assert binding["runtime_kind"] == "wsl" and binding["wsl_distro"] == "Ubuntu-24.04"
    repo = binding["runtime_repo_root"]
    assert repo == lock["runtime_repo_root"]
    if args.kind == "verify":
        if not re.fullmatch(r"P(?:0[1-9]|10)", args.action):
            parser.error("a fixed Plan ID is required")
        python = lock["runtime_data_root"] + "/framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12"
        argv = [python, "-u", "-B", "tools/planctl.py", "verify", args.action]
        if args.case:
            if not re.fullmatch(re.escape(args.action) + r"-G0[1-9]", args.case):
                parser.error("case must belong to the selected Plan")
            argv += ["--case", args.case]
    elif args.kind == "route":
        if args.action != "status" or args.case:
            parser.error("a fixed read-only Plan status action is required")
        python = lock["runtime_data_root"] + "/framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12"
        argv = [python, "-u", "-B", "tools/planctl.py", "status"]
    else:
        justfile, actions = CHOICES[args.kind]
        if args.action not in actions or args.case:
            parser.error("unregistered fixed Just action")
        argv = [repo + "/.runtime/tools/just", "--justfile", justfile, args.action]
    script = "set -eu\ncd " + shlex.quote(repo) + "\nexport PYTHONDONTWRITEBYTECODE=1\nexport PATH=" + shlex.quote(repo + "/.runtime/tools") + ":$PATH\n" + shlex.join(argv) + "\n"
    process = subprocess.Popen(["wsl.exe", "-d", "Ubuntu-24.04", "--", "bash", "-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    process.stdin.write(script.encode("utf-8"))
    process.stdin.close()
    for line in process.stdout:
        print(line.decode("utf-8", errors="replace"), end="", flush=True)
    return process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
