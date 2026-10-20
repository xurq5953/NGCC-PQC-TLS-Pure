"""Owned subprocess crash points, confined to a new isolated test database."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import threading
from pathlib import Path
from unittest.mock import patch
from uuid import UUID


async def main() -> None:
    request_path = Path(sys.argv[1])
    request = json.loads(request_path.read_text())
    root = request_path.parent
    if request_path.is_symlink() or root.resolve() != root or "/p06-test-runs/" not in str(root):
        raise RuntimeError("Crash test must use its owned isolated fixture directory")
    sys.path.insert(0, str(root))
    from tortoise import Tortoise

    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.domain.models import Acceptance, ExperimentCase
    from app.business.pqc.experiments import scheduler, service
    from app.business.pqc.experiments.inputs import ensure_case_inputs, ensure_json
    from app.business.pqc.orchestration import repository, runtime_files
    from app.utils import APP_SETTINGS
    from worker.pqc import engine
    from worker.pqc.lease import SingleWorkerLease

    os.environ["DEMO_MODE"] = request.get("demo_mode", "false")
    config = request["orm"]
    if any(str(root) not in value for value in config["connections"].values()):
        raise RuntimeError("Crash test connection escaped its fixture")
    APP_SETTINGS.TORTOISE_ORM = config
    runtime_files.RUNTIME = root / "runtime"
    runtime_files.RUNS = runtime_files.RUNTIME / "runs"
    await Tortoise.init(config=config)
    actor = ControlActor("experiment-process-owner", True)
    action = request["action"]
    try:
        if action == "group-before":
            original = ExperimentCase.create

            async def crash_case(**kwargs):
                if kwargs["ordinal"] == 2:
                    os._exit(77)
                return await original(**kwargs)

            with patch.object(ExperimentCase, "create", side_effect=crash_case):
                await service.create(actor, request["body"])
            raise AssertionError("Group crash point was not reached")
        if action == "group-after":
            await service.create(actor, request["body"])
            os._exit(77)
        if action in {"once", "stop-planned"}:
            await Tortoise.close_connections()
            stop = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())

            async def fail_before_native(lease, run_id, stopping):
                lease.begin(run_id)
                await engine.close_pending(run_id, "INTERNAL_ERROR")
                result = await engine.finish(
                    lease, run_id, "FAILED", engine.missing_timings(), [], [], {"error_code": "INTERNAL_ERROR", "message": "Isolated test failure before native execution", "field": None}
                )
                lease.clear()
                return result

            async def pause_before_materializing(lease):
                (root / "stop-ready").write_text("owned")
                while not stop.is_set():
                    await asyncio.sleep(0.02)
                return False

            with patch.object(engine, "execute", side_effect=fail_before_native):
                if action == "stop-planned":
                    with patch.object(scheduler, "materialize_next", side_effect=pause_before_materializing):
                        processed = await engine.run(stop=stop)
                else:
                    processed = await engine.run(once=True)
            print(json.dumps(dict(processed=processed)))
            return
        with SingleWorkerLease() as lease:
            if action == "hold":
                (root / "lease-held").write_text("owned")
                await asyncio.sleep(30)
                return
            if action == "probe":
                return
            case = await ExperimentCase.get(case_id=UUID(request["case_id"]))
            if action == "materialize-before":

                async def crash_acceptances(*args, **kwargs):
                    os._exit(77)

                with patch.object(Acceptance, "bulk_create", side_effect=crash_acceptances):
                    await scheduler.materialize(lease, case.case_id)
                raise AssertionError("Materialization crash point was not reached")
            if action in {"materialize-after", "one-file", "both-files"}:
                await scheduler.materialize(lease, case.case_id)
                case = await ExperimentCase.get(case_id=case.case_id)
                if action == "one-file":
                    directory = runtime_files.run_directory(str(case.planned_run_id), create=True)
                    ensure_json(directory / "config.json", case.run_config_snapshot)
                if action == "both-files":
                    ensure_case_inputs(case)
                os._exit(77)
            if action == "repair":
                with patch.object(engine.service, "runner", side_effect=AssertionError("Input repair called native execution")):
                    await scheduler.repair_inputs(case)
            elif action == "claimed":
                await scheduler.materialize(lease, case.case_id)
                case = await ExperimentCase.get(case_id=case.case_id)
                await scheduler.repair_inputs(case)
                run_id = await repository.claim_next(lease)
                if run_id != str(case.planned_run_id):
                    raise AssertionError("Unexpected Run claimed")
                lease.begin(run_id)
                os._exit(77)
            elif action == "terminal":
                await scheduler.materialize(lease, case.case_id)
                case = await ExperimentCase.get(case_id=case.case_id)
                await service.cancel(actor, str(case.group_id))
                lease.begin(str(case.planned_run_id))
                if not await scheduler.close_unstarted(lease, case):
                    raise AssertionError("Terminal closure failed")
                os._exit(77)
            elif action == "recover":
                with patch.object(engine, "execute", side_effect=AssertionError("Recovery resubmitted a Run")):
                    await engine.recover(lease)
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(main())
