from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from app.business.pqc.transport.client import (
    PacketCall,
    _cleanup_call_dir,
    _correlate_access_event,
    _curl_argv,
    _persist_public_evidence,
    _persistent_record,
    _read_payload_file,
    _TransportParseError,
    _validate_packet_context,
    _validate_success_result,
    _write_request_snapshot,
    parse_curl_stats,
)
from profiles.tls import gateway
from tools.contracts.canonical_encoding import encode_payload, encode_record
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

RUN_ID = "11111111-1111-4111-8111-111111111111"
DATASET_ID = "22222222-2222-4222-8222-222222222222"
PACKET_ID = "33333333-3333-4333-8333-333333333333"
REQUEST_ID = "44444444-4444-4444-8444-444444444444"


def _packet_and_context() -> tuple[dict[str, object], dict[str, object], bytes]:
    payment = {
        "payment_id": "pay-0001",
        "payer_id": "enterprise-test",
        "payee_id": "recipient-1",
        "amount_fen": 10001,
        "currency": "CNY",
        "purpose": "测试付款",
    }
    context: dict[str, object] = {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "dataset_id": DATASET_ID,
        "dataset_digest": "9c8f6d08e4d5d2c4c1f4a7832928dc9d0113be8834e14ade2cefa54918c36370",
        "payer_id": "enterprise-test",
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "key_id": "test-key-01",
        "public_key_ref": "fixture-public-key",
        "public_key_format": "ecdsa-p256-spki-der",
        "public_key_digest": "0" * 64,
        "tls_profile_id": "tls-classical-v1",
        "session_auth_ref": "fixture-session-auth",
        "allowed_records": [
            {
                "payment_id": payment["payment_id"],
                "record_digest": hashlib.sha256(encode_record(payment)).hexdigest(),
            }
        ],
    }
    signed_context = {
        "run_id": RUN_ID,
        "dataset_id": DATASET_ID,
        "dataset_digest": context["dataset_digest"],
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "key_id": "test-key-01",
        "tls_profile_id": "tls-classical-v1",
    }
    payload = encode_payload(signed_context, payment)
    packet: dict[str, object] = {
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "request_id": REQUEST_ID,
        "records": [
            {
                "payment_id": payment["payment_id"],
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "signature_b64": base64.b64encode(b"synthetic-signature").decode("ascii"),
            }
        ],
    }
    return packet, context, payload


def _write_out(**changes: str) -> bytes:
    value = {
        "http_code": "200",
        "http_version": "1.1",
        "time_connect": "0.001250",
        "time_appconnect": "0.009750",
        "time_starttransfer": "0.014000",
        "time_total": "0.016000",
        "size_upload": "512",
        "size_download": "128",
        "num_connects": "1",
    }
    value.update(changes)
    return (json.dumps(value, separators=(",", ":")) + "\n").encode("ascii")


def test_curl_write_out_keeps_raw_observations_and_rejects_bad_shapes() -> None:
    parsed = parse_curl_stats(_write_out())
    assert parsed["http_code"] == "200"
    assert parsed["http_version"] == "1.1"
    assert parsed["time_connect"] == 0.00125
    assert parsed["time_appconnect"] == 0.00975
    assert parsed["size_upload"] == 512
    assert parsed["num_connects"] == 1

    with pytest.raises(_TransportParseError):
        parse_curl_stats(_write_out(extra="forbidden"))
    with pytest.raises(_TransportParseError):
        parse_curl_stats(_write_out(time_total="nan"))
    with pytest.raises(_TransportParseError):
        parse_curl_stats(b'{"http_code":"200","http_code":"201"}')


def test_failed_tls_has_no_http_version_but_success_cannot_use_zero() -> None:
    stats = parse_curl_stats(_write_out(http_code="000", http_version="0", time_appconnect="0.000000", size_upload="0", size_download="0"))
    assert stats["http_code"] == "000"
    assert stats["http_version"] == ""
    for code, version in (("200", "0"), ("000", "2")):
        with pytest.raises(_TransportParseError):
            parse_curl_stats(_write_out(http_code=code, http_version=version))


def test_response_headers_allow_interim_continue_and_require_one_gateway_id() -> None:
    from app.business.pqc.transport.client import _parse_response_headers

    raw = b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-PQFIN-Request-ID: 0123456789abcdef0123456789abcdef\r\nContent-Length: 2\r\n\r\n"
    status, request_id, safe = _parse_response_headers(raw)
    assert status == 200
    assert request_id == "0123456789abcdef0123456789abcdef"
    assert safe["content-type"] == "application/json"

    with pytest.raises(_TransportParseError):
        _parse_response_headers(raw.replace(b"X-PQFIN-Request-ID:", b"Authorization: Bearer x\r\nX-PQFIN-Request-ID:"))
    with pytest.raises(_TransportParseError):
        _parse_response_headers(raw.replace(b"X-PQFIN-Request-ID:", b"X-PQFIN-Request-ID: 0123456789abcdef0123456789abcdef\r\nX-PQFIN-Request-ID:"))
    with pytest.raises(_TransportParseError):
        _parse_response_headers(raw[:-2])


def test_packet_is_bound_to_registered_run_dataset_key_profile_and_records() -> None:
    packet, context, payload = _packet_and_context()
    raw = json.dumps(packet, separators=(",", ":")).encode("utf-8")

    checked_packet, checked_context, digests = _validate_packet_context(raw, context, "tls-classical-v1")
    assert checked_packet == packet
    assert checked_context == context
    assert digests["pay-0001"] == hashlib.sha256(payload).hexdigest()

    wrong_run = dict(context, run_id="55555555-5555-4555-8555-555555555555")
    with pytest.raises(ContractError, match="does not match"):
        _validate_packet_context(raw, wrong_run, "tls-classical-v1")
    with pytest.raises(ContractError, match="different TLS profile"):
        _validate_packet_context(raw, context, "tls-hybrid-v1")

    signed_payload = base64.b64decode(packet["records"][0]["payload_b64"])
    # A packet cannot reuse a valid signed payment under another Run ID.
    other_context = {
        "run_id": "55555555-5555-4555-8555-555555555555",
        "dataset_id": DATASET_ID,
        "dataset_digest": context["dataset_digest"],
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "key_id": "test-key-01",
        "tls_profile_id": "tls-classical-v1",
    }
    rewrapped_packet = dict(packet)
    rewrapped_packet["run_id"] = other_context["run_id"]
    rewrapped_packet["records"] = [dict(packet["records"][0], payload_b64=base64.b64encode(signed_payload).decode("ascii"))]
    with pytest.raises(ContractError):
        _validate_packet_context(json.dumps(rewrapped_packet).encode(), context, "tls-classical-v1")


def test_verification_result_accepts_false_decision_but_requires_exact_identity() -> None:
    packet, context, payload = _packet_and_context()
    raw = json.dumps(packet, separators=(",", ":")).encode("utf-8")
    checked_packet, _checked_context, payload_digests = _validate_packet_context(raw, context, "tls-classical-v1")
    valid_false = {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "request_id": REQUEST_ID,
        "items": [
            {
                "payment_id": "pay-0001",
                "valid": False,
                "reason_code": "SIGNATURE_INVALID",
                "payload_digest": hashlib.sha256(payload).hexdigest(),
            }
        ],
        "verified_count": 0,
        "rejected_count": 1,
    }
    assert _validate_success_result("verify-packet", valid_false, checked_packet, payload_digests)["items"][0]["valid"] is False

    wrong_request = dict(valid_false, request_id="55555555-5555-4555-8555-555555555555")
    with pytest.raises(_TransportParseError):
        _validate_success_result("verify-packet", wrong_request, checked_packet, payload_digests)
    wrong_digest = dict(valid_false)
    wrong_digest["items"] = [dict(valid_false["items"][0], payload_digest="0" * 64)]
    with pytest.raises(_TransportParseError):
        _validate_success_result("verify-packet", wrong_digest, checked_packet, payload_digests)


def test_packet_result_requires_same_run_packet_and_request_ids() -> None:
    packet, context, _payload = _packet_and_context()
    raw = json.dumps(packet, separators=(",", ":")).encode("utf-8")
    checked_packet, _checked_context, payload_digests = _validate_packet_context(raw, context, "tls-classical-v1")
    result = {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "request_id": REQUEST_ID,
        "items": [
            {
                "payment_id": "pay-0001",
                "state": "REJECTED",
                "valid": False,
                "duplicate": False,
                "reason_code": "SIGNATURE_INVALID",
                "payload_digest": payload_digests["pay-0001"],
            }
        ],
        "accepted_count": 0,
        "rejected_count": 1,
        "duplicate_count": 0,
    }
    assert _validate_success_result("packets", result, checked_packet, payload_digests) == result
    wrong_run = dict(result, run_id="55555555-5555-4555-8555-555555555555")
    with pytest.raises(_TransportParseError):
        _validate_success_result("packets", wrong_run, checked_packet, payload_digests)


def test_packet_call_freezes_nested_observations() -> None:
    packet, _context, payload = _packet_and_context()
    result = {
        "schema_version": "1.0.0",
        "run_id": packet["run_id"],
        "packet_id": packet["packet_id"],
        "request_id": packet["request_id"],
        "items": [
            {
                "payment_id": "pay-0001",
                "valid": False,
                "reason_code": "SIGNATURE_INVALID",
                "payload_digest": hashlib.sha256(payload).hexdigest(),
            }
        ],
        "verified_count": 0,
        "rejected_count": 1,
    }
    call = PacketCall(
        outcome="CONFIRMED",
        curl_exit_code=0,
        http_status=200,
        verification_result=result,
        error=None,
        evidence_refs=({"kind": "nginx_access_event"},),
        tls_phase_observed_ms=8.5,
        timings={"curl": {"time_total_s": 0.016}},
        request_bytes=512,
        response_bytes=128,
    )
    with pytest.raises(TypeError):
        call.verification_result["items"] = ()
    with pytest.raises(TypeError):
        call.verification_result["items"].append({"valid": True})
    with pytest.raises(TypeError):
        call.timings["curl"]["time_total_s"] = 9
    with pytest.raises(FrozenInstanceError):
        call.outcome = "UNKNOWN"
    assert isinstance(call.verification_result["items"], list)
    assert validate("verification_result", call.verification_result)["items"][0]["valid"] is False
    assert json.loads(json.dumps(call.verification_result))["items"][0]["valid"] is False


def test_correlated_gateway_event_requires_the_selected_actual_group(monkeypatch: pytest.MonkeyPatch) -> None:
    packet, _context, _payload = _packet_and_context()
    event = {
        "nginx_request_id": "0123456789abcdef0123456789abcdef",
        "profile_id": "tls-classical-v1",
        "protocol": "TLSv1.3",
        "group": "X25519MLKEM768",
        "cipher": "TLS_AES_128_GCM_SHA256",
        "connection_id": "7",
        "connection_requests": "1",
        "session_reused": ".",
        "early_data": "0",
        "status": "200",
        "upstream_status": "200",
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "client_request_id": REQUEST_ID,
        "line_sha256": "a" * 64,
    }
    monkeypatch.setattr(gateway, "read_access_event", lambda _request_id: event)
    event["group"] = "X25519"
    correlated, evidence = _correlate_access_event(event["nginx_request_id"], packet, "tls-classical-v1", 200)
    assert correlated["connection_id"] == "7"
    assert evidence["event_ref"]["line_sha256"] == "a" * 64
    assert evidence["tls_evidence"]["request_id"] == REQUEST_ID
    assert evidence["tls_evidence"]["nginx_request_id"] == event["nginx_request_id"]
    assert evidence["tls_evidence"]["run_id"] == RUN_ID
    assert evidence["tls_evidence"]["packet_id"] == PACKET_ID
    assert evidence["tls_evidence"]["client_request_id"] == REQUEST_ID

    event["group"] = "X25519MLKEM768"
    with pytest.raises(ContractError) as raised:
        _correlate_access_event(event["nginx_request_id"], packet, "tls-classical-v1", 200)
    assert raised.value.code == "PROFILE_MISMATCH"


def test_curl_argv_uses_fixed_tls_policy_and_keeps_credentials_out_of_argv() -> None:
    argv = _curl_argv(
        binary=Path("/locked/oqs-curl"),
        profile_id="tls-hybrid-v1",
        url="https://localhost:21443/api/pqc/v1/bank/verify-packet",
        ca_file=Path("/private/ca.pem"),
        client_headers=Path("/private/client.headers"),
        payload_file=Path("/private/payload.json"),
        output_dir=Path("/private/calls/one"),
    )
    assert argv[1] == "-q"
    assert argv[argv.index("--curves") + 1] == "X25519MLKEM768"
    assert argv[argv.index("--tls13-ciphers") + 1] == "TLS_AES_128_GCM_SHA256"
    assert argv[argv.index("--tls-max") + 1] == "1.3"
    assert "--http1.1" in argv
    assert argv[argv.index("--noproxy") + 1] == "*"
    assert argv[argv.index("--proxy") + 1] == ""
    assert "--max-redirs" in argv and "--max-time" in argv and "--retry" not in argv
    assert "--insecure" not in argv and "-k" not in argv and "-L" not in argv
    assert "Authorization: Bearer secret" not in " ".join(argv)


@pytest.mark.skipif(os.name != "posix", reason="private transport mode checks require Linux permissions")
def test_curl_uses_private_snapshot_after_source_replacement(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    runtime.chmod(0o700)
    source = runtime / "payload.json"
    packet, context, _payload = _packet_and_context()
    original = json.dumps(packet, separators=(",", ":")).encode("utf-8")
    source.write_bytes(original)
    source.chmod(0o600)

    raw_packet, request_size = _read_payload_file(source, runtime)
    assert request_size == len(original)
    checked_packet, _checked_context, _payload_digests = _validate_packet_context(
        raw_packet,
        context,
        "tls-classical-v1",
    )
    assert checked_packet == packet
    replacement = runtime / "replacement.json"
    replacement.write_bytes(b'{"replacement":"changed after validation"}')
    replacement.chmod(0o600)
    os.replace(replacement, source)

    call_dir = runtime / "transport" / "calls" / "one"
    call_dir.mkdir(parents=True, mode=0o700)
    call_dir.chmod(0o700)
    snapshot = _write_request_snapshot(raw_packet, call_dir)
    argv = _curl_argv(
        binary=Path("/locked/oqs-curl"),
        profile_id="tls-classical-v1",
        url="https://localhost:20443/api/pqc/v1/bank/verify-packet",
        ca_file=Path("/private/ca.pem"),
        client_headers=Path("/private/client.headers"),
        payload_file=snapshot,
        output_dir=call_dir,
    )

    snapshot_info = snapshot.stat(follow_symlinks=False)
    assert argv[argv.index("--data-binary") + 1] == "@" + str(snapshot)
    assert source.read_bytes() == b'{"replacement":"changed after validation"}'
    assert snapshot.read_bytes() == original
    assert stat.S_IMODE(snapshot_info.st_mode) == 0o600
    assert snapshot_info.st_nlink == 1
    with pytest.raises(ContractError, match="private curl output file"):
        _write_request_snapshot(raw_packet, call_dir)

    _cleanup_call_dir(call_dir, runtime)
    assert not snapshot.exists()
    assert not call_dir.exists()


@pytest.mark.skipif(os.name != "posix", reason="private evidence mode checks require Linux permissions")
def test_persistent_evidence_records_public_facts_and_stays_private(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    runtime.chmod(0o700)
    nginx_id = "0123456789abcdef0123456789abcdef"
    raw_stats = _write_out()
    raw_event_line = json.dumps({"nginx_request_id": nginx_id, "status": "409"}, separators=(",", ":")) + "\n"
    event = {
        "nginx_request_id": nginx_id,
        "profile_id": "tls-classical-v1",
        "protocol": "TLSv1.3",
        "group": "X25519",
        "cipher": "TLS_AES_128_GCM_SHA256",
        "connection_id": "7",
        "connection_requests": "1",
        "session_reused": ".",
        "early_data": "0",
        "status": "409",
        "upstream_status": "409",
        "run_id": "",
        "packet_id": "-",
        "client_request_id": "",
        "raw_line": raw_event_line,
        "line_sha256": hashlib.sha256(raw_event_line.encode()).hexdigest(),
    }
    packet, _context, _payload = _packet_and_context()
    request_body = json.dumps(packet, separators=(",", ":")).encode()
    response_body = b"PRIVATE RESPONSE BODY MUST NOT BE PERSISTED"
    observation = {
        "runtime": runtime,
        "packet": packet,
        "request_body": request_body,
        "raw_body": response_body,
        "raw_stats": raw_stats,
        "stats": parse_curl_stats(raw_stats),
        "event": event,
        "nginx_request_id": nginx_id,
        "profile_id": "tls-classical-v1",
        "profile": {"expected_group": "X25519"},
        "certificate": {
            "server_name": "localhost",
            "public_key_type": "ECDSA P-256",
            "server_certificate_der_sha256": "a" * 64,
            "ca_certificate_der_sha256": "b" * 64,
        },
        "operation": "verify-packet",
        "request_size": len(request_body),
        "response_size": len(response_body),
        "timed_out": False,
        "send_possible": True,
    }
    call = PacketCall(
        outcome="CONFIRMED",
        curl_exit_code=0,
        http_status=409,
        verification_result=None,
        error={"error_code": "PROFILE_UNVERIFIED", "message": "public safe error", "field": None},
        evidence_refs=(),
        tls_phase_observed_ms=None,
        timings={"curl": {}},
        request_bytes=len(request_body),
        response_bytes=len(response_body),
    )

    record_and_name = _persistent_record(observation, call)
    assert record_and_name is not None
    record, name = record_and_name
    assert name == f"bank-verify-{nginx_id}.json"
    assert record["identities"] == {
        "request_id": REQUEST_ID,
        "run_id": RUN_ID,
        "packet_id": PACKET_ID,
        "client_request_id": REQUEST_ID,
        "nginx_request_id": nginx_id,
    }
    assert record["native_bank_journal_controlled_ref"] == f"bank-verify-{nginx_id}"
    assert record["transport"]["request_body_sha256"] == hashlib.sha256(request_body).hexdigest()
    assert record["transport"]["response_body_sha256"] == hashlib.sha256(response_body).hexdigest()
    assert record["curl_write_out"]["raw_json"] == raw_stats.decode("ascii")
    assert record["tls"]["trusted_access_event"]["raw_line"] == raw_event_line
    assert record["tls"]["packet_identity_correlation"] == "incomplete"
    assert record["bank_verification_claim"] == "not_asserted_by_transport"

    reference = _persist_public_evidence(runtime, record, name)
    evidence_file = runtime / "evidence" / name
    file_info = evidence_file.stat(follow_symlinks=False)
    content = evidence_file.read_bytes()
    assert reference == {"controlled_name": name, "sha256": hashlib.sha256(content).hexdigest()}
    assert stat.S_IMODE(file_info.st_mode) == 0o600
    assert file_info.st_nlink == 1
    assert response_body not in content
    assert b"PRIVATE RESPONSE BODY" not in content
    with pytest.raises(FileExistsError):
        _persist_public_evidence(runtime, record, name)


@pytest.mark.skipif(os.name != "posix", reason="private evidence mode checks require Linux permissions")
def test_persistent_evidence_rejects_oversize_records_and_symlink_directory(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    runtime.chmod(0o700)
    with pytest.raises(ContractError, match="64 KiB"):
        _persist_public_evidence(runtime, {"large": "x" * (64 * 1024)}, "p05-test.json")

    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    outside.chmod(0o700)
    (runtime / "evidence").rmdir()
    (runtime / "evidence").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ContractError, match="canonical"):
        _persist_public_evidence(runtime, {"safe": True}, "p05-test.json")
