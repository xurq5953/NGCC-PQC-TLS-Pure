"""Pure checks for the live gate's signed-token claims."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from tests.runs import fixtures


def test_live_actor_token_covers_the_longest_gate_window() -> None:
    user = SimpleNamespace(id=17, user_name="p07-fixture", token_version=3)
    signed_payloads: list[dict[str, Any]] = []

    def payload_type(**claims: Any) -> dict[str, Any]:
        return claims

    def create_access_token(*, data: dict[str, Any]) -> str:
        signed_payloads.append(data)
        return "fixture-signed-token"

    before = datetime.now(timezone.utc)
    token = fixtures._token_for(user, create_access_token, payload_type)
    after = datetime.now(timezone.utc)

    assert token == "fixture-signed-token"
    assert len(signed_payloads) == 1
    claims = signed_payloads[0]
    assert claims["data"] == {
        "userId": 17,
        "userName": "p07-fixture",
        "tokenType": "accessToken",
        "tokenVersion": 3,
    }
    assert isinstance(claims["iat"], datetime) and claims["iat"].tzinfo == timezone.utc
    assert isinstance(claims["exp"], datetime) and claims["exp"].tzinfo == timezone.utc
    lifetime = claims["exp"] - claims["iat"]
    assert lifetime == fixtures.LIVE_ACTOR_TOKEN_LIFETIME + fixtures.LIVE_ACTOR_ISSUED_AT_MARGIN
    assert before - fixtures.LIVE_ACTOR_ISSUED_AT_MARGIN <= claims["iat"] <= after - fixtures.LIVE_ACTOR_ISSUED_AT_MARGIN
    assert before + fixtures.LIVE_ACTOR_TOKEN_LIFETIME <= claims["exp"] <= after + fixtures.LIVE_ACTOR_TOKEN_LIFETIME
    assert lifetime >= timedelta(minutes=50)


def test_real_verifier_accepts_fixture_and_rejects_future_issued_token() -> None:
    from worker.pqc.runtime import configure

    configure()
    from app.core.dependency import check_token
    from app.system.schemas.login import JWTPayload
    from app.system.security import create_access_token

    user = SimpleNamespace(id=17, user_name="p07-fixture", token_version=3)
    token = fixtures._token_for(user, create_access_token, JWTPayload)
    valid, _, decoded = check_token(token)
    assert valid and decoded["data"]["userId"] == 17

    now = datetime.now(timezone.utc)
    future = create_access_token(
        data=JWTPayload(
            data={"userId": 17, "userName": "p07-fixture", "tokenType": "accessToken", "tokenVersion": 3},
            iat=now + timedelta(minutes=5),
            exp=now + fixtures.LIVE_ACTOR_TOKEN_LIFETIME,
        )
    )
    valid, _, safe_error = check_token(future)
    assert not valid and "ImmatureSignatureError" in safe_error
