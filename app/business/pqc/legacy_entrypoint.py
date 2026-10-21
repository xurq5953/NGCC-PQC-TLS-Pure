"""Reuse the framework application with an outer raw bank trust boundary."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Protocol, cast

from starlette.responses import Response

from app import fastapi_app
from app.utils import APP_SETTINGS, radar_log
from tools.contracts.errors import ContractError

from .bank_transport.auth import authenticate_scope
from .bank_transport.router import error_response, router

_RAW_BANK = ContextVar("pqfin_raw_bank_response", default=False)
_BANK_PREFIX = "/api/pqc/v1/bank"


class _ResponseModifierConfig(Protocol):
    custom_response_modifier: Callable[[Response], Awaitable[Response]]


def _install_raw_modifier():
    if fastapi_app.middleware_stack is not None:
        raise RuntimeError("PQC bank boundary must be installed before the framework middleware stack is built")
    found = False
    for middleware in fastapi_app.user_middleware:
        config = middleware.kwargs.get("config")
        modifier = getattr(config, "custom_response_modifier", None)
        if modifier is None:
            continue

        async def preserve_bank(response, original=modifier):
            return response if _RAW_BANK.get() else await original(response)

        cast(_ResponseModifierConfig, config).custom_response_modifier = preserve_bank
        found = True
    if APP_SETTINGS.GUARD_ENABLED and not found:
        raise RuntimeError("Enabled framework Guard has no auditable response modifier")


_install_raw_modifier()
fastapi_app.include_router(router)


class BankBoundary:
    def __init__(self, application):
        self.application = application

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not (path == _BANK_PREFIX or path.startswith(_BANK_PREFIX + "/")):
            await self.application(scope, receive, send)
            return
        try:
            trusted = authenticate_scope(scope)
        except ContractError as error:
            radar_log("PQC bank gateway authentication refused", level="WARNING", data={"error_code": error.code})
            await error_response(error)(scope, receive, send)
            return
        except Exception:
            await error_response(ContractError("UNAUTHORIZED", "Bank gateway authentication unavailable"))(scope, receive, send)
            return
        sanitized = dict(scope)
        sanitized["state"] = dict(scope.get("state", {}), pqfin_gateway=trusted)
        sanitized["headers"] = [
            (key, value) for key, value in scope.get("headers", ()) if key.lower() not in (b"authorization", b"cookie", b"proxy-authorization") and not key.lower().startswith(b"x-pqfin-")
        ]
        token = _RAW_BANK.set(True)
        try:
            await self.application(sanitized, receive, send)
        finally:
            _RAW_BANK.reset(token)


app = BankBoundary(fastapi_app)
