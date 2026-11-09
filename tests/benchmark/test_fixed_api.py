"""The upload transport is bounded before JSON decoding; the formal draft is closed."""

from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.responses import JSONResponse

from app.business.pqc.benchmark_api.control import ChunkBody, DraftBody, UploadRoute, draft_value, router


def test_upload_route_rejects_oversized_raw_body_and_preserves_complete_body() -> None:
    application = FastAPI()
    upload = APIRouter(route_class=UploadRoute)

    @upload.post("/api/pqc/v1/bench/dataset-uploads")
    async def endpoint(request: Request) -> JSONResponse:
        return JSONResponse({"bytes": len(await request.body())})

    application.include_router(upload)
    with TestClient(application) as client:
        assert client.post("/api/pqc/v1/bench/dataset-uploads", content=b"x" * 512).json() == {"bytes": 512}
        result = client.post("/api/pqc/v1/bench/dataset-uploads", content=b"x" * (512 * 1024 + 1)).json()
        assert result["code"] == "4400"
        assert result["data"]["errorCode"] == "LIMIT_EXCEEDED"


def test_fixed_draft_and_chunk_models_reject_client_workload_controls() -> None:
    value = {
        "spec_version": "bench-4",
        "workload_profile_id": "risk-query-v1",
        "tls_mode": "hybrid",
        "dataset": {"source": "existing", "dataset_id": str(uuid4())},
        "key_establishment_ids": ["ke-nist-mlkem768"],
        "tls_authentication_ids": ["auth-nist-mldsa65"],
        "network_profile_ids": ["local"],
    }
    assert draft_value(DraftBody.model_validate(value))["workload_profile_id"] == "risk-query-v1"
    for field in ("item_count", "packet_size", "pool_size", "target_qps", "connection_policy"):
        with pytest.raises(ValidationError):
            DraftBody.model_validate({**value, field: 100})
    with pytest.raises(ValidationError):
        ChunkBody.model_validate({"items": ["a" * 4097] * 100})
    assert router.dependencies  # Existing backend permission dependency is retained.
