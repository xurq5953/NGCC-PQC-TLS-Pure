"""Pure checks for the P07 live-evidence correlation predicate."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from tests.runs.gates import _g02_serial_evidence_errors

RUN_ID = "11111111-1111-4111-8111-111111111111"


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _valid_g02_evidence():
    base = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
    packets = []
    attempts = []
    observations = []
    transports = []
    events = []
    for index in range(10):
        packet_id = f"22222222-2222-4222-8222-{index:012d}"
        request_id = f"33333333-3333-4333-8333-{index:012d}"
        payment_id = f"payment-{index}"
        sent_at = base + timedelta(seconds=index * 2, milliseconds=10)
        evidence_at = sent_at + timedelta(milliseconds=50)
        received_at = evidence_at + timedelta(milliseconds=40)
        packets.append({"run_id": RUN_ID, "packet_id": packet_id, "request_id": request_id, "records": [{"payment_id": payment_id}]})
        attempts.append({
            "run_id": RUN_ID,
            "packet_id": packet_id,
            "request_id": request_id,
            "state": "CONFIRMED",
            "http_status": 200,
            "duplicate": False,
            "payment_ids": [payment_id],
            "started_at": _iso(sent_at.replace(microsecond=0)),
            "ended_at": _iso(received_at.replace(microsecond=0)),
        })
        observations.append({
            "run_id": RUN_ID,
            "packet_id": packet_id,
            "request_id": request_id,
            "outcome": "CONFIRMED",
            "http_status": 200,
            "transport": {
                "operation": "packets",
                "outcome": "CONFIRMED",
                "http_status": 200,
                "tls": {"observed": {"run_id": RUN_ID, "packet_id": packet_id, "client_request_id": request_id}},
            },
        })
        raw_stats = json.dumps({"http_code": "200", "time_total": "0.08"}, separators=(",", ":"))
        transports.append({
            "operation": "packets",
            "profile_id": "tls-hybrid-v1",
            "identities": {"run_id": RUN_ID, "packet_id": packet_id, "request_id": request_id, "client_request_id": request_id},
            "recorded_at_utc": _iso(evidence_at),
            "transport": {"outcome": "CONFIRMED", "http_status": 200},
            "curl_write_out": {"parse_status": "valid", "raw_json": raw_stats, "sha256": hashlib.sha256(raw_stats.encode("ascii")).hexdigest()},
        })
        events.extend((
            {"run_id": RUN_ID, "seq": 2 + index * 2, "event_type": "PACKET_SENT", "packet_id": packet_id, "elapsed_ms": index * 2000 + 10, "occurred_at": _iso(sent_at)},
            {"run_id": RUN_ID, "seq": 3 + index * 2, "event_type": "ATTEMPT_RESULT", "packet_id": packet_id, "elapsed_ms": index * 2000 + 100, "occurred_at": _iso(received_at)},
        ))
    return packets, attempts, observations, transports, events


def test_g02_actual_packet_evidence_accepts_shuffled_persisted_collections():
    packets, attempts, observations, transports, events = _valid_g02_evidence()
    assert (
        _g02_serial_evidence_errors(
            RUN_ID,
            list(reversed(packets)),
            list(reversed(attempts)),
            list(reversed(observations)),
            list(reversed(transports)),
            list(reversed(events)),
        )
        == []
    )


def test_g02_rejects_next_send_before_previous_actual_response_event():
    packets, attempts, observations, transports, events = _valid_g02_evidence()
    events[1]["seq"] = 4  # First ATTEMPT_RESULT is persisted after packet two is sent.
    events[2]["seq"] = 3
    errors = _g02_serial_evidence_errors(RUN_ID, packets, attempts, observations, transports, events)
    assert "G02_NEXT_SEND_AFTER_PRIOR_RESULT_SEQ" in errors


def test_g02_rejects_crossed_attempt_request_identity():
    packets, attempts, observations, transports, events = _valid_g02_evidence()
    attempts[0]["request_id"] = "44444444-4444-4444-8444-444444444444"
    errors = _g02_serial_evidence_errors(RUN_ID, packets, attempts, observations, transports, events)
    assert "G02_ATTEMPTS_MATCH_PACKETS" in errors
