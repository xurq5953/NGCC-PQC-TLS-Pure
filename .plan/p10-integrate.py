"""Root-only promotion of reviewed P10 preparations after prerequisite closure."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
MAPPING = {
    "config.py": "p10-config/config.py",
    "provision.py": "p10-config/provision.py",
    "entrypoint.py": "p10-config/entrypoint.py",
    "worker.py": "p10-config/worker.py",
    "assets.py": "p10-assets-reviewed/assets.py",
    "reset.py": "p10-reset-reviewed/reset.py",
    "lifecycle.py": "p10-scripts/lifecycle.py",
    "web.conf.template": "p10-scripts/web.conf.template",
    "manager.py": "p10-manager/manager.py",
    "acceptance.py": "p10-acceptance/acceptance.py",
    "runtime.py": "p10-acceptance/runtime.py",
    "namespace.py": "p10-namespace-reviewed/namespace.py",
    "offline_demo.py": "p10-demo-reviewed/offline_demo.py",
    "browser_driver.mjs": "p10-demo-reviewed/browser_driver.mjs",
    "gates.py": "p10-gates-reviewed/gates.py",
    "acceptance_actions.py": "p10-gates-reviewed/acceptance_actions.py",
    "cli.py": "p10-root-wrapper/cli.py",
    "Justfile": "p10-root-wrapper/Justfile",
    "run.sh": "p10-root-wrapper/run.sh",
}


def main() -> None:
    if sys.argv[1:]:
        raise RuntimeError("Fixed promotion accepts no caller-selected targets")
    for plan in ("P08", "P09"):
        value = json.loads((ROOT / f".plan/evidence/{plan}.json").read_text(encoding="utf-8"))
        assert value["status"] == "PASS" and all(item["status"] == "PASS" for item in value["gates"])
    owner = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text(encoding="utf-8"))
    assert owner["agent_session"] == OWNER and owner["plan_id"] == "P10"
    target = ROOT / "deploy/phase1"
    docs = ROOT / "docs/phase1"
    assert not target.exists() and not docs.exists()
    contents = {}
    for name, source in MAPPING.items():
        path = ROOT / ".plan/prep" / source
        assert path.is_file() and not path.is_symlink()
        raw = path.read_text(encoding="utf-8")
        if name == "manager.py":
            guard = 'raise SystemExit("PREPARATION_ONLY: integrate explicit provision/start adapters before using this draft")'
            assert raw.count(guard) == 1
            raw = raw.replace(guard, "main()")
        contents[name] = raw
    target.mkdir()
    (target / "__init__.py").write_text('"""Fixed first-stage release operations."""\n', encoding="utf-8", newline="\n")
    for name, raw in contents.items():
        (target / name).write_text(raw, encoding="utf-8", newline="\n")
    docs.mkdir()
    for source in sorted((ROOT / ".plan/prep/p10-docs").glob("*.md")):
        assert source.is_file() and not source.is_symlink()
        (docs / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    registration = {
        "plan_id": "P10", "pack_version": "1.0.0",
        "gates": [{
            "id": f"P10-G0{i}",
            "command": ["{repo}/.runtime/tools/just", "--justfile", "{repo}/deploy/phase1/Justfile", "gate", f"P10-G0{i}"],
            "cwd": ".", "timeout_seconds": timeout,
        } for i, timeout in enumerate((1200, 1800, 3600, 1200, 1800, 1200), 1)],
    }
    registration_path = ROOT / ".plan/gates/P10.json"
    assert not registration_path.exists()
    registration_path.write_text(json.dumps(registration, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"status": "REVIEWED_SOURCE_PROMOTED", "formal_pass": False, "release_files": sorted(contents), "docs": sorted(path.name for path in docs.iterdir())}))


if __name__ == "__main__":
    main()
