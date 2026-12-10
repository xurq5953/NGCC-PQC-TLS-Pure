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
    "route": ("tools/planctl.py", {"status"}),
    "framework": ("scripts/bootstrap/framework/Justfile", {"start", "stop", "status", "selftest", "doctor"}),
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
        if not re.fullmatch(r"P0[1-4]", args.action):
            parser.error("a registered Plan ID (P01-P04) is required")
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
