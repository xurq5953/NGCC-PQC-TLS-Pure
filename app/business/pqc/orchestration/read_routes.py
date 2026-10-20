"""Authenticated P07 read routes for closed public Run artifacts."""

from __future__ import annotations

import base64
import hashlib
from uuid import UUID

from fastapi import APIRouter

from app.business.pqc.business import repository as business
from app.business.pqc.business.control import actor_from_user, control_response
from app.utils import DependAuth, DependPermission
from tools.contracts.errors import ContractError

from .artifacts import list_public_artifacts, public_artifact_name, read_public_artifact_bytes
from .runtime_files import json_bytes

router = APIRouter(
    prefix="/api/v1/business/pqc/v1",
    dependencies=[DependPermission],
    tags=["PQC Run artifacts"],
)


async def authoritative_result(actor, run_id: UUID) -> bytes | None:
    result = await business.get_run_result(actor, run_id)
    if result is None:
        return None
    raw = read_public_artifact_bytes(str(run_id), "result.json")
    if raw != json_bytes(result):
        raise ContractError("CONTENT_CONFLICT", "Public result differs from the committed Run result")
    return raw


@router.get("/runs/{run_id}/artifacts", name="pqc.run.artifacts")
async def run_artifacts(run_id: UUID, user=DependAuth):
    actor = actor_from_user(user)

    async def operation():
        run = await business.get_run(actor, run_id)
        committed = await authoritative_result(actor, run_id)
        from ..domain.models import ExperimentCase

        case = await ExperimentCase.filter(run_id=run_id, phase="CANCELLED").first() if run.get("state") == "CANCELLED" else None
        if case is None or case.materialization_error is None:
            artifacts = list_public_artifacts(str(run_id), committed_result=committed)
        else:
            artifacts = list_public_artifacts(str(run_id), committed_result=committed, inputs_confirmed=False)
        return {"run_id": str(run_id), "artifacts": artifacts}

    return await control_response(operation())


@router.get("/runs/{run_id}/artifacts/{artifact_id}", name="pqc.run.artifact")
async def run_artifact(run_id: UUID, artifact_id: str, user=DependAuth):
    actor = actor_from_user(user)

    async def operation():
        run = await business.get_run(actor, run_id)
        name = public_artifact_name(artifact_id)
        from ..domain.models import ExperimentCase

        case = await ExperimentCase.filter(run_id=run_id, phase="CANCELLED").first() if run.get("state") == "CANCELLED" else None
        if case is not None and case.materialization_error is not None and name != "result.json":
            raise ContractError("CONTENT_CONFLICT", "Cancelled before input confirmation; preserved input is not an executed artifact")
        if name == "result.json":
            raw = await authoritative_result(actor, run_id)
            if raw is None:
                raise ContractError("RUN_NOT_FOUND", "Run result has not been committed")
        else:
            raw = read_public_artifact_bytes(str(run_id), name)
        return {
            "run_id": str(run_id),
            "artifact_id": artifact_id,
            "name": name,
            "encoding": "base64",
            "content_b64": base64.b64encode(raw).decode("ascii"),
            "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    return await control_response(operation())
