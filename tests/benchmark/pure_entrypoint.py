"""Test-only pure assembly on the original FastAPI application and bound runtime."""

from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from tests.benchmark.payment_import_blocker import assert_clean, configure_bound_test_process, install

install()
configure_bound_test_process()
from app.business.pqc.entrypoint import app as application  # noqa: E402
from benchmark.store import Store  # noqa: E402


class ImportAudit:
    def __init__(self, wrapped: ASGIApp) -> None:
        self.wrapped = wrapped

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def audited(message: dict) -> None:
            if scope["type"] == "http" and scope.get("path") == "/api/pqc/v1/bench-receiver/packets" and message["type"] == "http.response.start":
                assert_clean()
                store = Store()
                store.write_json(store.path("pure-receiver-import-audit.json"), {"forbidden_modules": 0, "receiver_response_observed": True})
            await send(message)

        await self.wrapped(scope, receive, audited)


app = ImportAudit(application)
