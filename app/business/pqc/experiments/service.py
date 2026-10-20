"""Atomic experiment publication, owner-scoped reads, durable cancellation."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4

from tortoise.transactions import in_transaction

from app.business.pqc.business import repository as business
from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain import management
from app.business.pqc.domain import service as datasets
from app.business.pqc.domain.models import Acceptance, ExperimentCase, ExperimentGroup
from app.business.pqc.orchestration import repository as runs
from app.business.pqc.orchestration import service as execution
from app.utils import get_db_conn, radar_log
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from . import catalog, matrix, projection
from .transactions import retry


async def owned_group(actor: ControlActor, group_id: str | UUID, *, transaction=None, lock: bool = False) -> ExperimentGroup:
    query = ExperimentGroup.filter(experiment_id=UUID(str(group_id)), owner_id=actor.require_authenticated()).using_db(transaction)
    if lock:
        query = query.select_for_update()
    row = await query.first()
    if row is None:
        radar_log("PQC experiment access denied", level="WARNING", data={"resource_id": str(group_id)})
        raise ContractError("EXPERIMENT_NOT_FOUND", "Experiment is unavailable to this actor", "experiment_id")
    if lock:
        await ExperimentGroup.filter(experiment_id=row.experiment_id).using_db(transaction).update(preview_hash=row.preview_hash)
    return row


async def cases_for(group: ExperimentGroup, *, transaction=None) -> list[ExperimentCase]:
    return await ExperimentCase.filter(group_id=group.experiment_id).using_db(transaction).order_by("ordinal").prefetch_related("run")


async def summary(actor: ControlActor, group_id: str | UUID) -> dict:
    group = await owned_group(actor, group_id)
    return projection.group_projection(group, await cases_for(group))


async def preview(actor: ControlActor, selection: dict, *, options: dict | None = None, transaction=None, freeze: bool = False) -> dict:
    selected = matrix.normalize(selection)
    options = await asyncio.to_thread(catalog.options) if options is None else options
    summaries, errors = {}, []
    for uid in selected["dataset_ids"]:
        try:
            row = await management.lock_available(actor, uid, transaction) if transaction else await datasets._owned_dataset(actor, uid)
            if row.deleted_at:
                raise ContractError("DATASET_DELETED", "Batch has been removed", "dataset_ids")
            items, digest = await management.content(row, transaction=transaction, freeze=freeze)
            if "first-amount-plus-one" in selected["scenarios"] and items[0]["amount_fen"] >= 10**12:
                raise ContractError("LIMIT_EXCEEDED", "First payment cannot be increased within canonical amount bounds", "scenarios")
            value = await management.summary(row, transaction=transaction)
            value["dataset_digest"] = digest
            summaries[uid] = value
        except ContractError as error:
            errors.append(error.as_dict())
    value = matrix.expand(selected, summaries, options)
    value["invalid_selections"] = errors + value["invalid_selections"]
    value["can_execute"] = not value["invalid_selections"]
    if value["can_execute"]:
        value["preview_hash"] = matrix.preview_digest(value)
    return value


async def create(actor: ControlActor, request: dict) -> dict:
    validate("experiment_create_request", request)
    owner = actor.require_authenticated()
    selected = matrix.normalize({key: request[key] for key in ("control_contract_version", "dataset_ids", "signatures", "key_establishment_ids", "scenarios")})
    request_hash = matrix.digest(dict(selection=selected, preview_hash=request["preview_hash"]))
    key = UUID(request["client_request_id"])

    async def existing(transaction=None):
        prior = await ExperimentGroup.filter(owner_id=owner, client_request_id=key).using_db(transaction).first()
        if prior and prior.request_hash != request_hash:
            raise ContractError("IDEMPOTENCY_CONFLICT", "Retry key belongs to a different experiment request")
        return prior

    prior = await existing()
    if prior:
        return await summary(actor, prior.experiment_id)
    options = await asyncio.to_thread(catalog.options)

    async def operation():
        async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
            prior = await existing(transaction)
            if prior:
                return str(prior.experiment_id)
            from .admission import require_open

            await require_open(transaction)
            # Acquire batch locks in canonical UUID order; freeze only within the
            # same transaction as all Group/Case records.
            value = await preview(actor, selected, options=options, transaction=transaction, freeze=True)
            if not value["can_execute"]:
                error = value["invalid_selections"][0]
                raise ContractError(error["error_code"], error["message"], error["field"])
            if value["preview_hash"] != request["preview_hash"]:
                raise ContractError("PREVIEW_STALE", "Batch content or verified capability changed; preview again")
            group = await ExperimentGroup.create(
                owner_id=owner,
                client_request_id=key,
                request_hash=request_hash,
                preview_hash=value["preview_hash"],
                selection_snapshot=selected,
                catalog_snapshot=dict(options=options, planned_item_executions=value["planned_item_executions"]),
                using_db=transaction,
            )
            for case in value["cases"]:
                run_id = str(uuid4())
                config = execution.build_run_config(run_id, case["dataset"], case["signature"]["selection"], case["key_establishment"]["tls_profile"])
                metadata = dict(
                    run_id=run_id,
                    fault_plan=None if case["scenario"] == "normal" else execution.FAULT,
                    fault_description=None if case["scenario"] == "normal" else "After real signing add one fen to the first payload amount; preserve signature and original Dataset",
                    manifest=case["signature"]["manifest"],
                    capability=case["signature"]["capability"],
                    process_policy="one sign_batch, sequential packets, fresh curl per packet",
                    **{field: deepcopy(case[field]) for field in ("dataset", "signature", "key_establishment", "scenario")},
                )
                await ExperimentCase.create(
                    group=group,
                    dataset_id=UUID(case["dataset"]["dataset_id"]),
                    ordinal=case["ordinal"],
                    combination_hash=case["combination_hash"],
                    planned_run_id=UUID(run_id),
                    phase="PLANNED",
                    run_config_snapshot=config,
                    execution_metadata_snapshot=metadata,
                    using_db=transaction,
                )
            return str(group.experiment_id)

    group_id = await retry(operation)
    radar_log("PQC experiment published", data={"experiment_id": group_id})
    return await summary(actor, group_id)


async def list_groups(actor: ControlActor, page: int, page_size: int) -> dict:
    query = ExperimentGroup.filter(owner_id=actor.require_authenticated()).order_by("-created_at", "-experiment_id")
    return dict(
        page=page,
        page_size=page_size,
        total=await query.count(),
        items=[projection.group_projection(group, await cases_for(group)) for group in await query.offset((page - 1) * page_size).limit(page_size)],
    )


async def list_cases(actor: ControlActor, group_id: str | UUID, page: int, page_size: int, *, results: bool = False) -> dict:
    group = await owned_group(actor, group_id)
    query = ExperimentCase.filter(group_id=group.experiment_id).order_by("ordinal")
    rows = await query.offset((page - 1) * page_size).limit(page_size).prefetch_related("run")
    items = []
    for row in rows:
        counts = business._counts(await Acceptance.filter(run_id=row.run_id)) if row.run_id else None
        value = projection.case_projection(row, counts=counts, include_result=results)
        if results and row.run_id:
            from app.business.pqc.domain.models import AttemptRecord

            attempts = await AttemptRecord.filter(run_id=row.run_id)
            if attempts:
                from app.business.pqc.orchestration import runtime_files
                from tools.contracts.canonical_encoding import load_json

                try:
                    observations = load_json(runtime_files.read(runtime_files.run_directory(str(row.run_id)) / "observations.json"))
                    expected = {(str(item.packet_id), str(item.request_id)) for item in attempts}
                    groups = set()
                    for observation in observations:
                        context = observation.get("gateway_context")
                        if observation.get("run_id") != str(row.run_id) or (observation.get("packet_id"), observation.get("request_id")) not in expected:
                            raise ContractError("CONTENT_CONFLICT", "Observed handshake is not bound to this Case/Run")
                        if context and context.get("request_id") == observation.get("request_id"):
                            validate("gateway_context", context)
                            groups.add(context["actual_group"])
                    value["observed_groups"] = sorted(groups) or None
                    value["observations_reason_code"] = None if groups else "NOT_MEASURED"
                    if groups and groups != {row.run_config_snapshot["tls_profile"]["expected_group"]}:
                        value["observations_reason_code"] = "PROFILE_MISMATCH"
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    value["observations_reason_code"] = "RESULT_INCOMPLETE"
        # The immutable submission snapshot survives logical deletion. Surface
        # the current deleted marker only; never rewrite its content identity.
        current = await datasets._owned_dataset(actor, row.dataset_id)
        value["dataset"]["deleted_at"] = datasets._timestamp(current.deleted_at) if current.deleted_at else None
        items.append(value)
    return dict(page=page, page_size=page_size, total=await query.count(), items=items)


async def cancel(actor: ControlActor, group_id: str | UUID) -> dict:
    async def operation():
        async with in_transaction(get_db_conn(ExperimentGroup)) as transaction:
            group = await owned_group(actor, group_id, transaction=transaction, lock=True)
            cases = await cases_for(group, transaction=transaction)
            if projection.group_projection(group, cases)["status"] in projection.TERMINAL_GROUPS:
                return
            if group.cancel_requested_at is None:
                group.cancel_requested_at = datetime.now(timezone.utc)
                await group.save(using_db=transaction, update_fields=["cancel_requested_at", "updated_at"])
            for case in sorted(cases, key=lambda row: str(row.planned_run_id)):
                if case.run_id:
                    await runs.request_cancel_in_transaction(actor, str(case.run_id), transaction)
                elif case.phase in {"PLANNED", "BLOCKED"}:
                    case.phase = "CANCELLED"
                    await case.save(using_db=transaction, update_fields=["phase"])

    await retry(operation)
    return await summary(actor, group_id)
