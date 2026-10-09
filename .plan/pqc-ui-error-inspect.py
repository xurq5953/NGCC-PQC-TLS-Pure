"""Read bounded exception labels and schema metadata; never export business rows or secrets."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import stat

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(json.loads((ROOT / ".plan/environment.lock.json").read_bytes())["runtime_data_root"])
assert Path.cwd() == ROOT and os.getuid() == 1000


def checked(path: Path) -> None:
    assert path.is_relative_to(DATA) and path.resolve() == path
    info = path.lstat()
    assert stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
    assert not stat.S_IMODE(info.st_mode) & 0o022


output = dict(read_only=True, business_rows_read=False, private_log_text_exported=False, runtimes=[])
for label, database, log_root, stdout in (
    ("framework-19999", DATA / "framework/data/fastsoyadmin.sqlite3", DATA / "framework/logs", DATA / "framework/logs/backend.log"),
    ("p10-main-20999", DATA / "tls-payments/application-p10-main/application.sqlite3", DATA / "tls-payments/application-p10-main/logs", DATA / "tls-payments/p10-main/services/api.log"),
):
    checked(database)
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'biz_pqc_%' ORDER BY name LIMIT 40")]
        schema = {}
        for table in tables:
            assert re.fullmatch(r"biz_pqc_[a-z_]+", table)
            schema[table] = [row[1] for row in connection.execute('PRAGMA table_info("' + table + '")')]
    paths = [stdout]
    for relative in ("info", "error", "warning", ""):
        paths.extend(sorted((log_root / relative).glob("*.log"))[-2:])
    logs = []
    for path in dict.fromkeys(paths):
        if not path.exists():
            continue
        checked(path)
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 1024 * 1024))
            tail = stream.read(1024 * 1024).decode("utf-8", errors="replace")
        problems = []
        for line in tail.splitlines():
            if "OperationalError" not in line and "no such table:" not in line and "no such column:" not in line:
                continue
            timestamp = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", line)
            names = re.findall(r"no such (table|column): ([A-Za-z_][A-Za-z0-9_.]*)", line)
            problems.append(dict(timestamp=timestamp.group() if timestamp else None, operational_error="OperationalError" in line, missing_identifiers=names, database_locked="database is locked" in line))
        logs.append(dict(path=path.relative_to(DATA).as_posix(), problems=problems[-20:]))
    output["runtimes"].append(dict(runtime=label, pqc_schema=schema, logs=logs))
destination = ROOT / ".plan/changes/PQC-ui-5001-inspection-20261009.json"
destination.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
print(json.dumps(output))
