"""Archive this exact obsolete G05 cleanup marker after bounded idle proof."""
import asyncio
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

RUN_ID = "973113f6-d21f-4101-86a8-94920c0ea675"

async def cleanup():
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.domain.models import RunMetadata
        from app.business.pqc.orchestration import runtime_files as files
        from native.core.launcher import PRIVATE_ROOT
        from app.system.models import User
        path = files.RUNS / "p07-cleanup-blocked.json"
        original = files.read(path, 8192)
        marker = fixtures._strict_json(original)
        assert marker["gate_id"] == "P07-G05" and RUN_ID in marker["run_ids"]
        assert marker["actor"]["user_id"] == 62 and marker["actor"]["user_name"] == "p07uf1bc5a672f8c"
        assert len(marker["run_ids"]) == 4
        assert await User.filter(id=62, user_name="p07uf1bc5a672f8c").exists()
        rows = await RunMetadata.filter(run_id__in=marker["run_ids"], owner_id="62").limit(5).values("run_id", "state")
        assert len(rows) == 4 and {str(row["run_id"]) for row in rows} == set(marker["run_ids"])
        assert all(row["state"] in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"} for row in rows)
        assert not await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).exists()
        assert not (files.RUNS / "active-worker.json").exists()
        descriptor = os.open(files.RUNS / "worker.lock", os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            controlled = []
            for proc in Path("/proc").iterdir():
                if not proc.name.isdecimal() or fixtures.safe_proc_identity(int(proc.name)) is None:
                    continue
                try:
                    cwd = (proc / "cwd").resolve(strict=True)
                    in_controlled = cwd.is_relative_to(PRIVATE_ROOT) or cwd.is_relative_to(files.RUNS.parent / "transport/calls")
                    if in_controlled:
                        controlled.append(int(proc.name))
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    continue
            assert controlled == []
            result = {"gate_id": "P07-G05", "raw": ".plan/evidence/raw/P07/20261003T063636-7cee830661d3/P07-G05.json",
                "marker": marker, "marker_sha256": hashlib.sha256(original).hexdigest(),
                "runs": [{"run_id": str(row["run_id"]), "state": row["state"]} for row in rows],
                "no_nonterminal_runs": True, "no_active_lease": True, "worker_lock_free": True,
                "no_live_controlled_workspace_processes": True, "actor_and_dataset_and_run_retained": True,
                "no_signals_or_resend_or_database_change": True,
                "action": "archive then remove only this exact obsolete cleanup marker"}
            out = ROOT / ".plan/reviews/P07-G05-native-fixture-cleanup.json"
            out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            assert files.read(path, 8192) == original
            path.unlink()
            return {"marker_removed": True, "exact_run_terminal": True, "worker_slot_idle": True}
        finally:
            os.close(descriptor)
    finally:
        await Tortoise.close_connections()

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    result = asyncio.run(cleanup())
print(json.dumps(result))
