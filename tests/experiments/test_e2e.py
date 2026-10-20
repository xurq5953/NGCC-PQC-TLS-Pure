"""Fail closed until the bound real stack can run the eight-Case browser gate."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    binding = json.loads((ROOT / ".plan/repo_binding.local.json").read_text())
    private = Path(binding["runtime_data_root"])
    database = private / "tls-payments/application/application.sqlite3"
    blockers = []
    if not database.is_file() or database.is_symlink():
        blockers.append("BOUND_APPLICATION_DATABASE_UNAVAILABLE")
    else:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(biz_pqc_dataset)")}
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"display_name", "deleted_at"} <= columns or not {"biz_pqc_experiment_group", "biz_pqc_experiment_case", "biz_pqc_dataset_request"} <= tables:
                blockers.append("REVIEWED_0003_MIGRATION_REQUIRES_TARGET_APPROVAL")
    for port in (16379, 20999, 20443, 21443):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                pass
        except OSError:
            blockers.append(f"REQUIRED_ENDPOINT_UNAVAILABLE:{port}")
    if blockers:
        print(json.dumps(dict(gate="G10", status="BLOCKED", assertions=0, blockers=blockers, synthetic_fallback=False)))
        return 2
    return subprocess.run(
        [str(ROOT / ".runtime/tools/just"), "--justfile", str(ROOT / "tests/ui/pqc/Justfile"), "gate", "P08-G05"],
        cwd=ROOT,
        env={**os.environ, "PQFIN_EXPERIMENT_E2E": "true", "PLAN_GATE_ID": "P08-G05", "PLAN_GATE_RUN_ID": "experiment-settings-" + uuid4().hex},
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
