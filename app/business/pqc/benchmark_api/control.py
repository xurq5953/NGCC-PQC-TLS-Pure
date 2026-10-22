"""bench-1 controls use the original login, permission checks, and owner source."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import ConfigDict, Field, StrictInt

from app.business.pqc.control_support import actor_from_user
from app.business.pqc.control_support import control_response as wrapped_response
from app.utils import DependAuth, DependPermission, SchemaBase
from benchmark import menu
from benchmark.store import Store

from . import service

router = APIRouter(prefix="/api/pqc/v1/bench", dependencies=[DependPermission], tags=["PQC benchmark"])


async def control_response(work: Awaitable[Any]) -> Any:
    async def converted() -> Any:
        return service.public_view(await work)

    return await wrapped_response(converted())


class StrictBody(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)


class DatasetSource(StrictBody):
    source: Literal["auto", "existing"] = "auto"
    dataset_id: UUID | None = None


class DraftBody(StrictBody):
    spec_version: Literal["bench-3"] = "bench-3"
    tls_mode: Literal["pure_pqc", "hybrid"]
    tls_backend_id: str = Field(default="oqs-reference", min_length=1, max_length=64)
    security_level: StrictInt = Field(default=0, ge=0, le=5)
    classical_group: Literal["x25519", "p256", "p384"] | None = None
    dataset: DatasetSource
    key_establishment_ids: list[str] = Field(min_length=1, max_length=200)
    tls_authentication_ids: list[str] = Field(min_length=1, max_length=200)
    network_profile_ids: list[str] = Field(min_length=1, max_length=3)
    repetitions: StrictInt = Field(default=5, ge=1, le=100)


class SubmitBody(StrictBody):
    client_request_id: UUID
    draft: DraftBody


class CreateDatasetBody(StrictBody):
    source: Literal["auto", "encoded"] = "auto"
    name: str = Field(default="", max_length=64)
    items: list[str] | None = Field(default=None, min_length=100, max_length=100)
    application_metadata: dict | None = None


@router.get("/options", name="pqc.bench.options")
async def options(user=DependAuth):
    actor_from_user(user).require_authenticated()
    return await control_response(asyncio.to_thread(menu.options))


@router.get("/datasets", name="pqc.bench.dataset.list")
async def datasets(page: int = Query(1, ge=1), q: str = Query("", max_length=64), user=DependAuth):
    return await control_response(asyncio.to_thread(Store().list_datasets, actor_from_user(user).user_id, page, q))


@router.post("/datasets", name="pqc.bench.dataset.create")
async def create_dataset(body: CreateDatasetBody, user=DependAuth):
    return await control_response(asyncio.to_thread(service.create_dataset, actor_from_user(user).user_id, body.source, body.name, body.items, body.application_metadata))


@router.get("/datasets/{dataset_id}", name="pqc.bench.dataset.get")
async def dataset_detail(dataset_id: UUID, page: int = Query(1, ge=1, le=5), user=DependAuth):
    return await control_response(asyncio.to_thread(service.dataset_detail, actor_from_user(user).user_id, str(dataset_id), page))


@router.delete("/datasets/{dataset_id}", name="pqc.bench.dataset.delete")
async def delete_dataset(dataset_id: UUID, user=DependAuth):
    return await control_response(asyncio.to_thread(Store().delete_dataset, actor_from_user(user).user_id, str(dataset_id)))


@router.post("/preview", name="pqc.bench.preview")
async def preview(body: DraftBody, user=DependAuth):
    return await control_response(asyncio.to_thread(service.preview, actor_from_user(user).user_id, body.model_dump(mode="json")))


@router.post("/experiments", name="pqc.bench.create")
async def create(body: SubmitBody, user=DependAuth):
    return await control_response(asyncio.to_thread(service.create, actor_from_user(user).user_id, str(body.client_request_id), body.draft.model_dump(mode="json")))


@router.get("/experiments", name="pqc.bench.list")
async def groups(page: int = Query(1, ge=1), user=DependAuth):
    return await control_response(asyncio.to_thread(service.list_groups, actor_from_user(user).user_id, page))


@router.get("/experiments/{group_id}", name="pqc.bench.get")
async def detail(group_id: UUID, representation: Literal["detail", "csv", "json"] = "detail", baseline_case_id: UUID | None = None, user=DependAuth):
    if representation != "detail":
        return await control_response(asyncio.to_thread(service.export_group, actor_from_user(user).user_id, str(group_id), representation))
    return await control_response(asyncio.to_thread(service.group_detail, actor_from_user(user).user_id, str(group_id), str(baseline_case_id) if baseline_case_id else None))


@router.get("/experiments/{group_id}/samples", name="pqc.bench.samples")
async def samples(group_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), case_id: UUID | None = None, user=DependAuth):
    return await control_response(asyncio.to_thread(service.list_samples, actor_from_user(user).user_id, str(group_id), page, page_size, str(case_id) if case_id else None))


@router.post("/experiments/{group_id}/cancel", name="pqc.bench.cancel")
async def cancel(group_id: UUID, user=DependAuth):
    return await control_response(asyncio.to_thread(Store().request_cancel, actor_from_user(user).user_id, str(group_id)))
