"""Neutral authenticated actor and response helpers for PQC control routes."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

from app.utils import Fail, Success, to_camel_case
from tools.contracts.errors import ContractError

from .features import PAYMENT_ENABLED


def legacy_read_only() -> Any:
    route = "/pqc/payment/workbench" if PAYMENT_ENABLED else "/pqc/benchmark"
    return Fail(code="4400", msg="请使用新版实验工作台", data={"errorCode": "LEGACY_READ_ONLY", "message": f"请使用 {route} 创建实验", "field": None, "route": route})


@dataclass(frozen=True, slots=True)
class ControlActor:
    user_id: str
    authenticated: bool

    def require_authenticated(self) -> str:
        if self.authenticated is not True or not isinstance(self.user_id, str) or not self.user_id:
            raise ContractError("UNAUTHORIZED", "Authenticated control actor is required")
        return self.user_id


def actor_from_user(user: Any) -> ControlActor:
    if user is None or getattr(user, "id", None) is None:
        raise ContractError("UNAUTHORIZED", "Authenticated control user is required")
    return ControlActor(str(user.id), True)


def control_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {to_camel_case(key): control_keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [control_keys(item) for item in value]
    return value


async def control_response(operation: Awaitable) -> Any:
    try:
        return Success(data=control_keys(await operation))
    except ContractError as error:
        return Fail(code="4400", msg=str(error), data=control_keys(error.as_dict()))
