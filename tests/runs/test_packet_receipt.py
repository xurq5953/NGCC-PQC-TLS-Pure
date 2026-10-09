"""Pure P02 receipt-binding checks; no transport or application is started."""

from __future__ import annotations

import pytest

from app.business.pqc.transport.client import _TransportParseError, _validate_success_result

RUN_ID = "11111111-1111-4111-8111-111111111111"
PACKET_ID = "33333333-3333-4333-8333-333333333333"
REQUEST_ID = "44444444-4444-4444-8444-444444444444"


def _packet() -> dict[str, object]:
    return {
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "request_id": REQUEST_ID,
        "records": [{"payment_id": "pay-accepted"}, {"payment_id": "pay-rejected"}],
    }


def _packet_result(digests: dict[str, str], *, accepted_duplicate: bool = False) -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "request_id": REQUEST_ID,
        "items": [
            {
                "payment_id": "pay-accepted",
                "state": "ACCEPTED",
                "valid": True,
                "duplicate": accepted_duplicate,
                "reason_code": None,
                "payload_digest": digests["pay-accepted"],
            },
            {
                "payment_id": "pay-rejected",
                "state": "REJECTED",
                "valid": False,
                "duplicate": False,
                "reason_code": "SIGNATURE_INVALID",
                "payload_digest": digests["pay-rejected"],
            },
        ],
        "accepted_count": 1,
        "rejected_count": 1,
        "duplicate_count": int(accepted_duplicate),
    }


@pytest.mark.parametrize("payment_id", ["pay-accepted", "pay-rejected"])
def test_packet_receipt_rejects_a_digest_not_bound_to_the_submitted_payload(payment_id: str) -> None:
    digests = {"pay-accepted": "a" * 64, "pay-rejected": "b" * 64}
    result = _packet_result(digests)
    for item in result["items"]:
        if item["payment_id"] == payment_id:
            item["payload_digest"] = "c" * 64

    with pytest.raises(_TransportParseError):
        _validate_success_result("packets", result, _packet(), digests)


def test_packet_receipt_accepts_matching_digests_and_a_duplicate_acceptance() -> None:
    digests = {"pay-accepted": "a" * 64, "pay-rejected": "b" * 64}
    result = _packet_result(digests, accepted_duplicate=True)

    assert _validate_success_result("packets", result, _packet(), digests) == result
