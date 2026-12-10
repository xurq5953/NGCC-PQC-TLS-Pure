"""Benchmark controls accept accounts and browser-scoped guests."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Coroutine
from hashlib import sha224
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from pydantic import ConfigDict, Field, StrictInt
from starlette.responses import Response

from app.business.pqc.control_support import actor_from_user, control_keys
from app.business.pqc.control_support import control_response as wrapped_response
from app.utils import DependAuth, DependPermission, Fail, SchemaBase
from benchmark import menu, uploads, workloads
from benchmark.store import Store
from benchmark.types import BENCHMARK_VERSION, ExperimentVersion, SamplingPolicy

from . import service


class UploadRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def bounded(request: Request) -> Response:
            if request.url.path.startswith("/api/pqc/v1/bench/dataset-uploads"):
                chunks, size = [], 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 512 * 1024:
                        from tools.contracts.errors import ContractError

                        error = ContractError("LIMIT_EXCEEDED", "Upload request exceeds 512 KiB")
                        return Fail(code="4400", msg=str(error), data=control_keys(error.as_dict()))
                    chunks.append(chunk)
                request._body = b"".join(chunks)
            return await handler(request)

        return bounded


router = APIRouter(prefix="/api/pqc/v1/bench", tags=["PQC benchmark"], route_class=UploadRoute)

_bearer = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/swagger-login", auto_error=False)
_guest_token = APIKeyHeader(name="X-Benchmark-Guest-Token", auto_error=False)
_authenticate_account = DependAuth.dependency
_check_account_permission = DependPermission.dependency
assert _authenticate_account is not None and _check_account_permission is not None


async def benchmark_owner(
    request: Request,
    token: Annotated[str | None, Depends(_bearer)],
    guest_token: Annotated[str | None, Depends(_guest_token)],
) -> str:
    if "authorization" not in request.headers and guest_token and re.fullmatch(r"[0-9a-f]{64}", guest_token):
        # The guest credential stays out of experiment files and cannot identify an account.
        return "guest_" + sha224(bytes.fromhex(guest_token)).hexdigest()

    user = await _authenticate_account(request, token)
    await _check_account_permission(request, user)
    return actor_from_user(user).user_id


BenchmarkOwner = Annotated[str, Depends(benchmark_owner)]


async def control_response(work: Awaitable[Any]) -> Response:
    async def converted() -> Any:
        return service.public_view(await work)

    return await wrapped_response(converted())


class StrictBody(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)


class DatasetSource(StrictBody):
    source: Literal["auto", "existing"] = "auto"
    dataset_id: UUID | None = None


class WorkloadBody(StrictBody):
    item_bytes: StrictInt
    request_count: StrictInt
    items_per_request: StrictInt
    connection_policy: Literal["fresh", "single_keepalive", "fixed_keepalive_pool"]
    pool_size: StrictInt


class DraftBody(StrictBody):
    spec_version: ExperimentVersion = BENCHMARK_VERSION
    sampling_policy: SamplingPolicy
    workload: WorkloadBody | None = None
    tls_mode: Literal["pure_pqc", "hybrid"]
    tls_backend_id: str = Field(default="oqs-reference", min_length=1, max_length=64)
    security_level: StrictInt = Field(default=0, ge=0, le=5)
    classical_group: Literal["x25519", "p256", "p384"] | None = None
    dataset: DatasetSource
    key_establishment_ids: list[str] = Field(min_length=1, max_length=1000)
    tls_authentication_ids: list[str] = Field(min_length=1, max_length=1000)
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


class UploadBody(StrictBody):
    client_request_id: UUID
    workload: WorkloadBody
    name: str = Field(default="", max_length=64)


class ChunkBody(StrictBody):
    items: list[Annotated[str, Field(max_length=4096)]] = Field(min_length=1, max_length=100)


class CommitBody(StrictBody):
    dataset_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def draft_value(body: DraftBody) -> dict:
    value = body.model_dump(mode="json")
    if body.workload is None:
        value.pop("workload")
    return value


@router.get("/options", name="pqc.bench.options")
async def options(_owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(menu.options))


@router.get("/datasets", name="pqc.bench.dataset.list")
async def datasets(owner: BenchmarkOwner, page: int = Query(1, ge=1), q: str = Query("", max_length=64)) -> Response:
    return await control_response(asyncio.to_thread(Store().list_datasets, owner, page, q))


@router.post("/datasets", name="pqc.bench.dataset.create")
async def create_dataset(body: CreateDatasetBody, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(service.create_dataset, owner, body.source, body.name, body.items, body.application_metadata))


@router.get("/datasets/{dataset_id}", name="pqc.bench.dataset.get")
async def dataset_detail(dataset_id: UUID, owner: BenchmarkOwner, page: int = Query(1, ge=1, le=100)) -> Response:
    return await control_response(asyncio.to_thread(service.dataset_detail, owner, str(dataset_id), page))


@router.delete("/datasets/{dataset_id}", name="pqc.bench.dataset.delete")
async def delete_dataset(dataset_id: UUID, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(Store().delete_dataset, owner, str(dataset_id)))


@router.post("/dataset-uploads", name="pqc.bench.upload.create")
async def begin_upload(body: UploadBody, owner: BenchmarkOwner) -> Response:
    async def begin() -> dict:
        profile = workloads.parse(body.workload.model_dump())
        return await asyncio.to_thread(uploads.begin, Store(), owner, str(body.client_request_id), profile, body.name)

    return await control_response(begin())


@router.put("/dataset-uploads/{upload_id}/chunks/{index}", name="pqc.bench.upload.chunk")
async def upload_chunk(upload_id: UUID, index: int, body: ChunkBody, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(uploads.chunk, Store(), owner, str(upload_id), index, body.items))


@router.post("/dataset-uploads/{upload_id}/commit", name="pqc.bench.upload.commit")
async def commit_upload(upload_id: UUID, body: CommitBody, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(uploads.commit, Store(), owner, str(upload_id), body.dataset_digest))


@router.post("/preview", name="pqc.bench.preview")
async def preview(body: DraftBody, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(service.preview, owner, draft_value(body)))


@router.post("/experiments", name="pqc.bench.create")
async def create(body: SubmitBody, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(service.create, owner, str(body.client_request_id), draft_value(body.draft)))


@router.get("/experiments", name="pqc.bench.list")
async def groups(owner: BenchmarkOwner, page: int = Query(1, ge=1)) -> Response:
    return await control_response(asyncio.to_thread(service.list_groups, owner, page))


@router.get("/experiments/{group_id}", name="pqc.bench.get")
async def detail(group_id: UUID, owner: BenchmarkOwner, representation: Literal["detail", "csv", "json"] = "detail", baseline_case_id: UUID | None = None) -> Response:
    if representation != "detail":
        return await control_response(asyncio.to_thread(service.export_group, owner, str(group_id), representation))
    return await control_response(asyncio.to_thread(service.group_detail, owner, str(group_id), str(baseline_case_id) if baseline_case_id else None))


@router.get("/experiments/{group_id}/samples", name="pqc.bench.samples")
async def samples(group_id: UUID, owner: BenchmarkOwner, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), case_id: UUID | None = None) -> Response:
    return await control_response(asyncio.to_thread(service.list_samples, owner, str(group_id), page, page_size, str(case_id) if case_id else None))


@router.post("/experiments/{group_id}/cancel", name="pqc.bench.cancel")
async def cancel(group_id: UUID, owner: BenchmarkOwner) -> Response:
    return await control_response(asyncio.to_thread(Store().request_cancel, owner, str(group_id)))
