"""Deterministic synthetic Dataset services for the P06 control plane."""

from __future__ import annotations

import hashlib
import random
from copy import deepcopy
from datetime import datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from tortoise.transactions import in_transaction

from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain.models import Dataset, PaymentItem
from app.utils import get_db_conn, radar_log
from tools.contracts import canonical_encoding
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

GENERATOR_VERSION = "pqc-fixture-v1"
FIXTURE_PAYER_ID = "enterprise-test"
_MAX_TOTAL_FEN = 10**15
_LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def _actor_id(actor: ControlActor) -> str:
    if not isinstance(actor, ControlActor):
        radar_log("PQC Dataset access denied: missing actor", level="WARNING")
        raise ContractError("UNAUTHORIZED", "authenticated control actor is required")
    try:
        return actor.require_authenticated()
    except ContractError:
        # Do not include request tokens or internal user identifiers in logs.
        radar_log("PQC Dataset access denied: unauthenticated actor", level="WARNING")
        raise


def _dataset_uuid(value: UUID | str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise ContractError("INVALID_ID", "dataset_id must be a UUID", "dataset_id") from error


def _timestamp(value: datetime) -> str:
    aware = value.replace(tzinfo=_LOCAL_TZ) if value.tzinfo is None else value
    return aware.isoformat(timespec="seconds")


def _payment(row: PaymentItem) -> dict[str, Any]:
    result = {
        "payment_id": row.payment_id,
        "payer_id": row.payer_id,
        "payee_id": row.payee_id,
        "amount_fen": row.amount_fen,
        "currency": row.currency,
        "purpose": row.purpose,
    }
    canonical_encoding.validate_payment(result)
    return result


async def _items(dataset_id: UUID, *, using_db=None) -> list[dict[str, Any]]:
    query = PaymentItem.filter(dataset_id=dataset_id).order_by("payment_id")
    if using_db is not None:
        query = query.using_db(using_db)
    rows = await query
    return [_payment(row) for row in rows]


def _dataset_dto(dataset: Dataset, items: list[dict[str, Any]]) -> dict[str, Any]:
    value = {
        "schema_version": "1.0.0",
        "dataset_id": str(dataset.dataset_id),
        "state": dataset.state,
        "generator_version": dataset.generator_version,
        "seed": dataset.seed,
        "currency": dataset.currency,
        "items": items,
        "dataset_digest": dataset.dataset_digest,
        "created_at": _timestamp(dataset.created_at),
    }
    validate("dataset", value)
    return value


async def _owned_dataset(actor: ControlActor, dataset_id: UUID | str, *, using_db=None, for_update: bool = False) -> Dataset:
    owner_id = _actor_id(actor)
    parsed_id = _dataset_uuid(dataset_id)
    query = Dataset.filter(dataset_id=parsed_id, owner_id=owner_id)
    if using_db is not None:
        query = query.using_db(using_db)
    if for_update:
        query = query.select_for_update()
    dataset = await query.first()
    if dataset is None:
        radar_log("PQC Dataset access denied", level="WARNING", data={"resource_id": str(parsed_id)})
        raise ContractError("NOT_DECLARED", "dataset is unavailable to this actor", "dataset_id")
    return dataset


def _validate_generated_items(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list) or not 1 <= len(items) <= 1000:
        raise ContractError("LIMIT_EXCEEDED", "Dataset must contain 1..1000 payments", "items")
    canonical = canonical_encoding.sorted_payments(deepcopy(items))
    if sum(item["amount_fen"] for item in canonical) > _MAX_TOTAL_FEN:
        raise ContractError("LIMIT_EXCEEDED", "Dataset total exceeds the fen bound", "items")
    if any(item["payer_id"] != FIXTURE_PAYER_ID for item in canonical):
        raise ContractError("SCHEMA_INVALID", "generated payer must use the synthetic fixture identity", "payer_id")
    return canonical


def generate_items(n: int, seed: int) -> list[dict[str, Any]]:
    """The single deterministic business generator, independent of cryptographic RNG."""
    if type(n) is not int or not 1 <= n <= 1000:
        raise ContractError("LIMIT_EXCEEDED", "n must be an integer in 1..1000", "n")
    if type(seed) is not int or not 0 <= seed <= 0xFFFFFFFF:
        raise ContractError("LIMIT_EXCEEDED", "seed must be an unsigned 32-bit business seed", "seed")

    generator = random.Random(seed)
    proposed = [
        {
            "payment_id": f"payment-{index:06d}",
            "payer_id": FIXTURE_PAYER_ID,
            "payee_id": f"recipient-{index:06d}",
            "amount_fen": generator.randrange(1, 1_000_000_001),
            "currency": "CNY",
            "purpose": f"测试付款用途 {generator.randrange(1_000_000):06d}",
        }
        for index in range(1, n + 1)
    ]
    return _validate_generated_items(proposed)


async def generate(actor: ControlActor, n: int, seed: int) -> dict[str, Any]:
    """Compatibility entry: create an explicit-seed DRAFT."""
    owner_id = _actor_id(actor)
    items = generate_items(n, seed)

    connection = get_db_conn(Dataset)
    async with in_transaction(connection) as transaction:
        dataset = await Dataset.create(
            owner_id=owner_id,
            state="DRAFT",
            generator_version=GENERATOR_VERSION,
            seed=seed,
            currency="CNY",
            dataset_digest=None,
            frozen_bytes=None,
            using_db=transaction,
        )
        await PaymentItem.bulk_create(
            [
                PaymentItem(
                    dataset=dataset,
                    payment_id=item["payment_id"],
                    payer_id=item["payer_id"],
                    payee_id=item["payee_id"],
                    amount_fen=item["amount_fen"],
                    currency=item["currency"],
                    purpose=item["purpose"],
                )
                for item in items
            ],
            using_db=transaction,
        )
        return _dataset_dto(dataset, items)


async def freeze_dataset(actor: ControlActor, dataset_id: UUID | str) -> dict[str, Any]:
    """Atomically persist the canonical B05 bytes and mark a Dataset immutable."""
    connection = get_db_conn(Dataset)
    async with in_transaction(connection) as transaction:
        dataset = await _owned_dataset(actor, dataset_id, using_db=transaction, for_update=True)
        items = await _items(dataset.dataset_id, using_db=transaction)
        encoded = canonical_encoding.encode_dataset(items)
        digest = hashlib.sha256(encoded).hexdigest()
        if dataset.state == "FROZEN":
            if dataset.frozen_bytes != encoded or dataset.dataset_digest != digest:
                raise ContractError("DATASET_CONFLICT", "frozen Dataset storage no longer matches its canonical bytes")
            return _dataset_dto(dataset, items)
        if dataset.state != "DRAFT":
            raise ContractError("DATASET_CONFLICT", "only a DRAFT Dataset can be frozen", "state")
        dataset.state = "FROZEN"
        dataset.dataset_digest = digest
        dataset.frozen_bytes = encoded
        await dataset.save(using_db=transaction, update_fields=["state", "dataset_digest", "frozen_bytes", "updated_at"])
        return _dataset_dto(dataset, items)


async def replace_items(actor: ControlActor, dataset_id: UUID | str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Replace content only while the owner Dataset is still DRAFT."""
    canonical = _validate_generated_items(items)
    connection = get_db_conn(Dataset)
    async with in_transaction(connection) as transaction:
        dataset = await _owned_dataset(actor, dataset_id, using_db=transaction, for_update=True)
        if dataset.state != "DRAFT":
            raise ContractError("DATASET_CONFLICT", "frozen Dataset content is immutable", "state")
        await PaymentItem.filter(dataset_id=dataset.dataset_id).using_db(transaction).delete()
        await PaymentItem.bulk_create(
            [
                PaymentItem(
                    dataset=dataset,
                    payment_id=item["payment_id"],
                    payer_id=item["payer_id"],
                    payee_id=item["payee_id"],
                    amount_fen=item["amount_fen"],
                    currency=item["currency"],
                    purpose=item["purpose"],
                )
                for item in canonical
            ],
            using_db=transaction,
        )
        return _dataset_dto(dataset, canonical)


async def clone_dataset(actor: ControlActor, dataset_id: UUID | str) -> dict[str, Any]:
    """Create an independently editable DRAFT with the same payment workload."""
    owner_id = _actor_id(actor)
    connection = get_db_conn(Dataset)
    async with in_transaction(connection) as transaction:
        source = await _owned_dataset(actor, dataset_id, using_db=transaction, for_update=True)
        items = await _items(source.dataset_id, using_db=transaction)
        if source.state == "FROZEN":
            source_bytes = canonical_encoding.encode_dataset(items)
            if source.frozen_bytes != source_bytes or source.dataset_digest != hashlib.sha256(source_bytes).hexdigest():
                raise ContractError("DATASET_CONFLICT", "source Dataset no longer matches its frozen content")
        elif source.state != "DRAFT":
            raise ContractError("DATASET_CONFLICT", "source Dataset state is invalid", "state")
        clone = await Dataset.create(
            owner_id=owner_id,
            state="DRAFT",
            generator_version=source.generator_version,
            seed=source.seed,
            currency=source.currency,
            dataset_digest=None,
            frozen_bytes=None,
            using_db=transaction,
        )
        await PaymentItem.bulk_create(
            [
                PaymentItem(
                    dataset=clone,
                    payment_id=item["payment_id"],
                    payer_id=item["payer_id"],
                    payee_id=item["payee_id"],
                    amount_fen=item["amount_fen"],
                    currency=item["currency"],
                    purpose=item["purpose"],
                )
                for item in items
            ],
            using_db=transaction,
        )
        return _dataset_dto(clone, items)


async def get_dataset(actor: ControlActor, dataset_id: UUID | str) -> dict[str, Any]:
    dataset = await _owned_dataset(actor, dataset_id)
    items = await _items(dataset.dataset_id)
    if dataset.state == "FROZEN":
        encoded = canonical_encoding.encode_dataset(items)
        if dataset.frozen_bytes != encoded or dataset.dataset_digest != hashlib.sha256(encoded).hexdigest():
            raise ContractError("DATASET_CONFLICT", "frozen Dataset storage no longer matches its canonical bytes")
    return _dataset_dto(dataset, items)


async def get_dataset_items(actor: ControlActor, dataset_id: UUID | str, page: int, page_size: int) -> dict[str, Any]:
    dataset = await _owned_dataset(actor, dataset_id)
    if type(page) is not int or page < 1:
        raise ContractError("LIMIT_EXCEEDED", "page must be a positive integer", "page")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ContractError("LIMIT_EXCEEDED", "page_size must be in 1..100", "page_size")
    if dataset.state == "FROZEN":
        items = await _items(dataset.dataset_id)
        encoded = canonical_encoding.encode_dataset(items)
        digest = hashlib.sha256(encoded).hexdigest()
        if encoded != dataset.frozen_bytes or digest != dataset.dataset_digest:
            raise ContractError("DATASET_CONFLICT", "stored Dataset items differ from its frozen B05 bytes", "dataset_digest")
        offset = (page - 1) * page_size
        return {"page": page, "page_size": page_size, "total": len(items), "items": items[offset : offset + page_size]}
    query = PaymentItem.filter(dataset_id=dataset.dataset_id).order_by("payment_id")
    total = await query.count()
    rows = await query.offset((page - 1) * page_size).limit(page_size)
    return {"page": page, "page_size": page_size, "total": total, "items": [_payment(row) for row in rows]}
