"""Read only metadata for the exact failed fourth G05 recovery stimulus."""
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

REPORT = ROOT / ".plan/evidence/raw/P07/20261003T081726-d9cdf8e07e66/P07-G05.json"


async def inspect():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    assert report["status"] == "FAIL" and report["report"]["assertions"] == 112
    start, end = (datetime.fromisoformat(report[key]) for key in ("started_at", "finished_at"))
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.business import repository as business
        from app.business.pqc.domain.models import AttemptRecord, Dataset, RunMetadata
        from app.business.pqc.orchestration import runtime_files as files
        from app.system.models import User
        from worker.pqc.lease import identity

        marker_bytes = files.read(files.RUNS / "p07-cleanup-blocked.json", 8192)
        marker = fixtures._strict_json(marker_bytes)
        assert marker["gate_id"] == "P07-G05" and len(marker["run_ids"]) == 5
        actor = marker["actor"]
        assert await User.filter(id=actor["user_id"], user_name=actor["user_name"]).limit(1).exists()
        candidates = await Dataset.filter(seed=0x5070505, owner_id=str(actor["user_id"])).order_by("-created_at").limit(17).values("dataset_id", "created_at")
        selected = [row for row in candidates if start <= row["created_at"].astimezone(timezone.utc) <= end]
        assert len(selected) == 1
        rows = await RunMetadata.filter(dataset_id=selected[0]["dataset_id"], owner_id=str(actor["user_id"])).limit(2).values("run_id", "state", "created_at")
        assert len(rows) == 1 and str(rows[0]["run_id"]) in marker["run_ids"]
        run = rows[0]
        attempts = await AttemptRecord.filter(run_id=run["run_id"]).order_by("attempt_id").limit(2)
        assert len(attempts) == 1 and attempts[0].state == "SENT"
        record = attempts[0]
        dto = business._attempt_dto(record)
        database_time = business._timestamp_key(record.started_at)
        projected_time = business._timestamp_key(dto["started_at"])
        delta_us = int((database_time - projected_time).total_seconds() * 1000000)
        other_fields_same = all(dto[key] == str(getattr(record, key)) for key in ("attempt_id", "run_id", "packet_id", "request_id")) and dto["payment_ids"] == record.payment_ids
        nonterminal = await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).limit(7).values("run_id", "owner_id", "state")
        assert all(str(row["run_id"]) in marker["run_ids"] and row["owner_id"] == str(actor["user_id"]) for row in nonterminal)
        lease_path = files.RUNS / "active-worker.json"
        lease = fixtures._strict_json(files.read(lease_path, 65536)) if lease_path.exists() else None
        if lease is not None:
            assert lease["run_id"] in marker["run_ids"]
            assert identity(lease["worker"]["pid"]) is None
        return {
            "raw": REPORT.relative_to(ROOT).as_posix(), "diagnostic_only": True, "metadata_only": True,
            "no_mutation": True, "no_resend": True, "actor_id": actor["user_id"],
            "marker_sha256": hashlib.sha256(marker_bytes).hexdigest(), "marker": marker,
            "run_id": str(run["run_id"]), "state": run["state"], "attempt_id": str(record.attempt_id),
            "attempt_state": record.state, "stored_timestamp_has_microseconds": database_time.microsecond != 0,
            "projected_started_at": dto["started_at"], "stored_started_at": database_time.isoformat(),
            "timestamp_delta_microseconds": delta_us, "timestamp_equal": database_time == projected_time,
            "other_immutable_fields_equal": other_fields_same,
            "nonterminal_runs": [{key: str(value) for key, value in row.items()} for row in nonterminal],
            "active_lease": lease, "unregistered_workers": marker.get("unregistered_workers", []),
        }
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(inspect())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {"diagnostic_only": True, "error": _safe_failure(error)}
(ROOT / ".plan/reviews/P07-G05-fourth-recovery-actual-diagnostic.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, separators=(",", ":")))
if "error" in result:
    raise SystemExit(1)
