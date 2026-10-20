"""Bound main-profile startup observation; no new Dataset, Group, Run or TLS work."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from deploy.phase1 import acceptance, assets, lifecycle, operator
from deploy.phase1.config import profile_paths


def main() -> None:
    os.environ.update(PQFIN_DEMO_PROFILE="main", DEMO_MODE="true")
    state = operator.status()
    assert state["status"] == "running"
    # Observe through the public API as the fixed synthetic actor; an external
    # observer does not configure an API/worker runtime or claim manager ancestry.
    paths = profile_paths()
    manifest = assets._read_manifest()
    checks = acceptance.Checks()
    token = acceptance._login(paths, checks)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def read(url: str, *, authenticated: bool = False) -> bytes:
        headers = {"Authorization": "Bearer " + token} if authenticated else {}
        with opener.open(urllib.request.Request(url, headers=headers), timeout=20) as response:
            assert response.status == 200
            body = response.read(8 * 1024 * 1024 + 1)
            assert len(body) <= 8 * 1024 * 1024
            return body

    options = acceptance._data((200, json.loads(read("http://127.0.0.1:19528/api/v1/business/pqc/v1/experiment-options", authenticated=True))))
    assert options["control_contract_version"] == "1.1.0"
    html = read("http://127.0.0.1:19528/login")
    assert b'id="app"' in html
    scripts = re.findall(rb'<script[^>]+src="(/assets/[A-Za-z0-9_.-]+\.js)"', html)
    assert scripts
    for script in scripts:
        assert read("http://127.0.0.1:19528" + script.decode())
    token = ""

    with sqlite3.connect(paths["database"].as_uri() + "?mode=ro", uri=True) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"biz_pqc_dataset_request", "biz_pqc_experiment_admission", "biz_pqc_experiment_group", "biz_pqc_experiment_case"} <= tables
    backups = []
    root = paths["application"] / "migration-backups"
    for path in sorted(root.glob("pre-0003-*.json")):
        record = json.loads(lifecycle._private_file(path))
        backup = Path(record["backup"])
        assert backup.parent == root and backup.resolve(strict=True) == backup
        assert hashlib.sha256(backup.read_bytes()).hexdigest() == record["sha256"]
        backups.append({"file": str(backup), "sha256": record["sha256"], "quick_check": record["quick_check"]})
    assert backups
    value = {
        "status": "PASS",
        "scope": "P10 main startup, explicit upgrade and restart observations",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "runtime": state,
        "ui_evidence_plan_id": manifest["build_inputs"]["ui_evidence_plan_id"],
        "dist_sha256": manifest["dist_sha256"],
        "login_and_entry_scripts_http": 200,
        "authenticated_options_through_static_proxy": True,
        "control_contract_version": options["control_contract_version"],
        "experiment_schema_present": True,
        "migration_backups": backups,
        "business_workloads_created": 0,
        "formal_p10_release_gates_revalidated": False,
    }
    destination = assets.ROOT / ".plan/evidence/experiment-settings-01-startup.json"
    destination.write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps({"status": "PASS", "profile": "main", "authenticated_options": True, "static_assets": True, "migration_backup_verified": True}))


if __name__ == "__main__":
    main()
