"""Guest workbench access and its boundary with account authentication."""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.business.pqc.benchmark_api import control, service
from app.core.code import Code
from app.core.init_app import register_exceptions
from app.system.api.auth import router as auth_router
from benchmark.store import Store

BENCH = "/api/pqc/v1/bench"
GUEST = {"X-Benchmark-Guest-Token": "a" * 64}
OTHER_GUEST = {"X-Benchmark-Guest-Token": "b" * 64}


@pytest.mark.asyncio(loop_scope="session")
async def test_guest_experiments_are_separate_from_other_visitors_and_accounts(app: FastAPI, auth_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tmp_path.chmod(0o700)
    store = Store(tmp_path)
    monkeypatch.setattr(control, "Store", lambda: store)
    monkeypatch.setattr(service, "Store", lambda: store)
    monkeypatch.setattr(service.menu, "plan", lambda _: [{"tls_profile_id": "fixture"}])
    benchmark_app = FastAPI()
    benchmark_app.state.redis = app.state.redis
    register_exceptions(benchmark_app)
    benchmark_app.include_router(control.router)
    benchmark_app.include_router(auth_router, prefix="/api/v1/auth")

    async with AsyncClient(transport=ASGITransport(app=benchmark_app), base_url="http://testserver") as client:
        created = (await client.post(f"{BENCH}/datasets", headers=GUEST, json={"name": "Guest dataset"})).json()
        assert created["code"] == Code.SUCCESS
        dataset = f"{BENCH}/datasets/{created['data']['datasetId']}"
        assert (await client.get(dataset, headers=GUEST)).json()["code"] == Code.SUCCESS
        assert (await client.get(dataset, headers=OTHER_GUEST)).json()["data"]["errorCode"] == "NOT_DECLARED"

        draft = {
            "samplingPolicy": "successful_repeats",
            "tlsMode": "hybrid",
            "classicalGroup": "x25519",
            "dataset": {"source": "auto"},
            "keyEstablishmentIds": ["ke-nist-mlkem768"],
            "tlsAuthenticationIds": ["auth-nist-mldsa65"],
            "networkProfileIds": ["local"],
            "repetitions": 1,
        }
        experiments = f"{BENCH}/experiments"
        submitted = (await client.post(experiments, headers=GUEST, json={"clientRequestId": str(uuid4()), "draft": draft})).json()
        assert submitted["code"] == Code.SUCCESS, submitted
        assert (await client.get(experiments, headers=GUEST)).json()["data"]["total"] == 1
        assert (await client.get(experiments, headers=OTHER_GUEST)).json()["data"]["total"] == 0

        assert (await client.get(f"{BENCH}/datasets")).json()["code"] == Code.INVALID_TOKEN
        invalid_account = {**GUEST, "Authorization": "Bearer invalid"}
        assert (await client.get(f"{BENCH}/datasets", headers=invalid_account)).json()["code"] == Code.INVALID_TOKEN

        account = {**GUEST, "Authorization": auth_client.headers["Authorization"]}
        assert (await client.get(f"{BENCH}/datasets", headers=account)).json()["code"] == Code.SUCCESS
        assert (await client.get(dataset, headers=account)).json()["data"]["errorCode"] == "NOT_DECLARED"
        assert (await client.get("/api/v1/auth/user-info", headers=GUEST)).json()["code"] == Code.INVALID_TOKEN
        assert (await client.get("/api/v1/auth/user-info", headers=account)).json()["code"] == Code.SUCCESS
