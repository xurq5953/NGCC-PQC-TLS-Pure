"""Export declarations for Apple Silicon acceptance without collecting tests."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    files = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    python, native, browser, frontend = [], [], [], []
    for name in files:
        if name.endswith(".py") and Path(name).name.startswith("test_"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8-sig"))
            tests = [node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")]
            python.append({"path": name, "declared_test_functions": tests, "status": "pending_on_mac"})
        elif name.startswith("tests/native/") and name.endswith(".c"):
            native.append({"path": name, "status": "pending_on_mac"})
        elif name.endswith(".mjs") and name.startswith("tests/"):
            browser.append({"path": name, "status": "pending_on_mac"})
        elif name.startswith("web/") and name.endswith((".test.ts", ".spec.ts")):
            frontend.append({"path": name, "status": "pending_on_mac"})
    algorithms = {}
    for name in ("ngcc-pilot/registry.json", "ngcc-pilot/parameter-registry.json", "native/nist/registry.json"):
        algorithms[name] = [
            {
                "id": row["id"],
                "family": row.get("family"),
                "kind": row.get("kind"),
                "parameter_set": row.get("parameter_set"),
                "status": "pending_on_mac",
                "source_machine_state": {key: row.get(key) for key in ("build_status", "primitive_status", "adaptation_status", "tls_eligible", "native_available")},
            }
            for row in json.loads((ROOT / name).read_text())["algorithms"]
        ]
    value = {
        "schema": "apple-silicon-acceptance-inventory-1",
        "method": "AST and registry declarations only; no pytest collection or execution",
        "target": "macos-arm64",
        "executed_tests": 0,
        "python_test_files": python,
        "native_c_tests": native,
        "browser_scripts": browser,
        "frontend_tests": frontend,
        "algorithm_registries": algorithms,
    }
    target = ROOT / "docs/apple-silicon/test-inventory.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps({
            "python_test_files": len(python),
            "declared_python_test_functions": sum(len(row["declared_test_functions"]) for row in python),
            "native_c_test_files": len(native),
            "browser_scripts": len(browser),
            "frontend_test_files": len(frontend),
            "algorithm_records": {name: len(rows) for name, rows in algorithms.items()},
        })
    )


if __name__ == "__main__":
    main()
