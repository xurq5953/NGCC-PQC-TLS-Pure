"""P05 formal TLS and single-payment acceptance gates.

The network cases use the frozen OQS curl binary, private TLS gateway, and
the bank ASGI boundary. The parser case is deliberately synthetic and cannot
produce evidence for a real TLS or payment request.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import hashlib
import http.client
import importlib.util
import json
import os
import stat
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Framework discovery happens on the first app import; configure this owned
# application before discovery so gates never use the repository's defaults.
_runtime_spec = importlib.util.spec_from_file_location("pqfin_p05_gate_runtime", ROOT / "deploy/pqfin-tls/bank_runtime.py")
_runtime_module = importlib.util.module_from_spec(_runtime_spec)
_runtime_spec.loader.exec_module(_runtime_module)
_runtime_module.configure()

from app.business.pqc.transport import client as transport  # noqa: E402
from profiles.tls import gateway  # noqa: E402
from tests.tls import fixtures  # noqa: E402
from tools.contracts.canonical_encoding import (  # noqa: E402
    CONTEXT_FIELDS,
    decode_payload,
    encode_payload,
    load_json,
)
from tools.contracts.errors import ContractError  # noqa: E402

GATE_IDS = tuple(f"P05-G{index:02d}" for index in range(1, 7))
EXPECTED_GROUPS = {
    "tls-classical-v1": "X25519",
    "tls-hybrid-v1": "X25519MLKEM768",
}
RUNTIME = gateway.RUNTIME


class GateChecks:
    """Count executed assertions and retain only safe, non-secret failures."""

    def __init__(self, gate_id: str) -> None:
        self.gate_id = gate_id
        self.assertions = 0
        self.failures: list[str] = []

    def check(self, condition: Any, label: str) -> None:
        self.assertions += 1
        if not condition:
            self.failures.append(label)
            print(f"FAIL {self.gate_id}: {label}", file=sys.stderr)

    def require(self, condition: Any, label: str) -> None:
        self.check(condition, label)
        if not condition:
            raise GateAbort(label)


class GateAbort(Exception):
    """Stop after a failed required assertion without echoing sensitive data."""


def _private_dir(path: Path) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise RuntimeError("private runtime directory is not canonical")
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("private runtime directory must be owned mode 0700")


def _private_read(path: Path, *, maximum: int = 16 * 1024 * 1024) -> bytes:
    if path.is_symlink() or not path.is_absolute() or path.resolve(strict=True) != path:
        raise RuntimeError("private runtime file is not canonical")
    try:
        path.relative_to(RUNTIME)
    except ValueError as error:
        raise RuntimeError("private runtime file is outside P05 runtime") from error
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > maximum:
            raise RuntimeError("private runtime file has invalid owner, mode, links, or size")
        return source.read(maximum + 1)


def _private_write(path: Path, raw: bytes) -> None:
    try:
        path.relative_to(RUNTIME)
    except ValueError as error:
        raise RuntimeError("private runtime output is outside P05 runtime") from error
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())


def _workdir() -> Path:
    root = RUNTIME / "gate-work"
    if not root.exists():
        root.mkdir(mode=0o700)
    _private_dir(root)
    path = root / uuid.uuid4().hex
    path.mkdir(mode=0o700)
    _private_dir(path)
    return path


def _packet_file(packet: dict[str, Any]) -> Path:
    directory = RUNTIME / "gate-packets"
    if not directory.exists():
        directory.mkdir(mode=0o700)
    _private_dir(directory)
    path = directory / (uuid.uuid4().hex + ".json")
    _private_write(path, json.dumps(packet, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
    return path


def _packet_for(profile_id: str) -> tuple[fixtures.Fixture, dict[str, Any], Path]:
    fixture = fixtures.create_fixture(profile_id)
    packet = fixtures.signed_packet(fixture)
    return fixture, packet, fixtures.packet_file(packet)


def _call_details(call: Any) -> str:
    error = call.error if isinstance(call.error, dict) else {}
    code = error.get("error_code")
    return f"outcome={call.outcome}, http_status={call.http_status}, error_code={code}"


def _require_success(checks: GateChecks, call: Any, *, label: str) -> dict[str, Any]:
    checks.require(
        call.outcome == "CONFIRMED" and call.http_status == 200 and isinstance(call.verification_result, dict),
        f"{label} must return a complete confirmed HTTP 200 verification result ({_call_details(call)})",
    )
    return call.verification_result


def _tls_reference(checks: GateChecks, call: Any, profile_id: str) -> dict[str, Any]:
    reference = next(
        (item for item in call.evidence_refs if item.get("kind") == "tls_observation"),
        None,
    )
    checks.require(isinstance(reference, dict), f"{profile_id} result carries same-request TLS observation")
    assert isinstance(reference, dict)
    checks.require(reference.get("profile_id") == profile_id, f"{profile_id} is the observed profile")
    checks.require(reference.get("actual_group") == EXPECTED_GROUPS[profile_id], f"{profile_id} negotiated its expected group")
    checks.require(reference.get("protocol") == "TLSv1.3", f"{profile_id} negotiated TLS 1.3")
    checks.require(reference.get("cipher") == "TLS_AES_128_GCM_SHA256", f"{profile_id} negotiated the frozen cipher")
    checks.require(reference.get("connection_policy") == "fresh_per_packet", f"{profile_id} used the fresh per-packet policy")
    checks.require(reference.get("server_connection_id") is not None, f"{profile_id} records the server connection ID")
    checks.require(reference.get("client_peer_verified") is True, f"{profile_id} client verified the CA chain")
    checks.require(reference.get("client_hostname_verified") is True, f"{profile_id} client verified localhost")
    return reference


def _gate_g01(checks: GateChecks) -> None:
    for profile_id in EXPECTED_GROUPS:
        fixture, packet, payload = _packet_for(profile_id)
        call = transport.run_packet(profile_id, payload, fixture.context)
        result = _require_success(checks, call, label=profile_id)
        checks.require(
            result["run_id"] == packet["run_id"] and result["packet_id"] == packet["packet_id"] and result["request_id"] == packet["request_id"],
            f"{profile_id} response identities match its submitted packet",
        )
        checks.require(
            len(result["items"]) == 1
            and result["items"][0]["payment_id"] == fixture.records[0]["payment_id"]
            and result["items"][0]["valid"] is True
            and result["verified_count"] == 1
            and result["rejected_count"] == 0,
            f"{profile_id} real C signature verification returns valid=true",
        )
        observation = _tls_reference(checks, call, profile_id)
        checks.require(
            observation.get("run_id") == packet["run_id"]
            and observation.get("packet_id") == packet["packet_id"]
            and observation.get("request_id") == packet["request_id"]
            and observation.get("client_request_id") == packet["request_id"],
            f"{profile_id} TLS observation correlates to the same packet and client request",
        )
        event = gateway.read_access_event(observation["nginx_request_id"])
        checks.require(
            event["run_id"] == packet["run_id"] and event["packet_id"] == packet["packet_id"] and event["client_request_id"] == packet["request_id"],
            f"{profile_id} one trusted Nginx event correlates to the successful packet",
        )


def _profile_config(profile_id: str) -> tuple[dict[str, Any], str, Path, Path, Path, dict[str, Any]]:
    return transport._check_profile(profile_id)


def _set_arg(argv: list[str], name: str, value: str) -> None:
    index = argv.index(name)
    argv[index + 1] = value


def _curl_probe(
    profile_id: str,
    *,
    group: str | None = None,
    ca_file: Path | None = None,
    host: str = "localhost",
    with_auth: bool = False,
    body: bytes = b"{}",
    extra_headers: tuple[str, ...] = (),
    max_time: str = "10",
) -> dict[str, Any]:
    """Run the frozen OQS curl policy with only a gate-controlled fault."""
    _profile, url, binary, client_headers, frozen_ca, _certificate = _profile_config(profile_id)
    call_dir = _workdir()
    payload = call_dir / "request.json"
    if not payload.exists():
        _private_write(payload, body)
    for name in ("body.bin", "response.headers"):
        _private_write(call_dir / name, b"")
    argv = transport._curl_argv(binary, profile_id, url, frozen_ca, client_headers, payload, call_dir)
    _set_arg(argv, "--max-time", max_time)
    if group is not None:
        _set_arg(argv, "--curves", group)
    if ca_file is not None:
        _set_arg(argv, "--cacert", str(ca_file))
    if host != "localhost":
        port = url.split(":", 2)[2].split("/", 1)[0]
        argv[-1] = f"https://{host}:{port}/api/pqc/v1/bank/verify-packet"
    if not with_auth:
        credential = "@" + str(client_headers)
        position = argv.index(credential)
        del argv[position - 1 : position + 1]
    if extra_headers:
        position = argv.index("--data-binary")
        inserted: list[str] = []
        for header in extra_headers:
            inserted.extend(("--header", header))
        argv[position:position] = inserted
    try:
        completed = subprocess.run(
            argv,
            cwd=ROOT,
            env=transport._safe_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=int(max_time) + 5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "http_status": None, "stats": None, "event": None, "body": b"", "timed_out": True}
    stats = None
    try:
        stats = transport.parse_curl_stats(completed.stdout)
    except (ValueError, TypeError):
        pass
    raw_headers = _private_read(call_dir / "response.headers", maximum=1024 * 1024)
    raw_body = _private_read(call_dir / "body.bin", maximum=16 * 1024 * 1024)
    status = None
    request_id = None
    if stats is not None and stats["http_code"] != "000":
        try:
            status, request_id, _safe_headers = transport._parse_response_headers(raw_headers)
        except ValueError:
            pass
    event = gateway.read_access_event(request_id) if request_id is not None else None
    return {
        "exit_code": completed.returncode,
        "http_status": status,
        "request_id": request_id,
        "stats": stats,
        "event": event,
        "body": raw_body,
        "stderr_bytes": len(completed.stderr),
        "timed_out": False,
    }


def _gate_g02(checks: GateChecks) -> None:
    profile_id = "tls-hybrid-v1"
    _profile, _url, _binary, _headers, _ca, _certificate = _profile_config(profile_id)
    wrong_ca = Path("/etc/ssl/certs/ca-certificates.crt")
    checks.require(wrong_ca.is_file(), "frozen Ubuntu runtime provides a valid system CA bundle for the wrong-CA case")
    for label, kwargs in (
        ("wrong CA", {"ca_file": wrong_ca}),
        ("wrong hostname", {"host": "127.0.0.1"}),
        ("disjoint TLS group", {"group": "X25519"}),
    ):
        observed = _curl_probe(profile_id, **kwargs)
        checks.require(observed["exit_code"] not in (None, 0), f"{label} is rejected by the real OQS curl process")
        checks.require(observed["http_status"] is None, f"{label} fails before an HTTP bank response")
        checks.require(
            observed["stats"] is not None and observed["stats"]["http_code"] == "000",
            f"{label} does not fall back to an HTTP success status",
        )


def _run_scope(scope: dict[str, Any]) -> tuple[list[dict[str, Any]], bytes]:
    from app.business.pqc.entrypoint import app as bank_app

    messages: list[dict[str, Any]] = []
    supplied = False

    async def receive() -> dict[str, Any]:
        nonlocal supplied
        if supplied:
            return {"type": "http.request", "body": b"", "more_body": False}
        supplied = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    asyncio.run(bank_app(scope, receive, send))
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return messages, body


def _gate_g03(checks: GateChecks) -> None:
    profile_id = "tls-hybrid-v1"
    fixture, packet, payload = _packet_for(profile_id)
    forged = _curl_probe(
        profile_id,
        with_auth=True,
        body=_private_read(payload),
        extra_headers=(
            "X-PQFIN-Internal-Token: attacker-controlled",
            "X-PQFIN-Request-ID: " + "f" * 32,
            "X-PQFIN-TLS-Profile: tls-classical-v1",
            "X-PQFIN-TLS-Version: TLSv1.2",
            "X-PQFIN-TLS-Group: X25519",
            "X-PQFIN-TLS-Cipher: forged-cipher",
            "X-PQFIN-Connection-ID: 999999",
            "X-PQFIN-Connection-Requests: 99",
            "X-PQFIN-Session-Reused: r",
            "X-PQFIN-Early-Data: 1",
            "X-PQFIN-Run-ID: " + "a" * 36,
            "X-PQFIN-Packet-ID: " + "b" * 36,
            "X-PQFIN-Client-Request-ID: " + "c" * 36,
        ),
    )
    checks.require(forged["http_status"] == 200, "forged external evidence headers do not prevent authenticated packet verification")
    result = load_json(forged["body"])
    checks.require(
        result["run_id"] == packet["run_id"] and result["packet_id"] == packet["packet_id"] and result["request_id"] == packet["request_id"] and result["items"][0]["valid"] is True,
        "bank result comes from the registered packet and real C verification, not forged evidence headers",
    )
    event = forged["event"]
    checks.require(
        isinstance(event, dict)
        and event["profile_id"] == profile_id
        and event["group"] == EXPECTED_GROUPS[profile_id]
        and event["run_id"] == packet["run_id"]
        and event["packet_id"] == packet["packet_id"]
        and event["client_request_id"] == packet["request_id"]
        and event["nginx_request_id"] != "f" * 32,
        "trusted access event contains Nginx and parsed packet facts after overwriting caller headers",
    )

    unauthenticated = _curl_probe(profile_id, with_auth=False)
    checks.require(unauthenticated["http_status"] == 403, "TLS gateway rejects a request with no client credential")
    checks.require(
        isinstance(unauthenticated["event"], dict) and unauthenticated["event"]["profile_id"] == profile_id and unauthenticated["event"]["group"] == EXPECTED_GROUPS[profile_id],
        "unauthenticated request still has its actual TLS profile and group in the access log",
    )

    connection = http.client.HTTPConnection("127.0.0.1", 20999, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/pqc/v1/bank/verify-packet",
            body=b"{}",
            headers={"Content-Type": "application/json"},
        )
        direct = connection.getresponse()
        direct_status = direct.status
        direct.read(4096)
    finally:
        connection.close()
    checks.require(direct_status == 403, "direct private-bank HTTP access without gateway credentials is rejected")

    messages, asgi_body = _run_scope({
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/pqc/v1/bank/verify-packet",
        "raw_path": b"/api/pqc/v1/bank/verify-packet",
        "query_string": b"",
        "headers": [],
        "client": ("203.0.113.10", 43000),
        "server": ("127.0.0.1", 20999),
        "state": {},
    })
    start = next(message for message in messages if message["type"] == "http.response.start")
    checks.require(start["status"] == 403, "synthetic non-loopback ASGI source is rejected by the bank boundary")
    checks.require(load_json(asgi_body)["error_code"] == "UNAUTHORIZED", "non-loopback rejection is explicit UNAUTHORIZED")

    client_headers, token_file = gateway.credential_files()
    client_secret = _private_read(client_headers, maximum=1024).split(b"Bearer ", 1)[1].strip()
    gateway_secret = _private_read(token_file, maximum=1024).strip()
    raw_line = event["raw_line"].encode("utf-8")
    checks.require(client_secret not in raw_line and gateway_secret not in raw_line, "Nginx access evidence contains neither client nor gateway token")


def _direct_bank_call(profile_id: str, packet: dict[str, Any]) -> dict[str, Any]:
    return _curl_probe(profile_id, with_auth=True, body=json.dumps(packet, ensure_ascii=True, separators=(",", ":")).encode("ascii"))


def _response_error(observed: dict[str, Any]) -> dict[str, Any]:
    try:
        return load_json(observed["body"])
    except (ContractError, TypeError, ValueError):
        return {}


def _gate_g04(checks: GateChecks) -> None:
    profile_id = "tls-classical-v1"
    fixture = fixtures.create_fixture(profile_id)
    original = fixtures.signed_packet(fixture)
    wire = original["records"][0]
    payload = base64.b64decode(wire["payload_b64"], validate=True)
    signed_context, record = decode_payload(payload)

    tampered_record = dict(record, amount_fen=record["amount_fen"] + 1)
    amount_packet = copy.deepcopy(original)
    amount_packet["records"][0]["payload_b64"] = base64.b64encode(encode_payload(signed_context, tampered_record)).decode("ascii")
    amount = _direct_bank_call(profile_id, amount_packet)
    amount_result = _response_error(amount)
    checks.require(
        amount["http_status"] == 200
        and isinstance(amount_result.get("items"), list)
        and amount_result["items"][0]["valid"] is False
        and amount_result["items"][0]["reason_code"] == "SIGNATURE_INVALID",
        "tampered amount reaches real C verification and returns valid=false",
    )
    checks.require("verified" not in amount_result, "tampered amount response cannot assert a verified boolean")

    signature_packet = copy.deepcopy(original)
    signature = bytearray(base64.b64decode(wire["signature_b64"], validate=True))
    signature[0] ^= 1
    signature_packet["records"][0]["signature_b64"] = base64.b64encode(signature).decode("ascii")
    signature_observed = _direct_bank_call(profile_id, signature_packet)
    signature_result = _response_error(signature_observed)
    checks.require(
        isinstance(signature_result.get("items"), list) and signature_result["items"][0]["valid"] is False and signature_result["items"][0]["reason_code"] == "SIGNATURE_INVALID",
        "tampered signature reaches real C verification and returns valid=false",
    )
    checks.require("verified" not in signature_result, "tampered signature response cannot assert a verified boolean")

    unknown_context = {key: fixture.context[key] for key in CONTEXT_FIELDS}
    unknown_context["key_id"] = "unknown-" + uuid.uuid4().hex
    unknown_packet = fixtures.signed_packet(fixture, signed_context=unknown_context)
    unknown_observed = _direct_bank_call(profile_id, unknown_packet)
    unknown_error = _response_error(unknown_observed)
    checks.require(
        unknown_observed["http_status"] == 403 and unknown_error.get("error_code") == "UNAUTHORIZED",
        "packet signed under an unregistered key ID is rejected as unauthorized",
    )
    checks.require("verified" not in unknown_error, "unknown-key response cannot assert a verified boolean")

    destination_record = dict(fixture.records[0], amount_fen=fixture.records[0]["amount_fen"] + 1)
    other_fixture = fixtures.create_fixture(profile_id, records=[destination_record])

    # Preserve the original payload and signature bytes for a genuine replay.
    # P02 rejects the outer/payload Run mismatch before the bank route returns
    # a parsed packet, so only the trusted TLS request ID can be correlated.
    replay_packet = copy.deepcopy(original)
    replay_packet["run_id"] = other_fixture.context["run_id"]
    replay_observed = _direct_bank_call(profile_id, replay_packet)
    replay_error = _response_error(replay_observed)
    checks.require(
        replay_observed["http_status"] == 409 and replay_error.get("error_code") == "RUN_CONTEXT_MISMATCH",
        "original signed bytes replayed under another outer Run are rejected by packet binding",
    )
    checks.require("verified" not in replay_error, "pre-routing cross-Run replay cannot assert a verified boolean")
    replay_event = replay_observed.get("event")
    checks.require(
        isinstance(replay_event, dict)
        and replay_observed.get("request_id") == replay_event["nginx_request_id"]
        and replay_event["profile_id"] == profile_id
        and replay_event["protocol"] == "TLSv1.3"
        and replay_event["group"] == EXPECTED_GROUPS[profile_id]
        and replay_event["status"] == "409"
        and replay_event["upstream_status"] == "409"
        and all(replay_event[field] in ("", "-") for field in ("run_id", "packet_id", "client_request_id")),
        "pre-routing cross-Run replay has real TLS correlation and no parsed packet UUIDs",
    )

    # Keep both immutable registrations untouched. The source fixture's real
    # private key signs an envelope bound to the destination Run and key ID,
    # while its source dataset context differs from that registered Run. This
    # is structurally valid, reaches the bank authorization check, and is
    # rejected before the service makes any cryptographic decision.
    cross_context = {key: fixture.context[key] for key in CONTEXT_FIELDS}
    cross_context["run_id"] = other_fixture.context["run_id"]
    cross_context["key_id"] = other_fixture.context["key_id"]
    cross_packet = fixtures.signed_packet(fixture, signed_context=cross_context)
    cross_packet["run_id"] = other_fixture.context["run_id"]
    cross_payload = base64.b64decode(cross_packet["records"][0]["payload_b64"], validate=True)
    cross_signed_context, _cross_record = decode_payload(cross_payload)
    checks.require(
        cross_packet["run_id"] == cross_signed_context["run_id"] == other_fixture.context["run_id"]
        and cross_signed_context["dataset_id"] == fixture.context["dataset_id"]
        and cross_signed_context["dataset_id"] != other_fixture.context["dataset_id"]
        and cross_signed_context["dataset_digest"] == fixture.context["dataset_digest"]
        and cross_signed_context["dataset_digest"] != other_fixture.context["dataset_digest"]
        and cross_signed_context["key_id"] == other_fixture.context["key_id"]
        and fixture.private_key != other_fixture.private_key,
        "cross-context envelope binds the destination Run but is signed by the source fixture key",
    )
    cross_observed = _direct_bank_call(profile_id, cross_packet)
    cross_error = _response_error(cross_observed)
    checks.require(
        cross_observed["http_status"] == 409 and cross_error.get("error_code") == "RUN_CONTEXT_MISMATCH",
        "real cross-context signature is rejected against the immutable destination Run registration",
    )
    checks.require("verified" not in cross_error, "cross-context authorization response cannot assert a verified boolean")

    for label, observation, expected_packet in (
        ("amount", amount, amount_packet),
        ("signature", signature_observed, signature_packet),
        ("unknown key", unknown_observed, unknown_packet),
        ("cross-context", cross_observed, cross_packet),
    ):
        event = observation.get("event") if isinstance(observation, dict) else None
        checks.require(
            isinstance(event, dict)
            and event["group"] == EXPECTED_GROUPS[profile_id]
            and event["run_id"] == expected_packet["run_id"]
            and event["packet_id"] == expected_packet["packet_id"]
            and event["client_request_id"] == expected_packet["request_id"],
            f"{label} negative request used correct TLS and packet correlation",
        )


def _parser_packet() -> tuple[dict[str, Any], dict[str, str]]:
    context = {
        "run_id": "11111111-1111-4111-8111-111111111111",
        "dataset_id": "22222222-2222-4222-8222-222222222222",
        "dataset_digest": "a" * 64,
        "algorithm_id": "ecdsa",
        "parameter_set_id": "p256-sha256",
        "key_id": "key-parser-test",
        "tls_profile_id": "tls-classical-v1",
    }
    payment = {
        "payment_id": "payment-parser-1",
        "payer_id": "enterprise-parser",
        "payee_id": "payee-parser",
        "amount_fen": 101,
        "currency": "CNY",
        "purpose": "parser test payment",
    }
    payload = encode_payload(context, payment)
    packet = {
        "run_id": context["run_id"],
        "packet_id": "33333333-3333-4333-8333-333333333333",
        "request_id": "44444444-4444-4444-8444-444444444444",
        "records": [
            {
                "payment_id": payment["payment_id"],
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "signature_b64": base64.b64encode(b"not-used-by-response-parser").decode("ascii"),
            }
        ],
    }
    return packet, {payment["payment_id"]: hashlib.sha256(payload).hexdigest()}


def _gate_g05(checks: GateChecks) -> None:
    packet, payload_digests = _parser_packet()
    timeout_stats = {"http_code": "000", "size_upload": 0, "time_appconnect": 0.0}
    outcome = transport._failure_outcome(
        curl_started=True,
        exit_code=28,
        timed_out=True,
        stats=timeout_stats,
        header_bytes=b"",
    )
    checks.require(outcome == "UNKNOWN", "timeout after possible send remains UNKNOWN")
    pre_send = transport._failure_outcome(
        curl_started=True,
        exit_code=60,
        timed_out=False,
        stats=None,
        header_bytes=b"",
    )
    checks.require(pre_send == "TRANSPORT_FAILED", "certificate failure before HTTP submission is TRANSPORT_FAILED")

    public_error = transport._parse_public_error({"error_code": "PROFILE_UNVERIFIED", "message": "safe public error", "field": None})
    checks.require(public_error["error_code"] == "PROFILE_UNVERIFIED", "complete HTTP contract error remains a classified public error")

    truncated_headers = b"HTTP/1.1 200 OK\r\nX-PQFIN-Request-ID: " + b"0" * 32 + b"\r\n"
    header_rejected = False
    try:
        transport._parse_response_headers(truncated_headers)
    except ValueError:
        header_rejected = True
    checks.require(header_rejected, "truncated HTTP response headers are rejected")

    truncated_json = b'{"schema_version":"1.0.0","run_id":'
    json_rejected = False
    try:
        load_json(truncated_json)
    except ContractError as error:
        json_rejected = error.code == "INVALID_JSON"
    checks.require(json_rejected, "truncated JSON response body is rejected instead of parsed as success")

    incomplete_result = {
        "schema_version": "1.0.0",
        "run_id": packet["run_id"],
        "packet_id": packet["packet_id"],
        "request_id": packet["request_id"],
        "items": [],
        "verified_count": 0,
        "rejected_count": 0,
    }
    result_rejected = False
    try:
        transport._validate_success_result("verify-packet", incomplete_result, packet, payload_digests)
    except (ContractError, ValueError):
        result_rejected = True
    checks.require(result_rejected, "truncated or cardinality-incomplete verification result is rejected")


def _gate_g06(checks: GateChecks) -> None:
    profile_id = "tls-classical-v1"
    fixture, packet, payload = _packet_for(profile_id)
    call = transport.run_packet(profile_id, payload, fixture.context)
    result = _require_success(checks, call, label="G06 evidence transaction")
    persistent_ref = next(
        (item for item in call.evidence_refs if item.get("kind") == "persistent_packet_evidence"),
        None,
    )
    checks.require(isinstance(persistent_ref, dict), "same request writes a private persistent evidence JSON reference")
    assert isinstance(persistent_ref, dict)
    name = persistent_ref["controlled_name"]
    evidence_path = RUNTIME / "evidence" / name
    evidence_raw = _private_read(evidence_path, maximum=64 * 1024)
    checks.require(hashlib.sha256(evidence_raw).hexdigest() == persistent_ref["sha256"], "private evidence file matches its returned SHA-256")
    evidence = load_json(evidence_raw)
    identities = evidence["identities"]
    checks.require(
        identities["run_id"] == packet["run_id"]
        and identities["packet_id"] == packet["packet_id"]
        and identities["request_id"] == packet["request_id"]
        and identities["client_request_id"] == packet["request_id"],
        "persistent evidence identities refer to the same successful packet",
    )
    nginx_id = identities["nginx_request_id"]
    checks.require(isinstance(nginx_id, str) and len(nginx_id) == 32, "persistent evidence stores the separate Nginx request ID")
    observed = evidence["tls"]["observed"]
    checks.require(
        observed["nginx_request_id"] == nginx_id
        and observed["profile_id"] == profile_id
        and observed["group"] == EXPECTED_GROUPS[profile_id]
        and observed["protocol"] == "TLSv1.3"
        and observed["cipher"] == "TLS_AES_128_GCM_SHA256"
        and observed["connection_requests"] == "1"
        and observed["session_reused"] in ("", ".")
        and observed["early_data"] in ("", "0", "."),
        "persistent evidence records actual fresh TLS 1.3 group, cipher, and connection facts",
    )
    access_ref = evidence["tls"]["trusted_access_event"]
    raw_line = access_ref["raw_line"].encode("utf-8")
    checks.require(hashlib.sha256(raw_line).hexdigest() == access_ref["sha256"], "embedded raw Nginx log line matches its hash")
    access = gateway.read_access_event(nginx_id)
    checks.require(access["raw_line"].encode("utf-8") == raw_line, "persistent evidence line is the exact trusted Nginx event")
    checks.require(
        access["run_id"] == packet["run_id"] and access["packet_id"] == packet["packet_id"] and access["client_request_id"] == packet["request_id"],
        "raw access log identities match the response and packet",
    )

    journal_ref = evidence["native_bank_journal_controlled_ref"]
    expected_journal_ref = "bank-verify-" + nginx_id
    checks.require(journal_ref == expected_journal_ref, "transport evidence points to the native bank journal by Nginx request ID")
    from app.business.pqc.bank_transport.storage import BANK_ROOT

    journal_raw = _private_read(BANK_ROOT / "evidence" / (expected_journal_ref + ".json"), maximum=4 * 1024 * 1024)
    journal = load_json(journal_raw)
    gateway_context = journal["gateway_context"]
    checks.require(
        journal["run_id"] == packet["run_id"] and journal["packet_id"] == packet["packet_id"] and journal["request_id"] == packet["request_id"] and gateway_context["nginx_request_id"] == nginx_id,
        "native bank journal and public transport evidence share the same request/run/packet identities",
    )
    checks.require(
        journal["decisions"][0]["payment_id"] == result["items"][0]["payment_id"] and journal["decisions"][0]["valid"] is True and result["items"][0]["valid"] is True,
        "native journal decision and transport verification response agree",
    )

    certificate = gateway.certificate_metadata()
    certificate_facts = evidence["tls"]["certificate_public_facts"]
    checks.require(
        certificate_facts["server_certificate_der_sha256"] == certificate["server_certificate_der_sha256"]
        and certificate_facts["public_key_type"] == "ECDSA P-256"
        and certificate_facts["server_name"] == "localhost"
        and certificate_facts["handshake_certificate_verify_algorithm"] is None,
        "evidence uses the actual certificate fingerprint and leaves unmeasured CertificateVerify null",
    )
    stats = transport.parse_curl_stats(evidence["curl_write_out"]["raw_json"].encode("ascii"))
    phase = evidence["tls"]["tls_phase_observed_ms"]
    expected_phase = round((stats["time_appconnect"] - stats["time_connect"]) * 1000.0, 6)
    checks.require(
        stats["http_version"] == "1.1"
        and stats["num_connects"] == 1
        and stats["size_upload"] == call.request_bytes
        and stats["size_download"] == call.response_bytes
        and isinstance(phase, (int, float))
        and abs(phase - expected_phase) < 0.000001,
        "fresh-connection curl timing and byte observations match the saved transport result",
    )
    checks.require(
        evidence["tls"]["tls_phase_interpretation"] == "observed TLS phase; not KEM cost" and "KEM" not in evidence["tls"]["tls_phase_time_basis"],
        "cumulative curl timing is labeled as TLS phase and not KEM compute time",
    )
    checks.require(evidence["bank_verification_claim"] == "not_asserted_by_transport", "transport evidence does not claim business acceptance")

    client_headers, gateway_token_path = gateway.credential_files()
    client_secret = _private_read(client_headers, maximum=1024).split(b"Bearer ", 1)[1].strip()
    gateway_secret = _private_read(gateway_token_path, maximum=1024).strip()
    checks.require(
        client_secret not in evidence_raw
        and gateway_secret not in evidence_raw
        and client_secret not in journal_raw
        and gateway_secret not in journal_raw
        and fixture.private_key not in evidence_raw
        and fixture.private_key not in journal_raw,
        "public packet evidence and native journal contain no client token, gateway token, or signing private key",
    )
    checks.require(
        b"Authorization" not in raw_line and client_secret not in raw_line and gateway_secret not in raw_line,
        "same-request Nginx raw access line contains no credentials",
    )


_RUNNERS: dict[str, Callable[[GateChecks], None]] = {
    "P05-G01": _gate_g01,
    "P05-G02": _gate_g02,
    "P05-G03": _gate_g03,
    "P05-G04": _gate_g04,
    "P05-G05": _gate_g05,
    "P05-G06": _gate_g06,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", choices=GATE_IDS, required=True)
    args = parser.parse_args()
    checks = GateChecks(args.gate)
    try:
        _RUNNERS[args.gate](checks)
    except GateAbort:
        pass
    except Exception as error:
        checks.check(False, f"gate stopped safely after {type(error).__name__}")
    if checks.assertions == 0:
        checks.check(False, "required gate did not execute a verifiable assertion")
    result = {
        "gate_id": args.gate,
        "status": "PASS" if not checks.failures else "FAIL",
        "assertions": checks.assertions,
        "skipped": 0,
        "failures": checks.failures,
    }
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
