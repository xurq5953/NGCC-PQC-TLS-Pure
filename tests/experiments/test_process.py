"""Real subprocess exits at eight persistence windows, using a new SQLite DB."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from uuid import uuid4

from tests.business.pqc import fixtures
from tests.experiments.checks import Checks


async def main() -> None:
    await fixtures.open_test_database("experiment_process_crashes")
    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.domain import management
    from app.business.pqc.domain.models import Acceptance, AttemptRecord, Dataset, ExperimentCase, ExperimentGroup, RunMetadata
    from app.business.pqc.experiments import catalog, service
    from app.business.pqc.orchestration import runtime_files

    checks = Checks()
    root = fixtures.TEST_ROOT
    runtime_files.RUNTIME, runtime_files.RUNS = root / "runtime", root / "runtime/runs"
    runtime_files.RUNTIME.mkdir(mode=0o700)
    actor = ControlActor("experiment-process-owner", True)
    created = await management.create_managed_datasets(actor, dict(control_contract_version="1.1.0", client_request_id=str(uuid4()), counts=[1, 100]))
    options = catalog.options()
    signature = next(row["selection"] for row in options["signatures"] if row["capability"]["available"])
    selection = dict(
        control_contract_version="1.1.0",
        dataset_ids=[row["dataset_id"] for row in created["datasets"]],
        signatures=[signature],
        key_establishment_ids=[next(row["key_establishment_id"] for row in options["key_establishments"] if row["available"])],
        scenarios=["normal"],
    )

    async def child(action: str, *, expected: int = 77, **fields) -> bytes:
        path = root / ("process-" + uuid4().hex + ".json")
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as output:
            json.dump(dict(action=action, orm=fixtures._LAST_ORM_CONFIG, demo_mode=os.environ.get("DEMO_MODE", "false"), **fields), output)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "tests.experiments.crash_child", str(path), cwd=fixtures.ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        if process.returncode != expected:
            (root / "last-child-error.txt").write_bytes(stderr)
        checks.equal(process.returncode, expected, f"{action} exits at the intended process window; private diagnostic retained on error")
        return stdout

    async def body_for(selected: dict) -> dict:
        preview = await service.preview(actor, selected)
        checks.check(preview["can_execute"])
        return dict(selected, client_request_id=str(uuid4()), preview_hash=preview["preview_hash"])

    async def new_case() -> ExperimentCase:
        body = await body_for(dict(selection, dataset_ids=[created["datasets"][0]["dataset_id"]]))
        group = await service.create(actor, body)
        return await ExperimentCase.get(group_id=group["experiment_id"])

    try:
        # Windows 1 and 2: killed within transaction, then killed after commit.
        body = await body_for(selection)
        await child("group-before", body=body)
        checks.equal(await ExperimentGroup.all().count(), 0)
        checks.equal(await ExperimentCase.all().count(), 0)
        await child("group-after", body=body)
        persisted = await ExperimentGroup.get(client_request_id=body["client_request_id"])
        identities = await ExperimentCase.filter(group_id=persisted.experiment_id).order_by("ordinal").values_list("case_id", "planned_run_id")
        retried = await service.create(actor, body)
        checks.equal(retried["experiment_id"], str(persisted.experiment_id))
        checks.equal(await ExperimentCase.filter(group_id=persisted.experiment_id).order_by("ordinal").values_list("case_id", "planned_run_id"), identities)
        await service.cancel(actor, str(persisted.experiment_id))
        # Window 3: Run insert and Acceptance allocation roll back together.
        case = await new_case()
        await child("materialize-before", case_id=str(case.case_id))
        checks.equal((await ExperimentCase.get(case_id=case.case_id)).phase, "PLANNED")
        checks.check(not await RunMetadata.filter(run_id=case.planned_run_id).exists())
        checks.equal(await Acceptance.filter(run_id=case.planned_run_id).count(), 0)
        await service.cancel(actor, str(case.group_id))
        # Windows 4, 5, 6: none, one or both public inputs exist before READY.
        for window in ("materialize-after", "one-file", "both-files"):
            case = await new_case()
            await child(window, case_id=str(case.case_id))
            saved = await ExperimentCase.get(case_id=case.case_id)
            checks.equal(saved.phase, "MATERIALIZED")
            checks.equal(saved.run_id, case.planned_run_id)
            checks.equal(await Acceptance.filter(run_id=saved.run_id).count(), 1)
            checks.equal(await AttemptRecord.filter(run_id=saved.run_id).count(), 0)
            directory = runtime_files.RUNS / str(case.planned_run_id)
            old = {path.name: path.read_bytes() for path in directory.glob("*.json")} if directory.exists() else {}
            await child("repair", expected=0, case_id=str(case.case_id))
            saved = await ExperimentCase.get(case_id=case.case_id)
            checks.equal(saved.phase, "READY")
            checks.equal(saved.planned_run_id, case.planned_run_id)
            for name, raw in old.items():
                checks.equal((directory / name).read_bytes(), raw)
            checks.equal(json.loads((directory / "config.json").read_text()), saved.run_config_snapshot)
            checks.equal(json.loads((directory / "experiment.json").read_text()), saved.execution_metadata_snapshot)
            checks.equal(await AttemptRecord.filter(run_id=saved.run_id).count(), 0)
            await service.cancel(actor, str(case.group_id))
            # Close these synthetic unstarted cases without executing them.
            from app.business.pqc.experiments.scheduler import close_unstarted
            from worker.pqc.lease import SingleWorkerLease

            with SingleWorkerLease() as lease:
                await close_unstarted(lease, saved)
        # Window 7: a real PREFLIGHT claim + lease survives worker death.
        case = await new_case()
        await child("claimed", case_id=str(case.case_id))
        checks.equal((await RunMetadata.get(run_id=case.planned_run_id)).state, "PREFLIGHT")
        await child("recover", expected=0, case_id=str(case.case_id))
        checks.equal((await RunMetadata.get(run_id=case.planned_run_id)).state, "RECOVERY_REQUIRED")
        checks.equal(await AttemptRecord.filter(run_id=case.planned_run_id).count(), 0)
        checks.equal((await service.summary(actor, str(case.group_id)))["status"], "RECOVERY_REQUIRED")
        await service.cancel(actor, str(case.group_id))
        # Window 8: terminal commit precedes lease cleanup; deleted Dataset still
        # supports recovery and immutable result reads, without a second Run.
        case = await new_case()
        await child("terminal", case_id=str(case.case_id))
        before = (await RunMetadata.get(run_id=case.planned_run_id)).result_snapshot
        await management.delete_dataset(actor, str(case.dataset_id))
        checks.check((await Dataset.get(dataset_id=case.dataset_id)).deleted_at is not None)
        await child("recover", expected=0, case_id=str(case.case_id))
        checks.equal((await RunMetadata.get(run_id=case.planned_run_id)).result_snapshot, before)
        checks.equal(await RunMetadata.filter(run_id=case.planned_run_id).count(), 1)
        checks.equal(await AttemptRecord.filter(run_id=case.planned_run_id).count(), 0)
        # Cross-process flock contention, not merely two objects in one process.
        path = root / "hold.json"
        path.write_text(json.dumps(dict(action="hold", orm=fixtures._LAST_ORM_CONFIG)))
        path.chmod(0o600)
        holder = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "tests.experiments.crash_child", str(path), cwd=fixtures.ROOT, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True
        )
        try:
            for _ in range(300):
                if (root / "lease-held").exists():
                    break
                if holder.returncode is not None:
                    raise AssertionError("Lease holder exited early")
                await asyncio.sleep(0.05)
            checks.check((root / "lease-held").exists())
            await child("probe", expected=1)
        finally:
            if holder.returncode is None:
                holder.send_signal(signal.SIGTERM)
            await holder.wait()
        await child("probe", expected=0)
        # --once starts with PLANNED Cases, executes one injected failure and
        # exits. A second invocation continues the next Case rather than
        # retrying the failed Run. These stimuli never perform native/TLS IO.
        created = await management.create_managed_datasets(actor, dict(control_contract_version="1.1.0", client_request_id=str(uuid4()), counts=[1, 100]))
        loop_body = await body_for(dict(selection, dataset_ids=[row["dataset_id"] for row in created["datasets"]]))
        group = await service.create(actor, loop_body)
        cases = await ExperimentCase.filter(group_id=group["experiment_id"]).order_by("ordinal")
        checks.equal(len(cases), 2)
        processed = json.loads(await child("once", expected=0))["processed"]
        checks.equal(processed, [str(cases[0].planned_run_id)])
        checks.equal((await ExperimentCase.get(case_id=cases[1].case_id)).phase, "PLANNED")
        checks.equal((await service.summary(actor, group["experiment_id"]))["status"], "RUNNING")
        processed = json.loads(await child("once", expected=0))["processed"]
        checks.equal(processed, [str(cases[1].planned_run_id)])
        checks.equal((await service.summary(actor, group["experiment_id"]))["status"], "FAILED")
        checks.equal(await AttemptRecord.filter(run_id__in=[case.planned_run_id for case in cases]).count(), 0)
        # Real SIGTERM while the scheduling loop is paused just before its
        # first materialization closes all PLANNED Cases and admission.
        stopping = await service.create(actor, dict(loop_body, client_request_id=str(uuid4())))
        path = root / "stop.json"
        path.write_text(json.dumps(dict(action="stop-planned", orm=fixtures._LAST_ORM_CONFIG)))
        path.chmod(0o600)
        stopper = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "tests.experiments.crash_child", str(path), cwd=fixtures.ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True
        )
        try:
            for _ in range(300):
                if (root / "stop-ready").exists():
                    break
                if stopper.returncode is not None:
                    raise AssertionError("Stop worker exited early")
                await asyncio.sleep(0.05)
            checks.check((root / "stop-ready").exists())
            stopper.send_signal(signal.SIGTERM)
            await asyncio.wait_for(stopper.communicate(), 20)
            checks.equal(stopper.returncode, 0)
        finally:
            if stopper.returncode is None:
                stopper.kill()
                await stopper.wait()
        checks.equal((await service.summary(actor, stopping["experiment_id"]))["status"], "CANCELLED")
        stopped_cases = await ExperimentCase.filter(group_id=stopping["experiment_id"])
        checks.check(all(case.run_id is None and case.phase == "CANCELLED" for case in stopped_cases))
        await checks.rejects_async(lambda: service.create(actor, dict(loop_body, client_request_id=str(uuid4()))), "INVALID_STATE_TRANSITION")
        from app.business.pqc.experiments.admission import set_accepting

        await set_accepting(True)
        checks.equal(json.loads(await child("once", expected=0))["processed"], [])
        checks.equal((await service.summary(actor, stopping["experiment_id"]))["status"], "CANCELLED")
        # Cancellation and materialization compete for the same Group lock.
        # Both invocation orders must leave no executable Case after cancel.
        from app.business.pqc.experiments import scheduler

        for cancel_first in (False, True):
            raced = await service.create(actor, dict(loop_body, client_request_id=str(uuid4())))
            first = await ExperimentCase.filter(group_id=raced["experiment_id"]).order_by("ordinal").first()
            with SingleWorkerLease() as lease:
                operations = [scheduler.materialize(lease, first.case_id), service.cancel(actor, raced["experiment_id"])]
                if cancel_first:
                    operations.reverse()
                await asyncio.gather(*operations)
                await scheduler.tick(lease)
                before_count = await RunMetadata.filter(run_id=first.planned_run_id).count()
                await scheduler.materialize(lease, first.case_id)
                checks.equal(await RunMetadata.filter(run_id=first.planned_run_id).count(), before_count)
            checks.equal((await service.summary(actor, raced["experiment_id"]))["status"], "CANCELLED")
            checks.equal(await AttemptRecord.filter(run_id=first.planned_run_id).count(), 0)
            checks.check(before_count <= 1)
        checks.report("G06 eight subprocess persistence windows and two-worker lease exclusion")
    finally:
        await fixtures.close_test_database()


if __name__ == "__main__":
    asyncio.run(main())
