"""Pure unit checks for fixture cleanup compatibility with the frozen Redis API."""

from __future__ import annotations

import pytest

from tests.runs.fixtures import GateSetupError, Reply, _close_redis_client, require_success


class _Redis46Client:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _AsyncCloseOnlyClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _UnclosableClient:
    close = None
    aclose = None


@pytest.mark.asyncio
async def test_cleanup_uses_the_frozen_redis_close_method() -> None:
    client = _Redis46Client()

    await _close_redis_client(client)

    assert client.closed


@pytest.mark.asyncio
async def test_cleanup_supports_async_close_fallback() -> None:
    client = _AsyncCloseOnlyClient()

    await _close_redis_client(client)

    assert client.closed


@pytest.mark.asyncio
async def test_cleanup_reports_a_closed_error_for_missing_close_api() -> None:
    with pytest.raises(GateSetupError) as error:
        await _close_redis_client(_UnclosableClient())

    assert error.value.args == ("REDIS_CLOSE_UNAVAILABLE",)


def test_control_rejection_diagnostic_uses_only_http_and_framework_codes() -> None:
    reply = Reply(
        200,
        {
            "code": "2207",
            "msg": "sensitive response text",
            "data": {"errorCode": "USER_NO_ROLE", "authorization": "must-not-leak"},
        },
    )

    with pytest.raises(GateSetupError) as error:
        require_success(reply)

    assert error.value.args == ("CONTROL_API_REJECTED_HTTP_200_CODE_2207",)
    assert "sensitive" not in str(error.value)
    assert "must-not-leak" not in str(error.value)
