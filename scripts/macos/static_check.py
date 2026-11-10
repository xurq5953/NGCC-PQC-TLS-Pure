"""Parse migration sources without importing the application or running tests."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, text=True).splitlines()
    checked, errors = [], []
    for name in sorted(set(names)):
        if not name.endswith(".py") or not name.startswith(("native/", "benchmark/", "profiles/", "worker/", "scripts/macos/", "app/business/pqc/")):
            continue
        try:
            ast.parse((ROOT / name).read_text(encoding="utf-8-sig"), filename=name)
            checked.append(name)
        except (SyntaxError, UnicodeError) as error:
            errors.append({"path": name, "error": str(error)})
    report = {"mode": "static-only", "executed_tests": 0, "apple_hardware_validation": "pending", "parsed_python_files": len(checked), "errors": errors}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)
    changed = subprocess.check_output(["git", "-c", "core.safecrlf=false", "diff", "--name-only"], cwd=ROOT, text=True).splitlines()
    python_files = [name for name in changed if name.endswith(".py")]
    if python_files:
        subprocess.run([sys.executable, "-m", "ruff", "check", "--select", "E9,F63,F7,F82", *python_files], cwd=ROOT, check=True)
    for name in sorted(set(changed) | {name for name in names if name.startswith("scripts/macos/")}):
        if name.endswith(".sh"):
            subprocess.run(["bash", "-n", str(ROOT / name)], check=True)
    javascript = [name for name in changed if name.endswith(".mjs")]
    if javascript:
        bundled = ROOT / ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
        node = shutil.which("node") or (str(bundled) if bundled.is_file() else None)
        if node is None:
            raise RuntimeError("Node is required for the migrated browser scripts' static syntax check")
        for name in javascript:
            subprocess.run([node, "--check", str(ROOT / name)], check=True)


if __name__ == "__main__":
    main()
