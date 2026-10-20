"""Managed batches: atomic creation, retry identity, and history-preserving deletion."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from tortoise.transactions import in_transaction

from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain import service
from app.business.pqc.domain.models import Dataset, DatasetCreationRequest, ExperimentCase, PaymentItem, RunMetadata
from app.business.pqc.experiments.transactions import retry
from app.utils import get_db_conn, radar_log
from tools.contracts.canonical_encoding import encode_dataset
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate


def digest(value: Any) -> str:
    from app.business.pqc.experiments.matrix import canonical_bytes

    return hashlib.sha256(canonical_bytes(value)).hexdigest()


async def lock_available(actor: ControlActor, dataset_id: str | UUID, transaction) -> Dataset:
    row = await service._owned_dataset(actor, dataset_id, using_db=transaction, for_update=True)
    if row.deleted_at is not None:
        raise ContractError("DATASET_DELETED", "Batch has been removed from new experiments", "dataset_id")
    # SQLite's SELECT FOR UPDATE is a no-op. This write establishes a transaction
    # conflict with deletion/materialization before any new reference is saved.
    if await Dataset.filter(dataset_id=row.dataset_id, deleted_at=None).using_db(transaction).update(state=row.state) != 1:
        raise ContractError("DATASET_DELETED", "Batch was removed concurrently", "dataset_id")
    return row


async def content(row: Dataset, *, transaction=None, freeze: bool = False) -> tuple[list[dict], str]:
    items = await service._items(row.dataset_id, using_db=transaction)
    if not 1 <= len(items) <= 1000:
        raise ContractError("DATASET_CONFLICT", "Batch requires 1..1000 valid records", "dataset_id")
    encoded = encode_dataset(items)
    value = hashlib.sha256(encoded).hexdigest()
    if row.state == "FROZEN":
        if encoded != row.frozen_bytes or value != row.dataset_digest:
            raise ContractError("DATASET_CONFLICT", "Frozen content differs from its saved bytes", "dataset_digest")
    elif row.state == "DRAFT":
        if freeze:
            row.state, row.frozen_bytes, row.dataset_digest = "FROZEN", encoded, value
            await row.save(using_db=transaction, update_fields=["state", "frozen_bytes", "dataset_digest", "updated_at"])
    else:
        raise ContractError("DATASET_CONFLICT", "Unknown batch state")
    return items, value


async def active_references(row: Dataset, *, transaction=None) -> int:
    from app.business.pqc.experiments.projection import TERMINAL_GROUPS, group_projection

    cases = await ExperimentCase.filter(dataset_id=row.dataset_id).using_db(transaction).prefetch_related("group", "run")
    count = 0
    for case in cases:
        group = case.group
        all_cases = await ExperimentCase.filter(group_id=group.experiment_id).using_db(transaction).prefetch_related("run")
        if group_projection(group, all_cases)["status"] in TERMINAL_GROUPS:
            continue
        run = case.run if case.run_id else None
        if case.phase in {"PLANNED", "MATERIALIZED", "BLOCKED"} and run is None:
            count += 1
        elif run and run.state in {"QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING", "RECOVERY_REQUIRED"}:
            count += 1
    linked = [case.run_id for case in cases if case.run_id]
    standalone = RunMetadata.filter(dataset_id=row.dataset_id, state__in=["QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"]).using_db(transaction)
    if linked:
        standalone = standalone.exclude(run_id__in=linked)
    return count + await standalone.count()


async def summary(row: Dataset, *, transaction=None) -> dict:
    return dict(
        control_contract_version="1.1.0",
        dataset_id=str(row.dataset_id),
        display_name=row.display_name or f"模拟批次 · {str(row.dataset_id)[:8]}",
        state=row.state,
        item_count=await PaymentItem.filter(dataset_id=row.dataset_id).using_db(transaction).count(),
        seed=row.seed,
        generator_version=row.generator_version,
        dataset_digest=row.dataset_digest,
        created_at=service._timestamp(row.created_at),
        deleted_at=None if row.deleted_at is None else service._timestamp(row.deleted_at),
        run_count=await RunMetadata.filter(dataset_id=row.dataset_id).using_db(transaction).count(),
        active_reference_count=await active_references(row, transaction=transaction),
        needs_freeze=row.state == "DRAFT",
    )


async def create_managed_datasets(actor: ControlActor, request: dict, *, random_bits=None) -> dict:
    request = dict(request)
    if isinstance(request.get("name_prefix"), str):
        request["name_prefix"] = request["name_prefix"].strip()
    validate("managed_dataset_create_request", request)
    owner = service._actor_id(actor)
    counts = sorted(set(request["counts"]))
    name = request.get("name_prefix", "").strip()
    request_hash = digest(dict(counts=counts, name_prefix=name, control_contract_version="1.1.0"))
    key = UUID(request["client_request_id"])
    random_bits = secrets.randbits if random_bits is None else random_bits

    async def operation():
        async with in_transaction(get_db_conn(Dataset)) as transaction:
            prior = await DatasetCreationRequest.filter(owner_id=owner, client_request_id=key).using_db(transaction).first()
            if prior:
                if prior.request_hash != request_hash:
                    raise ContractError("IDEMPOTENCY_CONFLICT", "Retry key already belongs to different batch settings")
                rows = [await service._owned_dataset(actor, uid, using_db=transaction) for uid in prior.dataset_ids]
            else:
                saved = await DatasetCreationRequest.create(owner_id=owner, client_request_id=key, request_hash=request_hash, dataset_ids=[], using_db=transaction)
                rows = []
                for count in counts:
                    seed = random_bits(32)
                    items = service.generate_items(count, seed)
                    encoded = encode_dataset(items)
                    row = await Dataset.create(
                        owner_id=owner,
                        seed=seed,
                        state="FROZEN",
                        generator_version=service.GENERATOR_VERSION,
                        frozen_bytes=encoded,
                        dataset_digest=hashlib.sha256(encoded).hexdigest(),
                        using_db=transaction,
                    )
                    row.display_name = f"{name or ('模拟批次 ' + datetime.now().strftime('%Y-%m-%d %H:%M'))} · {count}笔 · {str(row.dataset_id)[:8]}"
                    await row.save(using_db=transaction, update_fields=["display_name"])
                    await PaymentItem.bulk_create([PaymentItem(dataset=row, **item) for item in items], using_db=transaction)
                    rows.append(row)
                saved.dataset_ids = [str(row.dataset_id) for row in rows]
                await saved.save(using_db=transaction, update_fields=["dataset_ids"])
            return dict(control_contract_version="1.1.0", datasets=[await summary(row, transaction=transaction) for row in rows])

    return await retry(operation)


async def list_datasets(actor: ControlActor, page: int, page_size: int) -> dict:
    query = Dataset.filter(owner_id=service._actor_id(actor), deleted_at=None).order_by("-created_at", "-dataset_id")
    return dict(page=page, page_size=page_size, total=await query.count(), items=[await summary(row) for row in await query.offset((page - 1) * page_size).limit(page_size)])


async def get_summary(actor: ControlActor, dataset_id: str | UUID) -> dict:
    return await summary(await service._owned_dataset(actor, dataset_id))


async def delete_dataset(actor: ControlActor, dataset_id: str | UUID) -> dict:
    async def operation():
        async with in_transaction(get_db_conn(Dataset)) as transaction:
            row = await service._owned_dataset(actor, dataset_id, using_db=transaction, for_update=True)
            if row.deleted_at is None:
                await lock_available(actor, dataset_id, transaction)
                if await active_references(row, transaction=transaction):
                    raise ContractError("DATASET_IN_USE", "Cancel or finish active experiment combinations before deletion")
                row.deleted_at = datetime.now(timezone.utc)
                await row.save(using_db=transaction, update_fields=["deleted_at", "updated_at"])
            return dict(dataset_id=str(row.dataset_id), deleted_at=service._timestamp(row.deleted_at))

    result = await retry(operation)
    radar_log("PQC batch removed from new experiments", data={"dataset_id": str(dataset_id)})
    return result
