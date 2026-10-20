"""Experiment scheduling is owned by the existing SingleWorkerLease."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from uuid import UUID

from tortoise.transactions import in_transaction

from app.business.pqc.business import repository as business
from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain.models import Acceptance, AttemptRecord, ExperimentCase, ExperimentGroup, RunContextRecord, RunMetadata
from app.business.pqc.orchestration import repository as runs
from app.business.pqc.orchestration import runtime_files as files
from app.business.pqc.orchestration.artifacts import assemble_result, publish_result
from app.utils import get_db_conn
from tools.contracts.errors import ContractError
from worker.pqc.lease import SingleWorkerLease

from . import catalog, projection, service
from .inputs import ensure_case_inputs
from .transactions import retry


async def allowed(transaction, run_id: UUID) -> bool:
    case = await ExperimentCase.filter(run_id=run_id).using_db(transaction).first()
    if case is None:
        return True
    group = await service.owned_group(ControlActor((await case.group).owner_id, True), case.group_id, transaction=transaction, lock=True)
    if group.cancel_requested_at or case.phase != "READY":
        return False
    return projection.group_projection(group, await service.cases_for(group, transaction=transaction))["status"] != "RECOVERY_REQUIRED"


async def materialize(lease: SingleWorkerLease, case_id: UUID) -> None:
    lease.require_owned()

    async def operation():
        async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
            initial = await ExperimentCase.filter(case_id=case_id).using_db(transaction).get()
            group = await ExperimentGroup.filter(experiment_id=initial.group_id).using_db(transaction).select_for_update().first()
            if group is None:
                raise ContractError("EXPERIMENT_NOT_FOUND", "Case group no longer exists")
            actor = ControlActor(group.owner_id, True)
            group = await service.owned_group(actor, group.experiment_id, transaction=transaction, lock=True)
            case = await ExperimentCase.filter(case_id=case_id).using_db(transaction).select_for_update().first()
            if case is None:
                raise ContractError("EXPERIMENT_NOT_FOUND", "Case no longer exists")
            if case.phase != "PLANNED" or group.cancel_requested_at:
                return
            if projection.group_projection(group, await service.cases_for(group, transaction=transaction))["status"] == "RECOVERY_REQUIRED":
                return
            if await RunMetadata.filter(run_id=case.planned_run_id).using_db(transaction).exists():
                raise ContractError("CONTENT_CONFLICT", "Reserved Run already exists without its Case association")
            run = await business.create_run_in_transaction(actor, case.run_config_snapshot, transaction)
            case.run, case.phase = run, "MATERIALIZED"
            await case.save(using_db=transaction, update_fields=["run_id", "phase"])

    await retry(operation)


async def block(case: ExperimentCase, error: ContractError) -> None:
    async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
        await ExperimentGroup.filter(experiment_id=case.group_id).using_db(transaction).select_for_update().first()
        current = await ExperimentCase.filter(case_id=case.case_id).using_db(transaction).select_for_update().first()
        if current is None:
            raise ContractError("EXPERIMENT_NOT_FOUND", "Case no longer exists")
        current.materialization_error = error.as_dict()
        if current.phase != "CANCELLED":
            current.phase = "BLOCKED"
        await current.save(using_db=transaction, update_fields=["phase", "materialization_error"])


async def repair_inputs(case: ExperimentCase) -> None:
    try:
        await asyncio.to_thread(ensure_case_inputs, case)
        async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
            group = await ExperimentGroup.filter(experiment_id=case.group_id).using_db(transaction).select_for_update().first()
            if group is None:
                raise ContractError("EXPERIMENT_NOT_FOUND", "Case group no longer exists")
            if group.cancel_requested_at:
                return
            await ExperimentCase.filter(case_id=case.case_id, phase="MATERIALIZED").using_db(transaction).update(phase="READY")
    except (ContractError, OSError, ValueError) as error:
        await block(case, error if isinstance(error, ContractError) else ContractError("CONTENT_CONFLICT", "Public inputs could not be restored safely"))


async def verify_execution(run_id: str, manifest: dict, capability: dict, profile: dict) -> None:
    case = await ExperimentCase.filter(run_id=UUID(run_id)).first()
    if case is None:
        return
    if case.phase != "READY":
        raise ContractError("CONTENT_CONFLICT", "Case public inputs have not reached READY")
    expected = case.execution_metadata_snapshot

    def stable(cap: dict) -> dict:
        return {key: cap.get(key) for key in catalog.STABLE_CAPABILITY_FIELDS}

    if manifest != expected["manifest"] or stable(capability) != stable(expected["capability"]) or profile != case.run_config_snapshot["tls_profile"]:
        error = ContractError("CONTENT_CONFLICT", "Signature build or complete TLS binding changed after experiment submission")
        await block(case, error)
        raise error
    await asyncio.to_thread(ensure_case_inputs, case)


async def close_unstarted(lease: SingleWorkerLease, case: ExperimentCase, *, reason: str = "CANCELLED", state: str = "CANCELLED") -> bool:
    """Database-only closure, including BLOCKED inputs; never call prepare/execute."""
    lease.require_owned()

    async def operation():
        async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
            group = await ExperimentGroup.filter(experiment_id=case.group_id).using_db(transaction).select_for_update().first()
            if group is None:
                raise ContractError("EXPERIMENT_NOT_FOUND", "Case group no longer exists")
            row = await RunMetadata.filter(run_id=case.run_id, state="QUEUED").using_db(transaction).select_for_update().first()
            if row is None:
                return False
            if state == "CANCELLED" and not (group.cancel_requested_at or await runs.cancellation_requested(str(row.run_id))):
                return False
            if await RunContextRecord.filter(run_id=row.run_id).using_db(transaction).exists() or await AttemptRecord.filter(run_id=row.run_id).using_db(transaction).exists():
                raise ContractError("RECOVERY_REQUIRED", "Unstarted closure found execution evidence")
            if await Acceptance.filter(run_id=row.run_id).exclude(state="PENDING").using_db(transaction).exists():
                raise ContractError("RECOVERY_REQUIRED", "Unstarted closure found non-pending outcomes")
            await Acceptance.filter(run_id=row.run_id, state="PENDING").using_db(transaction).update(state="NOT_SENT", reason_code=reason)
            items = [business._item_result(item) for item in await Acceptance.filter(run_id=row.run_id).using_db(transaction).order_by("payment_id")]
            names = ("sign_compute_ns", "verify_compute_ns", "native_wall_ms", "batch_elapsed_ms", "tls_phase_observed_ms")
            timings = {**dict.fromkeys(names), "reason_codes": dict.fromkeys(names, "NOT_MEASURED")}
            result = assemble_result(
                dict(config=row.config_snapshot, items=items, attempts=[]),
                state,
                timings=timings,
                curve=[],
                environment_digest=hashlib.sha256((Path(__file__).resolve().parents[4] / ".plan/environment.lock.json").read_bytes()).hexdigest(),
                build_ids=[],
                error=ContractError(reason, "Run closed before execution; input files were not confirmed or used").as_dict(),
            )
            row.state, row.result_snapshot = state, result
            await row.save(using_db=transaction, update_fields=["state", "result_snapshot", "updated_at"])
            await business._append_event(transaction, row, runs.event("FINAL_RESULT", state=state))
            if state == "CANCELLED":
                diagnostic = case.materialization_error or ContractError("CANCELLED", "Closed before execution; public inputs were not used").as_dict()
                await ExperimentCase.filter(case_id=case.case_id).using_db(transaction).update(phase="CANCELLED", materialization_error=diagnostic)
            return result

    result = await retry(operation)
    if result:
        files.run_directory(str(case.planned_run_id), create=True)
        publish_result(str(case.planned_run_id), result)
    return bool(result)


async def tick(lease: SingleWorkerLease) -> None:
    lease.require_owned()
    groups = await ExperimentGroup.all().order_by("created_at", "experiment_id")
    for group in groups:
        cases = await service.cases_for(group)
        state = projection.group_projection(group, cases)["status"]
        if group.cancel_requested_at:
            for case in cases:
                if case.run is not None and case.run.state == "QUEUED":
                    await close_unstarted(lease, case)
            continue
        if state in projection.TERMINAL_GROUPS or state == "RECOVERY_REQUIRED":
            continue
        for case in cases:
            if case.run is not None and case.run.state == "QUEUED" and await runs.cancellation_requested(str(case.run_id)):
                await close_unstarted(lease, case)
            elif case.phase == "MATERIALIZED":
                await repair_inputs(case)


async def materialize_next(lease: SingleWorkerLease) -> bool:
    lease.require_owned()
    for group in await ExperimentGroup.all().order_by("created_at", "experiment_id"):
        if group.cancel_requested_at:
            continue
        cases = await service.cases_for(group)
        if projection.group_projection(group, cases)["status"] in projection.TERMINAL_GROUPS | {"RECOVERY_REQUIRED"}:
            continue
        for case in cases:
            if case.phase == "PLANNED":
                try:
                    await materialize(lease, case.case_id)
                except ContractError as error:
                    if error.code == "DB_UNAVAILABLE":
                        raise
                    await block(case, error)
                    return False
                current = await ExperimentCase.get(case_id=case.case_id)
                if current.phase == "MATERIALIZED":
                    await repair_inputs(current)
                return True
    return False


async def cancel_all_pending() -> None:
    from .admission import set_accepting

    await set_accepting(False)
    for group in await ExperimentGroup.all():
        if projection.group_projection(group, await service.cases_for(group))["status"] not in projection.TERMINAL_GROUPS:
            await service.cancel(ControlActor(group.owner_id, True), group.experiment_id)
