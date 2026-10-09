"""P07 authenticated control routes; Run execution happens in a separate worker."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import ConfigDict, Field, StrictInt

from app.business.pqc.business import repository as business
from app.business.pqc.business.control import actor_from_user, control_response
from app.utils import DependAuth, DependPermission, SchemaBase, radar_log
from tools.contracts.errors import ContractError

from . import repository, service
from . import runtime_files as files

router = APIRouter(prefix="/api/v1/business/pqc/v1", dependencies=[DependPermission], tags=["PQC execution"])


class AlgorithmRequest(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)
    algorithm_id: str
    parameter_set_id: str
    implementation_id: str


class CreateRequest(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)
    dataset_id: UUID
    algorithm: AlgorithmRequest
    tls_profile_id: str
    packet_size: StrictInt = Field(default=100, ge=1, le=100)
    fault_plan: Literal["first-amount-plus-one"] | None = None


@router.get("/capabilities", name="pqc.capability.list")
async def capabilities(user=DependAuth):
    async def operation():
        actor_from_user(user).require_authenticated()
        return service.capabilities()

    return await control_response(operation())


@router.post("/runs", name="pqc.run.create")
async def create_run(body: CreateRequest, user=DependAuth):
    return await control_response(
        service.create(actor_from_user(user), str(body.dataset_id), body.algorithm.model_dump(), body.tls_profile_id, packet_size=body.packet_size, fault_plan=body.fault_plan)
    )


@router.post("/runs/{run_id}/cancel", name="pqc.run.cancel")
async def cancel_run(run_id: UUID, user=DependAuth):
    actor = actor_from_user(user)

    async def operation():
        if await repository.request_cancel(actor, str(run_id)):
            try:
                files.request_cancel(str(run_id))
            except (ContractError, OSError):
                radar_log("PQC cancellation projection unavailable", level="WARNING", data={"resource_id": str(run_id)})
        return await business.get_run(actor, run_id)

    return await control_response(operation())
