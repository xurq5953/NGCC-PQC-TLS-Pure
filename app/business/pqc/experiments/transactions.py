"""Bounded conflict retries, only whole short database transactions."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from tortoise.exceptions import IntegrityError, OperationalError

from tools.contracts.errors import ContractError

T = TypeVar("T")


async def retry(operation: Callable[[], Awaitable[T]]) -> T:
    for attempt in range(8):
        try:
            return await operation()
        except (IntegrityError, OperationalError) as error:
            if isinstance(error, OperationalError) and not any(token in str(error).lower() for token in ("locked", "busy", "serialize", "deadlock")):
                raise
            if attempt == 7:
                raise ContractError("DB_UNAVAILABLE", "Concurrent experiment update could not be committed") from None
            await asyncio.sleep(0.01 * (attempt + 1))
    raise AssertionError("unreachable")
