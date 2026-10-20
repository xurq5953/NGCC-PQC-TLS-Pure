"""Persistent P06 business operations over the framework's Tortoise models.

This module accepts only P05-sealed instructions.  It never verifies or mints
cryptographic results and never imports the test-only instruction factory.
"""

from __future__ import annotations

import asyncio
import hashlib
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from tortoise.exceptions import IntegrityError, OperationalError
from tortoise.transactions import in_transaction

from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain.models import (
    Acceptance,
    AttemptRecord,
    Dataset,
    PaymentItem,
    RunContextRecord,
    RunEventRecord,
    RunMetadata,
)
from app.utils import get_db_conn, radar_log
from tools.contracts import business_validation, canonical_encoding
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate
from tools.contracts.verified import VerifiedInstruction

_LOCAL_TZ = ZoneInfo("Asia/Shanghai")
_ITEM_STATES = ("ACCEPTED", "REJECTED", "NOT_SENT", "UNKNOWN", "PENDING")
_TERMINAL_STATES = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}


def _owner(actor: ControlActor) -> str:
    if not isinstance(actor, ControlActor):
        radar_log("PQC control access denied: missing actor", level="WARNING")
        raise ContractError("UNAUTHORIZED", "authenticated control actor is required")
    try:
        return actor.require_authenticated()
    except ContractError:
        # Never include credentials or internal user IDs in this audit event.
        radar_log("PQC control access denied: unauthenticated actor", level="WARNING")
        raise


def _log_run_access_denied(run_id: UUID) -> None:
    radar_log("PQC Run access denied", level="WARNING", data={"resource_id": str(run_id)})


def _uuid(value: UUID | str, field: str) -> UUID:
    try:
        parsed = value if isinstance(value, UUID) else UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise ContractError("INVALID_ID", f"{field} must be a UUID", field) from error
    if isinstance(value, str) and str(parsed) != value:
        raise ContractError("INVALID_ID", f"{field} must use canonical lowercase UUID form", field)
    return parsed


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=_LOCAL_TZ) if value.tzinfo is None else value
    return aware.isoformat(timespec="seconds")


def _attempt_timestamp(value: datetime | None) -> str | None:
    """Preserve the stored instant used by immutable Attempt recovery checks."""
    if value is None:
        return None
    aware = value.replace(tzinfo=_LOCAL_TZ) if value.tzinfo is None else value
    return aware.isoformat(timespec="microseconds")


def _timestamp_key(value: str | datetime) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    aware = parsed.replace(tzinfo=_LOCAL_TZ) if parsed.tzinfo is None else parsed
    return aware.astimezone(timezone.utc)


def _database_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(_LOCAL_TZ).replace(tzinfo=None)


def _payment(row: PaymentItem) -> dict[str, Any]:
    return {
        "payment_id": row.payment_id,
        "payer_id": row.payer_id,
        "payee_id": row.payee_id,
        "amount_fen": row.amount_fen,
        "currency": row.currency,
        "purpose": row.purpose,
    }


def _item_result(row: Acceptance, *, duplicate: bool = False) -> dict[str, Any]:
    value = {
        "payment_id": row.payment_id,
        "state": row.state,
        "valid": row.valid,
        "duplicate": duplicate,
        "reason_code": row.reason_code,
        "payload_digest": row.payload_digest,
    }
    business_validation.validate_item_result(value)
    return value


def _acceptance_dto(run_id: UUID, item: dict[str, Any]) -> dict[str, Any]:
    value = {"schema_version": "1.0.0", "run_id": str(run_id), "item": item}
    business_validation.validate_acceptance_result(value)
    return value


async def _run(run_id: UUID, *, using_db=None, for_update: bool = False) -> RunMetadata:
    query = RunMetadata.filter(run_id=run_id)
    if using_db is not None:
        query = query.using_db(using_db)
    if for_update:
        query = query.select_for_update()
    result = await query.first()
    if result is None:
        raise ContractError("RUN_NOT_FOUND", "Run does not exist", "run_id")
    return result


async def _owned_run(actor: ControlActor, run_id: UUID | str) -> tuple[UUID, RunMetadata]:
    owner_id = _owner(actor)
    parsed = _uuid(run_id, "run_id")
    run = await RunMetadata.filter(run_id=parsed, owner_id=owner_id).first()
    if run is None:
        _log_run_access_denied(parsed)
        raise ContractError("RUN_NOT_FOUND", "Run is unavailable to this actor", "run_id")
    return parsed, run


async def _dataset(dataset_id: UUID, *, using_db=None, for_update: bool = False) -> Dataset:
    query = Dataset.filter(dataset_id=dataset_id)
    if using_db is not None:
        query = query.using_db(using_db)
    if for_update:
        query = query.select_for_update()
    result = await query.first()
    if result is None:
        raise ContractError("DATASET_NOT_FROZEN", "Run Dataset no longer exists", "dataset_id")
    return result


async def _dataset_items(dataset_id: UUID, *, using_db=None) -> list[PaymentItem]:
    query = PaymentItem.filter(dataset_id=dataset_id).order_by("payment_id")
    if using_db is not None:
        query = query.using_db(using_db)
    return await query


def _validate_frozen_dataset(dataset: Dataset, rows: list[PaymentItem]) -> tuple[list[dict[str, Any]], bytes]:
    if dataset.state != "FROZEN" or dataset.frozen_bytes is None or dataset.dataset_digest is None:
        raise ContractError("DATASET_NOT_FROZEN", "Run requires an immutable frozen Dataset", "dataset_id")
    items = [_payment(row) for row in rows]
    encoded = canonical_encoding.encode_dataset(items)
    digest = hashlib.sha256(encoded).hexdigest()
    if encoded != dataset.frozen_bytes or digest != dataset.dataset_digest:
        raise ContractError("DATASET_CONFLICT", "stored Dataset items differ from its frozen B05 bytes", "dataset_digest")
    return items, encoded


def _run_metadata(run: RunMetadata) -> dict[str, Any]:
    return {
        "run_id": str(run.run_id),
        "dataset_id": str(run.dataset_id),
        "dataset_digest": run.dataset_digest,
        "state": run.state,
        "config": deepcopy(run.config_snapshot),
        "created_at": _timestamp(run.created_at),
        "updated_at": _timestamp(run.updated_at),
    }


def _counts(rows: list[Acceptance]) -> dict[str, int]:
    counts = {state.lower(): 0 for state in _ITEM_STATES}
    for row in rows:
        if row.state not in _ITEM_STATES:
            raise ContractError("RESULT_INCOMPLETE", "stored item state is outside the P02 contract", "state")
        counts[row.state.lower()] += 1
    counts["total"] = len(rows)
    return counts


def _attempt_dto(record: AttemptRecord) -> dict[str, Any]:
    return {
        "attempt_id": str(record.attempt_id),
        "run_id": str(record.run_id),
        "packet_id": str(record.packet_id),
        "request_id": str(record.request_id),
        "state": record.state,
        "duplicate": record.duplicate,
        "payment_ids": deepcopy(record.payment_ids),
        "started_at": _attempt_timestamp(record.started_at),
        "ended_at": _attempt_timestamp(record.ended_at),
        "reason_code": record.reason_code,
        "http_status": record.http_status,
    }


def _same_attempt(left: dict[str, Any], right: dict[str, Any]) -> bool:
    timestamp_fields = ("started_at", "ended_at")
    for field in left:
        if field in timestamp_fields:
            if left[field] is None or right[field] is None:
                if left[field] is not right[field]:
                    return False
            elif _timestamp_key(left[field]) != _timestamp_key(right[field]):
                return False
        elif left[field] != right[field]:
            return False
    return True


async def create_run(actor: ControlActor, config: dict[str, Any]) -> dict[str, Any]:
    """Bind an immutable P02 RunConfig to an owned frozen Dataset.

    The caller supplies the complete internally allocated RunConfig (including
    its server-selected run_id); the repository snapshots it and creates one
    PENDING row for each frozen payment.
    """
    async with in_transaction(get_db_conn(RunMetadata)) as transaction:
        await create_run_in_transaction(actor, config, transaction)
    return await get_run(actor, config["run_id"])


async def create_run_in_transaction(actor: ControlActor, config: dict[str, Any], transaction) -> RunMetadata:
    owner_id = _owner(actor)
    snapshot = deepcopy(config)
    business_validation.validate_run_config(snapshot)
    run_id = _uuid(snapshot["run_id"], "run_id")
    dataset_id = _uuid(snapshot["dataset_id"], "dataset_id")
    from app.business.pqc.experiments.admission import require_open

    await require_open(transaction)

    dataset = await Dataset.filter(dataset_id=dataset_id, owner_id=owner_id).using_db(transaction).select_for_update().first()
    if dataset is None:
        radar_log("PQC Dataset access denied while creating Run", level="WARNING", data={"resource_id": str(dataset_id)})
        raise ContractError("NOT_DECLARED", "Dataset is unavailable to this actor", "dataset_id")
    from app.business.pqc.domain.management import lock_available

    await lock_available(actor, dataset_id, transaction)
    rows = await _dataset_items(dataset_id, using_db=transaction)
    items, _ = _validate_frozen_dataset(dataset, rows)
    if snapshot["dataset_digest"] != dataset.dataset_digest:
        raise ContractError("DATASET_CONFLICT", "RunConfig digest differs from frozen Dataset", "dataset_digest")
    if snapshot["generator_version"] != dataset.generator_version:
        raise ContractError("RUN_CONTEXT_MISMATCH", "RunConfig generator differs from Dataset", "generator_version")
    if not items:
        raise ContractError("DATASET_NOT_FROZEN", "Run Dataset must have at least one payment", "dataset_id")
    run = await RunMetadata.create(
        run_id=run_id,
        dataset=dataset,
        owner_id=owner_id,
        dataset_digest=dataset.dataset_digest,
        state="QUEUED",
        config_snapshot=snapshot,
        result_snapshot=None,
        using_db=transaction,
    )
    await Acceptance.bulk_create(
        [
            Acceptance(
                run=run,
                payment_id=item["payment_id"],
                state="PENDING",
                valid=None,
                reason_code=None,
                payload_digest=None,
                accepted_at=None,
                payment_snapshot=None,
            )
            for item in items
        ],
        using_db=transaction,
    )
    return run


async def register_run_context(actor: ControlActor, context: dict[str, Any]) -> dict[str, Any]:
    """Register one authenticated, complete public RunContext snapshot."""
    owner_id = _owner(actor)
    snapshot = deepcopy(context)
    business_validation.validate_run_context(snapshot)
    run_id = _uuid(snapshot["run_id"], "run_id")
    dataset_id = _uuid(snapshot["dataset_id"], "dataset_id")
    connection = get_db_conn(RunContextRecord)
    async with in_transaction(connection) as transaction:
        run = await RunMetadata.filter(run_id=run_id, owner_id=owner_id).using_db(transaction).select_for_update().first()
        if run is None:
            _log_run_access_denied(run_id)
            raise ContractError("RUN_NOT_FOUND", "Run is unavailable to this actor", "run_id")
        if run.dataset_id != dataset_id or run.dataset_digest != snapshot["dataset_digest"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext Dataset binding differs from Run")
        config = run.config_snapshot
        algorithm = config["algorithm"]
        if snapshot["algorithm_id"] != algorithm["algorithm_id"] or snapshot["parameter_set_id"] != algorithm["parameter_set_id"] or snapshot["tls_profile_id"] != config["tls_profile_id"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext algorithm/profile differs from immutable RunConfig")
        dataset = await _dataset(dataset_id, using_db=transaction, for_update=True)
        if dataset.owner_id != owner_id or dataset.dataset_digest != run.dataset_digest:
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext Dataset is not owned by this Run")
        rows = await _dataset_items(dataset_id, using_db=transaction)
        items, _ = _validate_frozen_dataset(dataset, rows)
        if any(item["payer_id"] != snapshot["payer_id"] for item in items):
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext payer does not match every frozen payment", "payer_id")
        expected_records = [{"payment_id": item["payment_id"], "record_digest": hashlib.sha256(canonical_encoding.encode_record(item)).hexdigest()} for item in items]
        if snapshot["allowed_records"] != expected_records:
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext allowed_records do not match exact frozen B05 records", "allowed_records")
        previous = await RunContextRecord.filter(run_id=run_id).using_db(transaction).first()
        if previous is not None:
            if previous.context_snapshot != snapshot:
                raise ContractError("CONTENT_CONFLICT", "RunContext is immutable once registered", "run_id")
            return deepcopy(previous.context_snapshot)
        try:
            await RunContextRecord.create(run=run, context_snapshot=snapshot, using_db=transaction)
        except IntegrityError:
            previous = await RunContextRecord.filter(run_id=run_id).using_db(transaction).first()
            if previous is None or previous.context_snapshot != snapshot:
                raise ContractError("CONTENT_CONFLICT", "concurrent RunContext registration conflicts", "run_id")
        return deepcopy(snapshot)


def _instruction_context(context: dict[str, Any]) -> dict[str, str]:
    return {name: context[name] for name in canonical_encoding.CONTEXT_FIELDS}


async def _accept_once(instruction: VerifiedInstruction) -> dict[str, Any]:
    """One CAS-backed attempt; callers retry only transient SQLite busy errors."""
    fields = instruction.as_dict()
    validate("verified_instruction", fields)
    payment = deepcopy(fields["payment"])
    canonical_encoding.validate_payment(payment)
    run_id = _uuid(instruction.run_id, "run_id")
    dataset_id = _uuid(instruction.dataset_id, "dataset_id")
    connection = get_db_conn(Acceptance)
    async with in_transaction(connection) as transaction:
        run = await _run(run_id, using_db=transaction, for_update=True)
        if run.dataset_id != dataset_id or run.dataset_digest != fields["dataset_digest"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "sealed instruction Dataset differs from Run")
        context_record = await RunContextRecord.filter(run_id=run_id).using_db(transaction).first()
        if context_record is None:
            raise ContractError("RUN_CONTEXT_MISMATCH", "RunContext must be registered before acceptance")
        context = deepcopy(context_record.context_snapshot)
        business_validation.validate_run_context(context)
        expected_bindings = {
            "run_id": context["run_id"],
            "dataset_id": context["dataset_id"],
            "dataset_digest": context["dataset_digest"],
            "key_id": context["key_id"],
            "algorithm_id": context["algorithm_id"],
            "parameter_set_id": context["parameter_set_id"],
            "tls_profile_id": context["tls_profile_id"],
        }
        if any(fields[name] != value for name, value in expected_bindings.items()):
            raise ContractError("RUN_CONTEXT_MISMATCH", "sealed instruction identity differs from registered RunContext")
        encoded_payload = canonical_encoding.encode_payload(_instruction_context(context), payment)
        digest = hashlib.sha256(encoded_payload).hexdigest()
        if digest != fields["payload_digest"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "sealed instruction payload digest is not canonical", "payload_digest")
        result_row = await Acceptance.filter(run_id=run_id, payment_id=payment["payment_id"]).using_db(transaction).first()
        if result_row is None:
            raise ContractError("RUN_CONTEXT_MISMATCH", "payment is outside the Run's frozen workload", "payment_id")
        if result_row.state == "ACCEPTED":
            if result_row.payload_digest == digest and result_row.payment_snapshot == payment:
                return _acceptance_dto(run_id, _item_result(result_row, duplicate=True))
            raise ContractError("CONTENT_CONFLICT", "accepted payment_id is already bound to different content", "payment_id")
        if result_row.state != "PENDING":
            raise ContractError("CONTENT_CONFLICT", "a non-pending item result cannot be replaced by acceptance", "payment_id")
        allowed = next((item for item in context["allowed_records"] if item["payment_id"] == payment["payment_id"]), None)
        record_digest = hashlib.sha256(canonical_encoding.encode_record(payment)).hexdigest()
        if allowed is None or allowed["record_digest"] != record_digest:
            raise ContractError("CONTENT_CONFLICT", "verified payment content differs from its registered frozen-record digest", "payment_id")
        rows = await _dataset_items(dataset_id, using_db=transaction)
        dataset = await _dataset(dataset_id, using_db=transaction)
        frozen_items, _ = _validate_frozen_dataset(dataset, rows)
        frozen = next((item for item in frozen_items if item["payment_id"] == payment["payment_id"]), None)
        if frozen != payment:
            raise ContractError("CONTENT_CONFLICT", "verified payment content differs from immutable Dataset content", "payment_id")
        changed = (
            await Acceptance
            .filter(run_id=run_id, payment_id=payment["payment_id"], state="PENDING")
            .using_db(transaction)
            .update(
                state="ACCEPTED",
                valid=True,
                reason_code=None,
                payload_digest=digest,
                accepted_at=datetime.now(_LOCAL_TZ),
                payment_snapshot=payment,
            )
        )
        if changed != 1:
            latest = await Acceptance.filter(run_id=run_id, payment_id=payment["payment_id"]).using_db(transaction).first()
            if latest is not None and latest.state == "ACCEPTED" and latest.payload_digest == digest and latest.payment_snapshot == payment:
                return _acceptance_dto(run_id, _item_result(latest, duplicate=True))
            raise ContractError("CONTENT_CONFLICT", "concurrent acceptance changed the item result", "payment_id")
        accepted = await Acceptance.filter(run_id=run_id, payment_id=payment["payment_id"]).using_db(transaction).first()
        if accepted is None:
            raise ContractError("RUN_CONTEXT_MISMATCH", "accepted payment could not be read after persistence", "payment_id")
        return _acceptance_dto(run_id, _item_result(accepted))


async def accept_verified(instruction: VerifiedInstruction) -> dict[str, Any]:
    """Persist one P05-sealed result exactly once; never performs verification."""
    if type(instruction) is not VerifiedInstruction:
        raise ContractError("UNAUTHORIZED", "accept_verified requires an exact P05 VerifiedInstruction")
    # SQLite can report SQLITE_BUSY when concurrent readers upgrade to writers.
    # Retry only that storage-level condition; uniqueness/CAS remains the source
    # of idempotency and every attempt re-reads the authoritative state.
    for index in range(5):
        try:
            return await _accept_once(instruction)
        except OperationalError as error:
            text = str(error).lower()
            if index == 4 or not any(token in text for token in ("locked", "busy")):
                raise
            await asyncio.sleep(0.01 * (2**index))
    raise AssertionError("unreachable bounded acceptance retry")


async def get_run(actor: ControlActor, run_id: UUID | str) -> dict[str, Any]:
    _, run = await _owned_run(actor, run_id)
    return await _run_summary(run)


async def _run_summary(run: RunMetadata) -> dict[str, Any]:
    parsed = run.run_id
    rows = await Acceptance.filter(run_id=parsed).order_by("payment_id")
    result = _run_metadata(run)
    result["counts"] = _counts(rows)
    result["counts"]["duplicate_attempts"] = await AttemptRecord.filter(run_id=parsed, duplicate=True).count()
    return result


async def list_runs(actor: ControlActor, limit: int = 20) -> list[dict[str, Any]]:
    """List only the authenticated actor's Runs, newest first, with a hard cap."""
    owner_id = _owner(actor)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ContractError("LIMIT_EXCEEDED", "limit must be an integer in 1..20", "limit")
    runs = await RunMetadata.filter(owner_id=owner_id).order_by("-created_at", "-run_id").limit(limit)
    return [await _run_summary(run) for run in runs]


async def get_run_result(actor: ControlActor, run_id: UUID | str) -> dict[str, Any] | None:
    """Read a persisted result only for its owner and validate the complete P02 DTO."""
    parsed, run = await _owned_run(actor, run_id)
    if run.result_snapshot is None:
        return None
    result = deepcopy(run.result_snapshot)
    try:
        business_validation.validate_run_result(result)
    except ContractError:
        radar_log("Stored PQC RunResult failed P02 validation", level="ERROR", data={"resource_id": str(parsed)})
        raise
    if result["run_id"] != str(parsed) or result["state"] != run.state or result["config"]["dataset_id"] != str(run.dataset_id) or result["config"]["dataset_digest"] != run.dataset_digest:
        radar_log("Stored PQC RunResult disagrees with Run metadata", level="ERROR", data={"resource_id": str(parsed)})
        raise ContractError("RUN_CONTEXT_MISMATCH", "stored RunResult differs from its Run metadata", "run_id")
    return result


async def get_run_items(actor: ControlActor, run_id: UUID | str, page: int, page_size: int) -> dict[str, Any]:
    parsed, _ = await _owned_run(actor, run_id)
    if type(page) is not int or page < 1:
        raise ContractError("LIMIT_EXCEEDED", "page must be a positive integer", "page")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ContractError("LIMIT_EXCEEDED", "page_size must be in 1..100", "page_size")
    query = Acceptance.filter(run_id=parsed).order_by("payment_id")
    total = await query.count()
    rows = await query.offset((page - 1) * page_size).limit(page_size)
    return {"run_id": str(parsed), "page": page, "page_size": page_size, "total": total, "items": [_item_result(row) for row in rows]}


async def get_run_events(actor: ControlActor, run_id: UUID | str, page: int, page_size: int) -> dict[str, Any]:
    parsed, _ = await _owned_run(actor, run_id)
    if type(page) is not int or page < 1:
        raise ContractError("LIMIT_EXCEEDED", "page must be a positive integer", "page")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ContractError("LIMIT_EXCEEDED", "page_size must be in 1..100", "page_size")
    query = RunEventRecord.filter(run_id=parsed).order_by("seq")
    total = await query.count()
    rows = await query.offset((page - 1) * page_size).limit(page_size)
    return {"run_id": str(parsed), "page": page, "page_size": page_size, "total": total, "events": [deepcopy(row.event_snapshot) for row in rows]}


async def record_outcome(run_id: UUID | str, item_result: dict[str, Any]) -> dict[str, Any]:
    """Record a non-acceptance observation without changing a successful item."""
    parsed = _uuid(run_id, "run_id")
    result = deepcopy(item_result)
    business_validation.validate_item_result(result)
    if result["state"] == "ACCEPTED":
        raise ContractError("UNAUTHORIZED", "record_outcome cannot create an acceptance", "state")
    connection = get_db_conn(Acceptance)
    async with in_transaction(connection) as transaction:
        await _run(parsed, using_db=transaction, for_update=True)
        row = await Acceptance.filter(run_id=parsed, payment_id=result["payment_id"]).using_db(transaction).first()
        if row is None:
            raise ContractError("RUN_CONTEXT_MISMATCH", "outcome payment is outside this Run", "payment_id")
        if row.state == "ACCEPTED":
            raise ContractError("CONTENT_CONFLICT", "non-acceptance outcome cannot overwrite ACCEPTED", "payment_id")
        current = _item_result(row)
        if row.state != "PENDING":
            if current == result:
                return current
            raise ContractError("CONTENT_CONFLICT", "a recorded terminal item outcome is immutable", "payment_id")
        changed = await (
            Acceptance
            .filter(run_id=parsed, payment_id=result["payment_id"], state="PENDING")
            .using_db(transaction)
            .update(
                state=result["state"],
                valid=result["valid"],
                reason_code=result["reason_code"],
                payload_digest=result["payload_digest"],
            )
        )
        saved = await Acceptance.filter(run_id=parsed, payment_id=result["payment_id"]).using_db(transaction).first()
        if saved is None:
            raise ContractError("RUN_CONTEXT_MISMATCH", "outcome payment could not be read after persistence", "payment_id")
        if changed != 1:
            if saved.state == "ACCEPTED":
                raise ContractError("CONTENT_CONFLICT", "concurrent acceptance cannot be replaced by a non-acceptance outcome", "payment_id")
            current = _item_result(saved)
            if current == result:
                return current
            raise ContractError("CONTENT_CONFLICT", "concurrent item outcome changed the pending result", "payment_id")
        return _item_result(saved)


async def record_attempt(run_id: UUID | str, attempt: dict[str, Any]) -> dict[str, Any]:
    parsed = _uuid(run_id, "run_id")
    value = deepcopy(attempt)
    business_validation.validate_attempt(value)
    if value["run_id"] != str(parsed):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Attempt belongs to another Run", "run_id")
    if value["state"] != "SENT" or value["duplicate"] or value["ended_at"] is not None or value["reason_code"] is not None or value["http_status"] is not None:
        raise ContractError("INVALID_STATE_TRANSITION", "record_attempt must persist only a pre-response SENT observation", "state")
    connection = get_db_conn(AttemptRecord)
    async with in_transaction(connection) as transaction:
        await _run(parsed, using_db=transaction, for_update=True)
        known = {row.payment_id for row in await Acceptance.filter(run_id=parsed).using_db(transaction)}
        if not set(value["payment_ids"]) <= known:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Attempt contains a payment outside this Run", "payment_ids")
        record = await AttemptRecord.create(
            attempt_id=_uuid(value["attempt_id"], "attempt_id"),
            run_id=parsed,
            packet_id=_uuid(value["packet_id"], "packet_id"),
            request_id=_uuid(value["request_id"], "request_id"),
            state=value["state"],
            duplicate=value["duplicate"],
            payment_ids=value["payment_ids"],
            started_at=_database_timestamp(value["started_at"]),
            ended_at=None if value["ended_at"] is None else _database_timestamp(value["ended_at"]),
            reason_code=value["reason_code"],
            http_status=value["http_status"],
            response_snapshot=None,
            using_db=transaction,
        )
        return _attempt_dto(record)


async def finish_attempt(run_id: UUID | str, attempt_id: UUID | str, final_attempt_dict: dict[str, Any]) -> dict[str, Any]:
    """Finalize one persisted SENT observation exactly once, idempotently."""
    parsed_run = _uuid(run_id, "run_id")
    parsed_attempt = _uuid(attempt_id, "attempt_id")
    value = deepcopy(final_attempt_dict)
    business_validation.validate_attempt(value)
    if value["run_id"] != str(parsed_run) or value["attempt_id"] != str(parsed_attempt):
        raise ContractError("CONTENT_CONFLICT", "final Attempt identity differs from its persisted request", "attempt_id")
    if value["state"] not in {"CONFIRMED", "UNKNOWN", "TRANSPORT_FAILED"}:
        raise ContractError("INVALID_STATE_TRANSITION", "Attempt can only finish as CONFIRMED, UNKNOWN, or TRANSPORT_FAILED", "state")

    connection = get_db_conn(AttemptRecord)
    async with in_transaction(connection) as transaction:
        await _run(parsed_run, using_db=transaction, for_update=True)
        record = await AttemptRecord.filter(attempt_id=parsed_attempt, run_id=parsed_run).using_db(transaction).select_for_update().first()
        if record is None:
            raise ContractError("RUN_NOT_FOUND", "Attempt is unavailable in this Run", "attempt_id")
        current = _attempt_dto(record)
        immutable_fields = ("attempt_id", "run_id", "packet_id", "request_id", "payment_ids")
        if any(value[field] != current[field] for field in immutable_fields) or _timestamp_key(value["started_at"]) != _timestamp_key(record.started_at):
            raise ContractError("CONTENT_CONFLICT", "final Attempt changed an immutable correlation field", "attempt_id")

        if record.state != "SENT":
            if _same_attempt(current, value):
                return current
            raise ContractError("CONTENT_CONFLICT", "Attempt already has a different terminal observation", "state")

        record.state = value["state"]
        record.duplicate = value["duplicate"]
        record.ended_at = _database_timestamp(value["ended_at"])
        record.reason_code = value["reason_code"]
        record.http_status = value["http_status"]
        await record.save(using_db=transaction, update_fields=["state", "duplicate", "ended_at", "reason_code", "http_status"])
        return _attempt_dto(record)


async def _append_event(transaction, run: RunMetadata, event: dict[str, Any]) -> dict[str, Any]:
    value = deepcopy(event)
    provided_run_id = value.get("run_id", str(run.run_id))
    if provided_run_id != str(run.run_id):
        raise ContractError("RUN_CONTEXT_MISMATCH", "event belongs to another Run", "run_id")
    if "seq" in value:
        raise ContractError("UNAUTHORIZED", "event sequence is assigned by the repository", "seq")
    prior = await RunEventRecord.filter(run_id=run.run_id).using_db(transaction).order_by("-seq").first()
    value["run_id"] = str(run.run_id)
    value["seq"] = 1 if prior is None else prior.seq + 1
    business_validation.validate_run_event(value)
    if value["payment_id"] is not None and not await Acceptance.filter(run_id=run.run_id, payment_id=value["payment_id"]).using_db(transaction).exists():
        raise ContractError("RUN_CONTEXT_MISMATCH", "event payment is outside this Run", "payment_id")
    record = await RunEventRecord.create(run=run, seq=value["seq"], event_snapshot=value, using_db=transaction)
    return deepcopy(record.event_snapshot)


async def append_event(run_id: UUID | str, event: dict[str, Any]) -> dict[str, Any]:
    parsed = _uuid(run_id, "run_id")
    connection = get_db_conn(RunEventRecord)
    async with in_transaction(connection) as transaction:
        run = await _run(parsed, using_db=transaction, for_update=True)
        value = deepcopy(event)
        if "run_id" in value and value["run_id"] != str(parsed):
            raise ContractError("RUN_CONTEXT_MISMATCH", "event belongs to another Run", "run_id")
        value["run_id"] = str(parsed)
        return await _append_event(transaction, run, value)


async def set_run_state(run_id: UUID | str, state: str) -> dict[str, Any]:
    """Apply only the frozen P02 transition graph and append its state event."""
    parsed = _uuid(run_id, "run_id")
    connection = get_db_conn(RunMetadata)
    async with in_transaction(connection) as transaction:
        run = await _run(parsed, using_db=transaction, for_update=True)
        business_validation.validate_transition(run.state, state)
        if run.state == state:
            return _run_metadata(run)
        if state in _TERMINAL_STATES:
            rows = await Acceptance.filter(run_id=parsed).using_db(transaction).all()
            counts = _counts(rows)
            if counts["pending"] != 0:
                raise ContractError("RESULT_INCOMPLETE", "terminal Run cannot retain pending workload items", "counts.pending")
            if state == "COMPLETED" and counts["accepted"] != counts["total"]:
                raise ContractError("RESULT_INCOMPLETE", "COMPLETED requires every workload item to be ACCEPTED", "state")
            if state == "COMPLETED_WITH_REJECTIONS" and counts["rejected"] == 0:
                raise ContractError("RESULT_INCOMPLETE", "COMPLETED_WITH_REJECTIONS requires at least one rejected item", "state")
        run.state = state
        await run.save(using_db=transaction, update_fields=["state", "updated_at"])
        await _append_event(
            transaction,
            run,
            {
                "schema_version": "1.0.0",
                "run_id": str(parsed),
                "event_type": "STATE_CHANGED",
                "state": state,
                "elapsed_ms": None,
                "occurred_at": datetime.now(_LOCAL_TZ).isoformat(timespec="seconds"),
                "payment_id": None,
                "packet_id": None,
                "item_result": None,
                "reason_code": None,
            },
        )
        return _run_metadata(run)


__all__ = [
    "accept_verified",
    "append_event",
    "create_run",
    "finish_attempt",
    "get_run",
    "get_run_events",
    "get_run_items",
    "get_run_result",
    "list_runs",
    "record_attempt",
    "record_outcome",
    "register_run_context",
    "set_run_state",
]
