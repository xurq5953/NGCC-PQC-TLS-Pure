"""Inspect or retire only the empty P08-G02 cleanup-refusal marker."""
from pathlib import Path
import asyncio
import json
import sys
import fcntl
import os
import socket

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures
from tests.ui.pqc import runtime


async def main(clear: bool) -> None:
    settings, bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    from app.business.pqc.orchestration import runtime_files
    from app.business.pqc.domain.models import RunMetadata
    target = runtime_files.RUNS / "p07-cleanup-blocked.json"
    report = {"status": "INSPECTED", "project_only": True, "business_rows_modified": False}
    try:
        raw = runtime_files.read(target, 65536)
        marker = json.loads(raw)
        actor = json.loads((runtime.STAGE / "actor.json").read_text())
        report.update(gate_id=marker.get("gate_id"), run_ids=marker.get("run_ids"), reasons=marker.get("blocked_reasons"), unregistered_workers=marker.get("unregistered_workers"))
        recovery_run = "813bc06c-be53-4d3c-a77d-4d4c23bcf0fd"
        if marker.get("gate_id") != "P08-G02" or marker.get("run_ids") not in ([], [recovery_run]) or marker.get("unregistered_workers") != []:
            raise RuntimeError("P08 recovery is limited to the exact reviewed failed gate marker")
        if marker.get("actor") != {"user_id": actor["user_id"], "user_name": actor["user_name"], "token_file": "actor.json"}:
            raise RuntimeError("P08 cleanup marker does not identify the exact private UI actor")
        if marker["run_ids"]:
            expected_reason = "P07-CLEANUP-BLOCKED cancel-api-GateSetupError run_id=" + recovery_run
            if marker["blocked_reasons"] != [expected_reason]:
                raise RuntimeError("P08 cleanup refusal is outside the exact observed API rate-limit failure")
            rows = await RunMetadata.filter(run_id=recovery_run, owner_id=str(actor["user_id"])).limit(1).values("run_id", "state", "result_snapshot")
            if len(rows) != 1:
                raise RuntimeError("The exact failed gate Run does not belong to the UI actor")
            result = rows[0]["result_snapshot"]
            report["run_state"] = rows[0]["state"]
            report["result_committed"] = isinstance(result, dict) and result.get("run_id") == recovery_run
            if isinstance(result, dict):
                report["counts"] = result.get("counts")
            if rows[0]["state"] not in ("COMPLETED", "COMPLETED_WITH_REJECTIONS", "CANCELLED", "FAILED", "RECOVERY_REQUIRED") or not report["result_committed"]:
                print(json.dumps(report))
                raise RuntimeError("The exact failed gate Run requires real recovery before marker retirement")
        elif not marker["blocked_reasons"] or any(not reason.startswith("P07-CLEANUP-BLOCKED P08-owned-cleanup-GateStop") for reason in marker["blocked_reasons"]):
            raise RuntimeError("P08 cleanup refusal is outside the verified worker-exit expectation")
        if await RunMetadata.filter(state__in=("QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING")).count():
            raise RuntimeError("A nonterminal Run still requires real recovery")
        if (runtime_files.RUNS / "active-worker.json").exists():
            raise RuntimeError("A worker lease still requires real recovery")
        slot = runtime_files.RUNS / "worker.lock"
        fd = os.open(slot, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", 20527))
            report.update(active_runs=0, active_worker=False, execution_lock_free=True, browser_port_listening=False)
            if clear:
                if runtime_files.read(target, 65536) != raw:
                    raise RuntimeError("P08 cleanup marker changed during verification")
                target.unlink()
                report["status"] = "EXACT_TERMINAL_GATE_MARKER_RETIRED" if marker["run_ids"] else "EXACT_EMPTY_SETUP_MARKER_RETIRED"
        finally:
            os.close(fd)
    finally:
        await fixtures.close_live_runtime(tortoise)
    name = "P08-current-G02-exact-recovery.json" if marker["run_ids"] else "P08-first-formal-exact-recovery.json"
    (ROOT / ".plan/reviews" / name).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    assert sys.argv[1:] in (["inspect"], ["clear"])
    asyncio.run(main(sys.argv[1] == "clear"))
