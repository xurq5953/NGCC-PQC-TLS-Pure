"""Read only finite synthetic P09 metadata and whitelisted fixture markers."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import os
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures


async def main() -> None:
    settings, _, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    from app.business.pqc.domain.models import Dataset, RunMetadata
    from app.business.pqc.orchestration import runtime_files
    from profiles.tls import gateway
    report = {"kind": "P09_current_failed_gate_metadata_diagnostic", "formal_result": "NOT_CHANGED", "runs": [], "gateway_error_correlations": []}
    try:
        datasets = await Dataset.filter(seed__in=[0x5090102, 0x5090301, 0x5090302]).order_by("-created_at").limit(6).values("dataset_id", "seed", "owner_id")
        for dataset in datasets:
            rows = await RunMetadata.filter(dataset_id=dataset["dataset_id"], owner_id=dataset["owner_id"]).limit(4).values("run_id", "state")
            for row in rows:
                entry = {"run_id": str(row["run_id"]), "state": row["state"], "synthetic_seed": dataset["seed"], "markers": {}}
                directory = runtime_files.run_directory(str(row["run_id"]))
                for name in ("gate-p09-concurrent-complete.json", "gate-p09-concurrent-overflow.json", "gate-p09-concurrent.json", "gate-p09-drop-complete.json", "gate-p09-drop-response.json"):
                    path = directory / name
                    if path.exists():
                        marker = json.loads(runtime_files.read(path, 16384))
                        allowed = {"run_id", "packet_id", "request_id", "policy", "request_count", "attempts_seen", "body_sha256"}
                        entry["markers"][name] = {key: value for key, value in marker.items() if key in allowed}
                if dataset["seed"] == 0x5090302:
                    from app.business.pqc.domain.models import RunEventRecord
                    events = await RunEventRecord.filter(run_id=row["run_id"]).order_by("seq").limit(16).values("seq", "event_snapshot")
                    entry["events"] = [{"seq": event["seq"], "event_type": event["event_snapshot"].get("event_type"), "occurred_at": event["event_snapshot"].get("occurred_at")} for event in events]
                    from tests.runs import gates as runs
                    entry["transport"] = [{key: (item.get("transport") or {}).get(key) for key in ("outcome", "curl_exit_code", "http_status")} for item in runs._run_observations(str(row["run_id"]))[:2]]
                report["runs"].append(entry)
        path = gateway.RUNTIME / "access.jsonl"
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise RuntimeError("P09 diagnostic log is not owned private data")
            source.seek(max(0, info.st_size - 128 * 1024))
            lines = source.read(128 * 1024).splitlines()[-128:]
        for raw in lines:
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if event.get("status") in {"409", "502"}:
                allowed = ("nginx_request_id", "profile_id", "status", "upstream_status", "run_id", "packet_id", "client_request_id")
                report["gateway_error_correlations"].append({key: event.get(key) for key in allowed})
    finally:
        await fixtures.close_live_runtime(tortoise)
    target = ROOT / ".plan/reviews/P09-current-failure-metadata-diagnostic.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    asyncio.run(main())
