"""Exercise the actual Guard limiter with isolated in-memory counters."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from guard import SecurityConfig
from guard.middleware import SecurityMiddleware as OriginalSecurityMiddleware
from guard_core.handlers.ratelimit_handler import RateLimitManager

from app.core.security import ReadRateLimitCheck, SecurityMiddleware

ROOT = "/api/pqc/v1/bench/experiments"
ID = "11111111-1111-4111-8111-111111111111"
OTHER_ID = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def limiter(monkeypatch):
    from app.core.init_app import _make_guard_config

    config = _make_guard_config().model_copy(update={"enable_redis": False, "rate_limit": 100, "rate_limit_window": 60})
    monkeypatch.setattr(RateLimitManager, "_instance", None)
    middleware = SimpleNamespace(
        config=config,
        logger=logging.getLogger(__name__),
        rate_limit_handler=RateLimitManager(config),
        create_error_response=AsyncMock(return_value=SimpleNamespace(status_code=429)),
        event_bus=SimpleNamespace(send_middleware_event=AsyncMock()),
        route_resolver=SimpleNamespace(should_bypass_check=Mock(return_value=False)),
    )
    return ReadRateLimitCheck(middleware)


def request(path, method="GET", ip="203.0.113.10"):
    return SimpleNamespace(
        url_path=path,
        url_full=f"http://localhost{path}",
        method=method,
        headers={},
        client_host=ip,
        state=SimpleNamespace(client_ip=ip),
    )


@pytest.mark.parametrize("path", [ROOT, f"{ROOT}/{ID}", f"{ROOT}/{ID}/samples", f"/api/pqc/v1/bench/datasets/{ID}"])
async def test_reads_have_600_request_quota_and_do_not_consume_global_budget(limiter, path):
    for _ in range(600):
        assert await limiter.check(request(path)) is None
    assert (await limiter.check(request(path))).status_code == 429
    # A different client has its own read budget.
    assert await limiter.check(request(path, ip="203.0.113.11")) is None
    for _ in range(100):
        assert await limiter.check(request(ROOT, "POST")) is None
    assert (await limiter.check(request(ROOT, "POST"))).status_code == 429


async def test_group_ids_share_one_bucket_and_other_reads_stay_available(limiter):
    for _ in range(600):
        assert await limiter.check(request(f"{ROOT}/{ID}")) is None
    assert (await limiter.check(request(f"{ROOT}/{OTHER_ID}"))).status_code == 429
    assert await limiter.check(request(f"{ROOT}/{ID}/samples")) is None
    assert await limiter.check(request(ROOT)) is None


@pytest.mark.parametrize("path, method", [
    (ROOT, "POST"),
    (f"{ROOT}/{ID}/cancel", "POST"),
    (f"{ROOT}/{ID}/cancel", "GET"),
    (f"{ROOT}/{ID}/samples", "POST"),
    (f"{ROOT}/invalid-id", "GET"),
    ("/api/pqc/v1/bench/datasets", "GET"),
])
async def test_non_matching_requests_keep_global_limit(limiter, path, method):
    for _ in range(100):
        assert await limiter.check(request(path, method)) is None
    assert (await limiter.check(request(path, method))).status_code == 429


async def test_login_limit_remains_five_requests(limiter):
    for _ in range(5):
        assert await limiter.check(request("/api/v1/auth/login", "POST")) is None
    assert (await limiter.check(request("/api/v1/auth/login", "POST"))).status_code == 429


def test_pipeline_retains_all_other_security_checks(monkeypatch):
    monkeypatch.setattr(RateLimitManager, "_instance", None)
    config = SecurityConfig(enable_redis=False)
    original = OriginalSecurityMiddleware(Mock(), config=config)
    updated = SecurityMiddleware(Mock(), config=config)
    original._build_security_pipeline()
    updated._build_security_pipeline()
    assert original.security_pipeline.get_check_names() == updated.security_pipeline.get_check_names()
    for before, after in zip(original.security_pipeline.checks, updated.security_pipeline.checks, strict=True):
        if before.check_name == "rate_limit":
            assert isinstance(after, ReadRateLimitCheck)
        else:
            assert type(after) is type(before)
