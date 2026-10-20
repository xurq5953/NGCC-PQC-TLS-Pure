"""P06 authenticated control routes; bank verification remains a separate plane."""

from __future__ import annotations

from collections.abc import Awaitable
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import ConfigDict, Field, StrictInt

from app.utils import DependAuth, Fail, SchemaBase, Success, to_camel_case
from tools.contracts.errors import ContractError

from ..domain import management, service
from ..experiments.schemas import ManagedDatasetRequest
from . import repository
from .interfaces import ControlActor

router = APIRouter(tags=["PQC simulated instructions"])


@router.post("/datasets", name="pqc.dataset.create")
async def create_datasets(body: ManagedDatasetRequest, user=DependAuth):
    return await control_response(management.create_managed_datasets(actor_from_user(user), body.model_dump()))


@router.get("/datasets", name="pqc.dataset.list")
async def list_datasets(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=DependAuth):
    return await control_response(management.list_datasets(actor_from_user(user), page, page_size))


@router.get("/datasets/{dataset_id}/summary", name="pqc.dataset.summary")
async def dataset_summary(dataset_id: UUID, user=DependAuth):
    return await control_response(management.get_summary(actor_from_user(user), dataset_id))


@router.delete("/datasets/{dataset_id}", name="pqc.dataset.delete")
async def delete_dataset(dataset_id: UUID, user=DependAuth):
    return await control_response(management.delete_dataset(actor_from_user(user), dataset_id))


class GenerateRequest(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)
    n: StrictInt = Field(ge=1, le=1000)
    seed: StrictInt = Field(ge=0, le=0xFFFFFFFF)


def actor_from_user(user) -> ControlActor:
    # User comes exclusively from framework DependAuth, never the request body.
    if user is None or getattr(user, "id", None) is None:
        raise ContractError("UNAUTHORIZED", "Authenticated control user is required")
    return ControlActor(str(user.id), True)


def control_keys(value):
    if isinstance(value, dict):
        return {to_camel_case(key): control_keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [control_keys(item) for item in value]
    return value


async def control_response(operation: Awaitable):
    try:
        return Success(data=control_keys(await operation))
    except ContractError as error:
        return Fail(code="4400", msg=str(error), data=control_keys(error.as_dict()))


@router.post("/datasets/generate", name="pqc.dataset.generate")
async def generate(body: GenerateRequest, user=DependAuth):
    return await control_response(service.generate(actor_from_user(user), body.n, body.seed))


@router.post("/datasets/{dataset_id}/freeze", name="pqc.dataset.freeze")
async def freeze(dataset_id: UUID, user=DependAuth):
    return await control_response(service.freeze_dataset(actor_from_user(user), dataset_id))


@router.get("/datasets/{dataset_id}", name="pqc.dataset.get")
async def dataset(dataset_id: UUID, user=DependAuth):
    return await control_response(service.get_dataset(actor_from_user(user), dataset_id))


@router.get("/datasets/{dataset_id}/items", name="pqc.dataset.items")
async def dataset_items(dataset_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), user=DependAuth):
    return await control_response(service.get_dataset_items(actor_from_user(user), dataset_id, page, page_size))


@router.get("/runs/{run_id}/items", name="pqc.run.items")
async def run_items(run_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), user=DependAuth):
    return await control_response(repository.get_run_items(actor_from_user(user), run_id, page, page_size))


@router.get("/runs", name="pqc.run.list")
async def runs(limit: int = Query(20, ge=1, le=20), user=DependAuth):
    return await control_response(repository.list_runs(actor_from_user(user), limit))


@router.get("/runs/{run_id}", name="pqc.run.get")
async def run_detail(run_id: UUID, user=DependAuth):
    return await control_response(repository.get_run(actor_from_user(user), run_id))


@router.get("/runs/{run_id}/result", name="pqc.run.result")
async def run_result(run_id: UUID, user=DependAuth):
    return await control_response(repository.get_run_result(actor_from_user(user), run_id))


@router.get("/runs/{run_id}/events", name="pqc.run.events")
async def run_events(run_id: UUID, after_seq: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=200), user=DependAuth):
    # Authorization happens in the repository before the model query.
    actor = actor_from_user(user)

    async def query():
        await repository.get_run(actor, run_id)
        from ..domain.models import RunEventRecord

        rows = await RunEventRecord.filter(run_id=run_id, seq__gt=after_seq).order_by("seq").limit(limit)
        return [row.event_snapshot for row in rows]

    return await control_response(query())
