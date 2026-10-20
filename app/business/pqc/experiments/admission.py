"""A shared DB admission lock serializes Group publication against normal stop."""

from __future__ import annotations

from tortoise.transactions import in_transaction

from app.business.pqc.domain.models import ExperimentAdmission
from app.utils import get_db_conn
from tools.contracts.errors import ContractError

from .transactions import retry


async def locked(transaction) -> ExperimentAdmission:
    await ExperimentAdmission.get_or_create(control_id="serial-experiments", defaults={"accepting": True}, using_db=transaction)
    row = await ExperimentAdmission.filter(control_id="serial-experiments").using_db(transaction).select_for_update().get()
    await ExperimentAdmission.filter(control_id=row.control_id).using_db(transaction).update(accepting=row.accepting)
    return row


async def require_open(transaction) -> None:
    row = await locked(transaction)
    if not row.accepting:
        raise ContractError("INVALID_STATE_TRANSITION", "Experiment service is stopping; new submissions are closed")


async def set_accepting(value: bool) -> None:
    async def operation() -> None:
        async with in_transaction(get_db_conn(ExperimentAdmission)) as transaction:
            row = await locked(transaction)
            row.accepting = value
            await row.save(using_db=transaction, update_fields=["accepting"])

    await retry(operation)
