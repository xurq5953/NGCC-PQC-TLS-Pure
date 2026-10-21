"""Owner-scoped routes, mounted by BusinessModule with DependPermission."""

from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import APIRouter, Query

from app.business.pqc.business.control import actor_from_user, control_response
from app.business.pqc.control_support import legacy_read_only
from app.utils import DependAuth

from . import catalog, service
from .schemas import ExperimentCreateRequest, SelectionRequest

router = APIRouter(tags=["PQC experiments"])


@router.get("/experiment-options", name="pqc.experiment.options")
async def options(user=DependAuth):
    actor_from_user(user).require_authenticated()
    return await control_response(asyncio.to_thread(catalog.options))


@router.post("/experiments/preview", name="pqc.experiment.preview")
async def preview(body: SelectionRequest, user=DependAuth):
    return await control_response(service.preview(actor_from_user(user), body.model_dump()))


@router.post("/experiments", name="pqc.experiment.create")
async def create(body: ExperimentCreateRequest, user=DependAuth):
    actor_from_user(user).require_authenticated()
    return legacy_read_only()


@router.get("/experiments", name="pqc.experiment.list")
async def groups(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=DependAuth):
    return await control_response(service.list_groups(actor_from_user(user), page, page_size))


@router.get("/experiments/{experiment_id}", name="pqc.experiment.get")
async def detail(experiment_id: UUID, user=DependAuth):
    return await control_response(service.summary(actor_from_user(user), experiment_id))


@router.get("/experiments/{experiment_id}/cases", name="pqc.experiment.cases")
async def cases(experiment_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=DependAuth):
    return await control_response(service.list_cases(actor_from_user(user), experiment_id, page, page_size))


@router.get("/experiments/{experiment_id}/results", name="pqc.experiment.results")
async def results(experiment_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=50), user=DependAuth):
    return await control_response(service.list_cases(actor_from_user(user), experiment_id, page, page_size, results=True))


@router.post("/experiments/{experiment_id}/cancel", name="pqc.experiment.cancel")
async def cancel(experiment_id: UUID, user=DependAuth):
    return await control_response(service.cancel(actor_from_user(user), experiment_id))
