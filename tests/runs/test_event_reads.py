"""Pure tests for bounded, contract-checked reads of persisted RunEvents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.runs import fixtures, gates
from tools.contracts.errors import ContractError

RUN_ID = "11111111-1111-4111-8111-111111111111"
OTHER_RUN_ID = "22222222-2222-4222-8222-222222222222"


@dataclass
class _FakeActor:
    """Return fixed control replies without opening a socket or touching an ORM."""

    replies: list[fixtures.Reply]
    routes: list[str] = field(default_factory=list)

    def request(
        self,
        method: str,
        route: str,
        body: dict[str, Any] | None = None,
    ) -> fixtures.Reply:
        assert method == "GET"
        assert body is None
        self.routes.append(route)
        if not self.replies:
            raise AssertionError("unexpected additional event page request")
        return self.replies.pop(0)


def _reply(data: Any, *, status: int = 200, code: str = "0000") -> fixtures.Reply:
    return fixtures.Reply(status, {"code": code, "msg": "OK", "data": data})


def _event(seq: int, *, run_id: str = RUN_ID) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "seq": seq,
        "event_type": "STATE_CHANGED",
        "state": "QUEUED",
        "elapsed_ms": None,
        "occurred_at": "2026-10-02T12:00:00Z",
        "payment_id": None,
        "packet_id": None,
        "item_result": None,
        "reason_code": None,
    }


def _read(actor: _FakeActor, *, after_seq: int = 0) -> list[dict[str, Any]]:
    import asyncio

    return asyncio.run(gates._events(actor, RUN_ID, after_seq=after_seq))


def _read_all(actor: _FakeActor) -> list[dict[str, Any]]:
    import asyncio

    return asyncio.run(gates._all_events(actor, RUN_ID))


def test_events_unwrap_and_recursively_normalize_a_camel_case_array() -> None:
    camel_event = {
        "schemaVersion": "1.0.0",
        "runId": RUN_ID,
        "seq": 5,
        "eventType": "ITEM_RESULT",
        "state": None,
        "elapsedMs": 12.5,
        "occurredAt": "2026-10-02T12:00:00Z",
        "paymentId": "payment-demo-1",
        "packetId": None,
        "itemResult": {
            "paymentId": "payment-demo-1",
            "state": "ACCEPTED",
            "valid": True,
            "duplicate": False,
            "reasonCode": None,
            "payloadDigest": "a" * 64,
        },
        "reasonCode": None,
    }
    actor = _FakeActor([_reply([camel_event])])

    assert _read(actor, after_seq=4) == [
        {
            "schema_version": "1.0.0",
            "run_id": RUN_ID,
            "seq": 5,
            "event_type": "ITEM_RESULT",
            "state": None,
            "elapsed_ms": 12.5,
            "occurred_at": "2026-10-02T12:00:00Z",
            "payment_id": "payment-demo-1",
            "packet_id": None,
            "item_result": {
                "payment_id": "payment-demo-1",
                "state": "ACCEPTED",
                "valid": True,
                "duplicate": False,
                "reason_code": None,
                "payload_digest": "a" * 64,
            },
            "reason_code": None,
        }
    ]
    assert actor.routes == [f"/runs/{RUN_ID}/events?after_seq=4&limit=200"]


@pytest.mark.parametrize(
    "data",
    [
        {"events": []},
        "not-an-array",
        [_event(seq) for seq in range(1, 202)],
    ],
    ids=["events-object", "scalar", "over-limit"],
)
def test_events_reject_non_array_or_oversized_responses(data: Any) -> None:
    with pytest.raises(fixtures.GateSetupError):
        _read(_FakeActor([_reply(data)]))


def test_events_reject_an_event_for_another_run() -> None:
    with pytest.raises(fixtures.GateSetupError):
        _read(_FakeActor([_reply([_event(1, run_id=OTHER_RUN_ID)])]))


def test_events_reject_boolean_sequence_numbers() -> None:
    event = _event(1)
    event["seq"] = True
    with pytest.raises((fixtures.GateSetupError, ContractError)):
        _read(_FakeActor([_reply([event])]))


def test_events_require_each_sequence_to_be_after_the_requested_cursor() -> None:
    with pytest.raises(fixtures.GateSetupError):
        _read(_FakeActor([_reply([_event(4)])]), after_seq=4)


@pytest.mark.parametrize(
    "sequences",
    [[2, 1], [2, 2]],
    ids=["out-of-order", "duplicate"],
)
def test_events_reject_non_increasing_sequences(sequences: list[int]) -> None:
    events = [_event(seq) for seq in sequences]
    with pytest.raises(fixtures.GateSetupError):
        _read(_FakeActor([_reply(events)]))


def test_events_validate_the_closed_run_event_contract() -> None:
    event = _event(1)
    event["unrecognized"] = "extra"
    with pytest.raises(ContractError):
        _read(_FakeActor([_reply([event])]))


def test_events_reject_mismatched_item_result_binding() -> None:
    event = _event(1)
    event.update({
        "event_type": "ITEM_RESULT",
        "payment_id": "payment-demo-1",
        "item_result": {
            "payment_id": "payment-demo-2",
            "state": "ACCEPTED",
            "valid": True,
            "duplicate": False,
            "reason_code": None,
            "payload_digest": "b" * 64,
        },
    })
    with pytest.raises(ContractError):
        _read(_FakeActor([_reply([event])]))


def test_events_reject_framework_failure_code_without_leaking_its_message() -> None:
    reply = _reply(
        {"detail": "Bearer synthetic-fixture-token"},
        code="2502",
    )
    with pytest.raises(fixtures.GateSetupError) as captured:
        _read(_FakeActor([reply]))

    assert captured.value.args == ("CONTROL_API_REJECTED_HTTP_200_CODE_2502",)
    assert "synthetic-fixture-token" not in str(captured.value)


def test_all_events_uses_the_last_sequence_as_cursor_and_stops_on_short_page() -> None:
    first_page = [_event(seq) for seq in range(1, 201)]
    second_page = [_event(201)]
    actor = _FakeActor([_reply(first_page), _reply(second_page)])

    events = _read_all(actor)

    assert [event["seq"] for event in events] == list(range(1, 202))
    assert actor.routes == [
        f"/runs/{RUN_ID}/events?after_seq=0&limit=200",
        f"/runs/{RUN_ID}/events?after_seq=200&limit=200",
    ]


def test_all_events_rejects_twenty_consecutive_full_pages_at_the_page_limit() -> None:
    pages = [_reply([_event(seq) for seq in range(page * 200 + 1, (page + 1) * 200 + 1)]) for page in range(20)]
    actor = _FakeActor(pages)

    with pytest.raises(fixtures.GateSetupError) as captured:
        _read_all(actor)

    assert captured.value.args == ("RUN_EVENT_PAGE_LIMIT",)
    assert len(actor.routes) == 20
    assert actor.routes[0] == f"/runs/{RUN_ID}/events?after_seq=0&limit=200"
    assert actor.routes[-1] == f"/runs/{RUN_ID}/events?after_seq=3800&limit=200"
