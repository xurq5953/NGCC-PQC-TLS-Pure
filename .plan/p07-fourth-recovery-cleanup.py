"""Recover only the exact fourth-G05 owned Run through the original engine."""
import asyncio
from collections import Counter
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

RUN = "cce7ca18-5e87-4aef-a23b-404a0f9805e8"
DIAG = ROOT / ".plan/reviews/P07-G05-fourth-recovery-actual-diagnostic.json"


async def cleanup():
    diagnostic = json.loads(DIAG.read_text(encoding="utf-8"))
    assert diagnostic["run_id"] == RUN and diagnostic["actor_id"] == 87
    assert json.loads((ROOT / ".plan/reviews/P07-attempt-precision-final-review.json").read_text())["findings"] == []
    change = json.loads((ROOT / ".plan/changes/P07-C08-attempt-timestamp-precision.json").read_text())
    assert change["unit_validation"]["exit_code"] == 0
    assert all(hashlib.sha256((ROOT/name).read_bytes()).hexdigest() == sha for name, sha in change["unit_source_files_sha256"].items())
    assert not (ROOT / ".plan/claims/measurement.lock").exists()
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.domain.models import Acceptance, AttemptRecord, RunMetadata
        from app.business.pqc.orchestration import runtime_files as files
        from app.system.models import User
        from native.core.launcher import PRIVATE_ROOT
        from worker.pqc import engine
        from worker.pqc.lease import SingleWorkerLease, identity

        marker_path = files.RUNS / "p07-cleanup-blocked.json"
        marker_bytes = files.read(marker_path, 8192)
        assert hashlib.sha256(marker_bytes).hexdigest() == diagnostic["marker_sha256"]
        marker = fixtures._strict_json(marker_bytes)
        assert marker == diagnostic["marker"] and marker["unregistered_workers"] == []
        assert await User.filter(id=87, user_name="p07u88f52f10f95c").limit(1).exists()
        runs = await RunMetadata.filter(run_id__in=marker["run_ids"], owner_id="87").limit(6).values("run_id", "state")
        assert len(runs) == 5 and {str(row["run_id"]) for row in runs} == set(marker["run_ids"])
        active = await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).limit(7).values("run_id", "owner_id", "state")
        assert active == [{"run_id": UUID(RUN), "owner_id": "87", "state": "RUNNING"}]
        lease = fixtures._strict_json(files.read(files.RUNS / "active-worker.json", 65536))
        assert lease == diagnostic["active_lease"] and lease["run_id"] == RUN
        assert identity(lease["worker"]["pid"]) is None
        before = await Acceptance.filter(run_id=UUID(RUN)).limit(101).values("payment_id", "state")
        assert len(before) == 100 and all(row["state"] == "ACCEPTED" for row in before)
        assert await AttemptRecord.filter(run_id=UUID(RUN)).count() == 1
        observations_path = files.run_directory(RUN) / "observations.json"
        observations_before = files.read(observations_path) if observations_path.exists() else None

        # Original lease validates PID/start/UID/argv and controlled workspace
        # roots, then stops any exact orphan and removes only recorded storage.
        with SingleWorkerLease() as owned_lease:
            assert owned_lease.previous == lease
            await engine.recover(owned_lease)
            assert owned_lease.previous is None

        after = await Acceptance.filter(run_id=UUID(RUN)).limit(101).values("payment_id", "state")
        assert sorted(before, key=lambda row: row["payment_id"]) == sorted(after, key=lambda row: row["payment_id"])
        assert await AttemptRecord.filter(run_id=UUID(RUN)).count() == 1
        attempt = await AttemptRecord.filter(run_id=UUID(RUN)).limit(1).values("state", "reason_code")
        assert attempt == [{"state": "UNKNOWN", "reason_code": "RECOVERY_REQUIRED"}]
        assert not await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).exists()
        assert not (files.RUNS / "active-worker.json").exists()
        if observations_before is not None:
            assert files.read(observations_path) == observations_before
        for child in lease["children"]:
            assert identity(child["identity"]["pid"]) is None
        for workspace in lease["workspaces"]:
            assert not Path(workspace["path"]).exists()
        controlled = []
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal() or fixtures.safe_proc_identity(int(proc.name)) is None:
                continue
            try:
                cwd = (proc / "cwd").resolve(strict=True)
                if cwd.is_relative_to(PRIVATE_ROOT) or cwd.is_relative_to(files.RUNS.parent / "transport/calls"):
                    controlled.append(int(proc.name))
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        assert controlled == []
        saved = await RunMetadata.filter(run_id=UUID(RUN), owner_id="87").limit(1).values("state", "result_snapshot")
        assert saved[0]["state"] == "RECOVERY_REQUIRED" and saved[0]["result_snapshot"]["counts"]["accepted"] == 100
        assert files.read(marker_path, 8192) == marker_bytes
        result = {"recorded_at": datetime.now(timezone.utc).isoformat(), "run_id": RUN,
            "raw": diagnostic["raw"], "marker": marker, "marker_sha256": diagnostic["marker_sha256"],
            "recovery_entrypoint": "SingleWorkerLease + engine.recover", "run_state": saved[0]["state"],
            "counts": saved[0]["result_snapshot"]["counts"], "accepted_partition_unchanged": dict(Counter(row["state"] for row in after)),
            "attempt_count_before_and_after": 1, "attempt_state": "UNKNOWN", "no_resend": True,
            "no_nonterminal_runs": True, "no_active_lease": True, "no_live_controlled_workspace_processes": True,
            "recorded_owned_workspaces_cleaned": True, "marker_removed": False,
            "actor_and_dataset_and_run_retained": True, "no_direct_sql_or_business_row_deletion": True}
        out = ROOT / ".plan/reviews/P07-fourth-failure-owned-recovery-cleanup.json"
        out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        marker_path.unlink()
        result["marker_removed"] = True
        out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return {key: result[key] for key in ("run_id", "run_state", "counts", "no_resend", "no_nonterminal_runs", "no_active_lease", "marker_removed")}
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(cleanup())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {"error": _safe_failure(error), "cleanup_complete": False}
print(json.dumps(result))
if "error" in result:
    raise SystemExit(1)
