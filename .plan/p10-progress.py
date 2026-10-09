"""Bounded read-only aggregate progress from only the two synthetic P10 databases."""
from pathlib import Path
import json
import os
import sqlite3
import stat
from urllib.parse import quote

from profiles.tls import gateway


for profile in ("main", "clean"):
    path = gateway.RUNTIME / f"application-p10-{profile}/application.sqlite3"
    if not path.exists():
        continue
    info = path.lstat()
    assert path.resolve(strict=True) == path and not path.is_symlink()
    assert stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
    assert info.st_uid == os.getuid() and info.st_nlink == 1
    connection = sqlite3.connect("file:" + quote(str(path)) + "?mode=ro", uri=True, timeout=2)
    try:
        connection.execute("PRAGMA query_only=ON")
        rows = connection.execute(
            "SELECT r.state, (SELECT count(*) FROM biz_pqc_acceptance a WHERE a.run_id=r.run_id) "
            "FROM biz_pqc_run r ORDER BY r.created_at DESC LIMIT 3"
        ).fetchall()
        print(json.dumps({"profile": profile, "read_only": True, "recent_run_aggregates": [{"state": state, "item_result_rows": count} for state, count in rows], "identifiers_or_payment_fields_emitted": False}))
    finally:
        connection.close()
