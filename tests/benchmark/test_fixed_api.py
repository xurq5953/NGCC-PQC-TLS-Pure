"""The upload transport is bounded before JSON decoding; the formal draft is closed."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.responses import JSONResponse

from app.business.pqc.benchmark_api.control import ChunkBody, DraftBody, UploadRoute, draft_value, router


def test_only_authenticated_receiver_traffic_uses_its_own_rate_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    from guard import SecurityConfig
    from guard_core.core.checks import helpers
    from guard_core.handlers.ratelimit_handler import RateLimitManager

    from app.business.pqc.benchmark_api import receiver
    from app.core.security import SecurityMiddleware
    from tools.contracts.errors import ContractError

    monkeypatch.setattr(RateLimitManager, "_instance", None)
    monkeypatch.setattr(receiver, "prepare_receiver", lambda: ())
    scan = AsyncMock(return_value=helpers.DetectionResult(is_threat=False, trigger_info=""))
    monkeypatch.setattr(helpers, "detect_penetration_attempt", scan)
    trusted = object()

    def authenticate(scope: dict, **_kwargs: object) -> object:
        if dict(scope["headers"]).get(b"x-gateway-fixture") != b"valid":
            raise ContractError("UNAUTHORIZED", "Gateway identity required")
        return trusted

    monkeypatch.setattr(receiver, "authenticate_scope", authenticate)
    application = FastAPI()
    application.add_middleware(SecurityMiddleware, config=SecurityConfig(enable_redis=False, rate_limit=2, rate_limit_window=60, enable_penetration_detection=True))

    @application.post(receiver.RECEIVER_PATH)
    async def packet(request: Request) -> JSONResponse:
        assert request.state.benchmark_gateway is trusted
        assert "authorization" not in request.headers
        return JSONResponse({"accepted": True})

    @application.get("/ordinary")
    async def ordinary() -> JSONResponse:
        return JSONResponse({"accepted": True})

    with TestClient(receiver.ReceiverBoundary(application), client=("127.0.0.1", 1)) as client:
        rejected = client.post(receiver.RECEIVER_PATH)
        assert rejected.json()["data"]["errorCode"] == "UNAUTHORIZED"
        for _ in range(110):
            assert client.post(receiver.RECEIVER_PATH, headers={"x-gateway-fixture": "valid", "Authorization": "Bearer synthetic-test"}).json() == {"accepted": True}
        assert scan.await_count == 0
        assert [client.get("/ordinary").status_code for _ in range(3)] == [200, 200, 429]
        assert scan.await_count > 0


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
