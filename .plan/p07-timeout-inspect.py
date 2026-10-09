"""Inspect only the exact owned timeout stimulus from the fixed failed G05."""
import asyncio
import contextlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures
REPORT = ROOT / ".plan/evidence/raw/P07/20261003T071232-a1e89dfbc20b/P07-G05.json"


async def inspect():
    report = json.loads(REPORT.read_text())
    assert report["gate_id"] == "P07-G05" and report["status"] == "FAIL"
    start, end = [datetime.fromisoformat(report[k]) for k in ("started_at", "finished_at")]
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    from app.business.pqc.domain.models import Dataset, RunMetadata
    from app.business.pqc.orchestration import runtime_files as files
    try:
        candidates = await Dataset.filter(seed=0x5070503).order_by("-created_at").limit(17).values("dataset_id", "owner_id", "created_at")
        matches = [row for row in candidates if start <= row["created_at"].astimezone(timezone.utc) <= end]
        assert len(matches) == 1
        dataset = matches[0]
        rows = await RunMetadata.filter(dataset_id=dataset["dataset_id"], owner_id=dataset["owner_id"]).limit(2).values("run_id", "state", "result_snapshot")
        assert len(rows) == 1
        run = rows[0]
        run_id = str(run["run_id"])
        result = run["result_snapshot"] or {}
        observations = fixtures._strict_json(files.read(files.run_directory(run_id) / "observations.json"))
        assert isinstance(observations, list) and len(observations) == 1
        obs = observations[0]
        transport = obs.get("transport") or {}
        return {"diagnostic_only": True, "no_mutation": True, "no_resend": True,
            "gate_report": REPORT.relative_to(ROOT).as_posix(), "run_id": run_id,
            "dataset_id": str(dataset["dataset_id"]), "state": run["state"],
            "counts": result.get("counts"), "timings": result.get("timings"),
            "error_code": (result.get("error") or {}).get("error_code"),
            "attempts": [{key: a.get(key) for key in ("attempt_id", "packet_id", "request_id", "state", "http_status", "reason_code", "duplicate")} for a in result.get("attempts", [])],
            "observation": {key: obs.get(key) for key in ("run_id", "packet_id", "request_id", "outcome", "http_status", "reason_codes")},
            "transport": {key: transport.get(key) for key in ("outcome", "curl_exit_code", "http_status", "curl_write_out", "reason_codes")},
            "transport_error_code": (transport.get("error") or {}).get("error_code"),
            "evidence_refs": obs.get("evidence_refs")}
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    value = asyncio.run(inspect())
(ROOT / ".plan/reviews/P07-G05-third-full-timeout-actual-diagnostic.json").write_text(json.dumps(value, indent=2) + "\n")
print(json.dumps(value, separators=(",", ":")))
