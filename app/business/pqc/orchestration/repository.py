"""P07 execution-only storage; P06 remains the sole acceptance authority."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, TypeVar
from uuid import UUID

from tortoise.exceptions import IntegrityError, OperationalError
from tortoise.transactions import in_transaction

from app.business.pqc.business import repository as business
from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain import service as datasets
from app.business.pqc.domain.models import Acceptance, AttemptRecord, RunContextRecord, RunEventRecord, RunMetadata
from app.utils import get_db_conn
from tools.contracts.business_validation import validate_run_result, validate_transition
from tools.contracts.errors import ContractError

_T = TypeVar("_T")


async def _retry(operation: Callable[[], Awaitable[_T]]) -> _T:
    for attempt in range(8):
        try:
            return await operation()
        except (OperationalError, IntegrityError) as error:
            if isinstance(error, OperationalError) and not any(k in str(error).lower() for k in ("locked", "busy", "serialize", "deadlock")):
                raise
            if attempt == 7:
                raise ContractError("DB_UNAVAILABLE", "Concurrent Run observation could not be committed") from None
            await asyncio.sleep(0.01 * (attempt + 1))
    raise AssertionError("Retry loop must return or raise on its last attempt")


async def append_event(run_id: str, value: dict) -> dict:
    return await _retry(lambda: business.append_event(run_id, value))


async def set_state(run_id: str, state: str) -> dict:
    return await _retry(lambda: business.set_run_state(run_id, state))


async def cancellation_requested(run_id: str) -> bool:
    rows = await RunEventRecord.filter(run_id=UUID(run_id)).order_by("-seq").limit(1500)
    return any(row.event_snapshot["event_type"] == "CANCEL_REQUESTED" for row in rows)


async def request_cancel(actor: ControlActor, run_id: str) -> bool:
    """The durable DB event is authority; cancel.json is a fast projection."""

    async def operation():
        async with in_transaction(get_db_conn(RunMetadata)) as transaction:
            return await request_cancel_in_transaction(actor, run_id, transaction)

    return await _retry(operation)


async def request_cancel_in_transaction(actor: ControlActor, run_id: str, transaction) -> bool:
    owner = actor.require_authenticated()
    row = await RunMetadata.filter(run_id=UUID(run_id), owner_id=owner).using_db(transaction).select_for_update().first()
    if row is None:
        raise ContractError("RUN_NOT_FOUND", "Run is unavailable to this actor")
    if row.state in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}:
        return False
    changed = await RunMetadata.filter(run_id=row.run_id, state=row.state).using_db(transaction).update(state=row.state)
    if changed != 1:
        return False
    prior = await RunEventRecord.filter(run_id=row.run_id).using_db(transaction).order_by("-seq").limit(1500)
    if not any(e.event_snapshot["event_type"] == "CANCEL_REQUESTED" for e in prior):
        await business._append_event(transaction, row, event("CANCEL_REQUESTED", state=row.state, reason_code="CANCELLED"))
    return True


def event(kind: str, *, state=None, elapsed_ms=None, payment_id=None, packet_id=None, item_result=None, reason_code=None) -> dict:
    return dict(
        schema_version="1.0.0",
        event_type=kind,
        state=state,
        elapsed_ms=elapsed_ms,
        occurred_at=datetime.now(timezone.utc).isoformat(),
        payment_id=payment_id,
        packet_id=packet_id,
        item_result=item_result,
        reason_code=reason_code,
    )


async def snapshot(run_id: str) -> dict:
    row = await RunMetadata.filter(run_id=UUID(run_id)).first()
    if row is None:
        raise ContractError("RUN_NOT_FOUND", "Run does not exist")
    actor = ControlActor(row.owner_id, True)  # Internal persisted owner; never an HTTP-supplied identity.
    dataset = await datasets.get_dataset(actor, str(row.dataset_id))
    context = await RunContextRecord.filter(run_id=row.run_id).first()
    rows = await Acceptance.filter(run_id=row.run_id).order_by("payment_id")
    attempts = await AttemptRecord.filter(run_id=row.run_id).order_by("started_at", "attempt_id")
    return dict(
        actor=actor,
        config=deepcopy(row.config_snapshot),
        state=row.state,
        dataset=dataset,
        context=None if context is None else deepcopy(context.context_snapshot),
        items=[business._item_result(item) for item in rows],
        attempts=[business._attempt_dto(item) for item in attempts],
    )


async def bank_context(run_id: str) -> dict:
    row = await RunContextRecord.filter(run_id=UUID(run_id)).first()
    if row is None:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Bank requires the persisted RunContext")
    return deepcopy(row.context_snapshot)


async def claim_next(lease) -> str | None:
    """The Linux flock lease serializes all worker processes, across Run IDs."""
    lease.require_owned()
    async with in_transaction(get_db_conn(RunMetadata)) as transaction:
        active = await RunMetadata.filter(state__in=["PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"]).using_db(transaction).exists()
        if active:
            raise ContractError("RECOVERY_REQUIRED", "Previous execution requires recovery before a new claim")
        from app.business.pqc.experiments.scheduler import allowed

        candidates = await RunMetadata.filter(state="QUEUED").using_db(transaction).order_by("created_at", "run_id")
        row = None
        for candidate in candidates:
            if await allowed(transaction, candidate.run_id):
                row = await RunMetadata.filter(run_id=candidate.run_id, state="QUEUED").using_db(transaction).select_for_update().first()
                if row is not None:
                    break
        if row is None:
            return None
        changed = await RunMetadata.filter(run_id=row.run_id, state="QUEUED").using_db(transaction).update(state="PREFLIGHT")
        if changed != 1:
            return None
        row.state = "PREFLIGHT"
        await business._append_event(transaction, row, event("STATE_CHANGED", state="PREFLIGHT"))
        return str(row.run_id)


async def claim_cancelled_queued(lease: Any, actor: ControlActor, run_id: str) -> str | None:
    """Claim only an owned, durably cancelled queued Run for safe closure."""
    lease.require_owned()
    if lease.previous is not None or lease.record is not None:
        raise ContractError("RECOVERY_REQUIRED", "Recover and close the existing lease before queued cancellation closure")
    owner = actor.require_authenticated()
    parsed = UUID(run_id)
    from app.business.pqc.domain.models import ExperimentCase

    case = await ExperimentCase.filter(run_id=parsed).prefetch_related("group").first()
    if case is not None:
        if case.group.owner_id != owner:
            raise ContractError("RUN_NOT_FOUND", "Run is unavailable to this actor")
        from app.business.pqc.experiments.scheduler import close_unstarted

        await close_unstarted(lease, case)
        return None

    async def operation() -> str | None:
        async with in_transaction(get_db_conn(RunMetadata)) as transaction:
            if await RunMetadata.filter(state__in=["PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"]).using_db(transaction).exists():
                raise ContractError("RECOVERY_REQUIRED", "Previous execution requires recovery before cancellation closure")
            row = await RunMetadata.filter(run_id=parsed, owner_id=owner, state="QUEUED").using_db(transaction).select_for_update().first()
            if row is None:
                return None
            if row.result_snapshot is not None:
                raise ContractError("CONTENT_CONFLICT", "Queued cancellation cannot replace a saved result")
            prior = await RunEventRecord.filter(run_id=parsed).using_db(transaction).order_by("-seq").limit(1500)
            if not any(record.event_snapshot["event_type"] == "CANCEL_REQUESTED" for record in prior):
                raise ContractError("INVALID_STATE_TRANSITION", "Queued closure requires the authorized durable cancellation first")
            validate_transition(row.state, "PREFLIGHT")
            changed = await RunMetadata.filter(run_id=parsed, owner_id=owner, state="QUEUED").using_db(transaction).update(state="PREFLIGHT")
            if changed != 1:
                return None
            row.state = "PREFLIGHT"
            await business._append_event(transaction, row, event("STATE_CHANGED", state="PREFLIGHT"))
            return str(row.run_id)

    return await _retry(operation)


async def save_terminal(lease, run_id: str, result: dict) -> dict:
    """Commit final state, exact immutable result and event in one transaction."""
    return await _retry(lambda: _save_terminal(lease, run_id, result))


async def _save_terminal(lease, run_id: str, result: dict) -> dict:
    lease.require_owned()
    validate_run_result(result)
    async with in_transaction(get_db_conn(RunMetadata)) as transaction:
        row = await RunMetadata.filter(run_id=UUID(run_id)).using_db(transaction).select_for_update().first()
        if row is None or result["run_id"] != run_id or result["config"] != row.config_snapshot:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Result differs from immutable Run configuration")
        if result["state"] in {"COMPLETED", "COMPLETED_WITH_REJECTIONS"}:
            cancellations = await RunEventRecord.filter(run_id=row.run_id).using_db(transaction).order_by("-seq").limit(1500)
            if any(e.event_snapshot["event_type"] == "CANCEL_REQUESTED" for e in cancellations):
                raise ContractError("CANCELLED", "Durable cancellation was committed before Run finalization")
        actual = await Acceptance.filter(run_id=row.run_id).using_db(transaction).order_by("payment_id")
        if result["items"] != [business._item_result(item) for item in actual]:
            raise ContractError("CONTENT_CONFLICT", "Result decisions differ from persisted bank outcomes")
        attempts = await AttemptRecord.filter(run_id=row.run_id).using_db(transaction).order_by("started_at", "attempt_id")
        if result["attempts"] != [business._attempt_dto(item) for item in attempts]:
            raise ContractError("CONTENT_CONFLICT", "Result attempts differ from persisted transport observations")
        validate_transition(row.state, result["state"])
        if row.result_snapshot is not None:
            if row.result_snapshot != result or row.state != result["state"]:
                raise ContractError("CONTENT_CONFLICT", "Final RunResult is immutable")
            return deepcopy(row.result_snapshot)
        row.state = result["state"]
        row.result_snapshot = deepcopy(result)
        await row.save(using_db=transaction, update_fields=["state", "result_snapshot", "updated_at"])
        await business._append_event(transaction, row, event("FINAL_RESULT", state=row.state, elapsed_ms=result["timings"]["batch_elapsed_ms"]))
    return deepcopy(result)
