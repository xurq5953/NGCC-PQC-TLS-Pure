"""Exact metadata-only audit of this failed native G05 registration."""
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import time
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

RUN_ID = "973113f6-d21f-4101-86a8-94920c0ea675"
REPORT = ROOT / ".plan/evidence/raw/P07/20261003T063636-7cee830661d3/P07-G05.json"


async def inspect():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    assert report["gate_id"] == "P07-G05" and report["status"] == "FAIL"
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.domain.models import RunMetadata
        from app.business.pqc.orchestration import runtime_files as files
        from app.system.models import User
        from tests.runs.gates import _group_members
        from worker.pqc.lease import identity
        marker_path = files.RUNS / "p07-cleanup-blocked.json"
        lease_path = files.RUNS / "active-worker.json"
        existence = {"cleanup_marker_exists": marker_path.exists(), "active_lease_exists": lease_path.exists()}
        marker = fixtures._strict_json(files.read(marker_path, 8192)) if marker_path.exists() else None
        lease = fixtures._strict_json(files.read(lease_path, 65536)) if lease_path.exists() else None
        if marker is None or lease is None:
            rows = await RunMetadata.filter(run_id=UUID(RUN_ID)).limit(1).values("run_id", "owner_id", "state", "created_at")
            active = await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).limit(2).values("run_id", "owner_id", "state")
            return {"diagnostic_only": True, "metadata_only": True, "no_mutation": True, **existence,
                "run": [{k: str(v) for k, v in row.items()} for row in rows],
                "nonterminal_runs": [{k: str(v) for k, v in row.items()} for row in active], "marker": marker,
                "lease": lease}
        assert marker["gate_id"] == "P07-G05" and RUN_ID in marker["run_ids"]
        assert lease["run_id"] == RUN_ID
        actor = marker["actor"]
        users = await User.filter(id=actor["user_id"], user_name=actor["user_name"]).limit(1).values("id")
        assert len(users) == 1
        rows = await RunMetadata.filter(run_id=UUID(RUN_ID), owner_id=str(actor["user_id"])).limit(1).values("run_id", "owner_id", "state", "created_at")
        assert len(rows) == 1
        worker = lease["worker"]
        current = identity(worker["pid"])
        expected_argv = [sys.executable, "-B", "-m", "tests.runs.sign_crash_worker"]
        expected_sha = hashlib.sha256(b"\0".join(os.fsencode(a) for a in expected_argv) + b"\0").hexdigest()
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(worker["start_time"]) / os.sysconf("SC_CLK_TCK")
        created = datetime.fromtimestamp(time.time() - age, timezone.utc)
        start, end = [datetime.fromisoformat(report[k]) for k in ("started_at", "finished_at")]
        children = []
        for child in lease["children"]:
            value = child["identity"]
            children.append({"identity": value, "live_identity_matches": identity(value["pid"]) == value,
                "kind": child["workspace"]["kind"], "group_members": _group_members(value["pgid"])})
        active = await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).limit(2).values("run_id", "owner_id", "state")
        value = {"diagnostic_only": True, "metadata_only": True, "no_mutation": True,
            "raw": REPORT.relative_to(ROOT).as_posix(), "run_id": RUN_ID,
            "actor_id": actor["user_id"], "state": rows[0]["state"],
            "worker_identity": worker, "current_worker_identity": current,
            "worker_identity_matches": current == worker,
            "worker_expected_command_sha256": expected_sha,
            "worker_command_is_exact_fixed_test_entrypoint": worker["command_sha256"] == expected_sha,
            "worker_executable_matches": (Path("/proc", str(worker["pid"]), "exe").resolve() == Path(sys.executable).resolve()),
            "worker_started_within_gate": start <= created <= end,
            "worker_group_members": _group_members(worker["pgid"]), "children": children,
            "nonterminal_runs": [{k: str(v) for k, v in row.items()} for row in active],
            "marker": marker}
        assert identity(worker["pid"]) == current
        return value
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(inspect())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {"diagnostic_only": True, "error": _safe_failure(error)}
(ROOT / ".plan/reviews/P07-native-worker-identity-actual.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, separators=(",", ":")))
if "error" in result:
    raise SystemExit(1)
