"""P07 public observations derived from owned P05 transport and bank evidence."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from profiles.tls.gateway import RUNTIME
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError

from . import runtime_files as files

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_TRANSPORT_NAME = re.compile(r"(?:bank-verify-[0-9a-f]{32}|p05-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.json\Z")
_JOURNAL_REF = re.compile(r"bank-verify-[0-9a-f]{32}\Z")


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _finite_positive(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def _missing(reason: Any = None) -> str:
    return reason if isinstance(reason, str) and reason else "NOT_MEASURED"


def _sum_native_item_timing(native_result: Any, name: str) -> tuple[int | None, str | None]:
    if not isinstance(native_result, dict):
        return None, "NOT_MEASURED"
    native_items = native_result.get("items")
    if not isinstance(native_items, list) or not native_items:
        return None, "NOT_MEASURED"
    values: list[int] = []
    missing_reason: str | None = None
    for item in native_items:
        if not isinstance(item, dict):
            return None, "NOT_MEASURED"
        value = item.get(name)
        reasons = item.get("timing_reasons")
        reason = reasons.get(name) if isinstance(reasons, dict) else None
        if type(value) is not int or value <= 0 or reason is not None:
            missing_reason = _missing(reason)
        else:
            values.append(value)
    if missing_reason is not None or len(values) != len(native_items):
        return None, missing_reason or "NOT_MEASURED"
    return sum(values), None


def _native_wall(native_result: Any) -> tuple[float | None, str | None]:
    if not isinstance(native_result, dict):
        return None, "NOT_MEASURED"
    value = native_result.get("native_wall_ms")
    reason = native_result.get("native_wall_reason_code")
    if not _finite_positive(value) or reason is not None:
        return None, _missing(reason)
    return value, None


def compute_sign_timings(result: dict[str, Any]) -> dict[str, Any]:
    """Summarize only measured per-item timings from the controlled sign result.

    Returns ``sign_compute_ns`` as the sum only when every returned native item
    has a measured integer value; otherwise it stays null with a P02 reason.
    ``native_wall_ms`` is copied only from the native result's own timer.
    """
    sign_ns, sign_reason = _sum_native_item_timing(result, "sign_compute_ns")
    native_wall_ms, wall_reason = _native_wall(result)
    if result.get("status") != "PROCESSED" and sign_ns is not None:
        sign_ns = None
        error = result.get("error")
        sign_reason = error.get("error_code") if isinstance(error, dict) else "NATIVE_FAILURE"
    return {
        "sign_compute_ns": sign_ns,
        "native_wall_ms": native_wall_ms,
        "reason_codes": {
            "sign_compute_ns": sign_reason,
            "native_wall_ms": wall_reason,
        },
    }


def observe_packet(run_id: str, packet_call: Any) -> dict[str, Any]:
    """Persist and return one public observation linked to a same-request bank journal.

    The only filesystem names are derived from strict P05 controlled references
    and the frozen RUNTIME root.  The returned record contains no packet body,
    signature bytes, private key, credential, or free-form path.
    """
    files.canonical_run_id(run_id)
    refs = _get(packet_call, "evidence_refs", ())
    if not isinstance(refs, (list, tuple)):
        refs = ()
    transport_refs = [ref for ref in refs if _get(ref, "kind") == "persistent_packet_evidence"]
    if len(transport_refs) > 1:
        raise ContractError("CONTENT_CONFLICT", "PacketCall has ambiguous persistent transport evidence")

    observation: dict[str, Any] = {
        "run_id": run_id,
        "packet_id": None,
        "request_id": None,
        "outcome": _get(packet_call, "outcome"),
        "http_status": _get(packet_call, "http_status"),
        "verify_compute_ns": None,
        "verify_native_wall_ms": None,
        "tls_phase_observed_ms": None,
        "evidence_refs": [],
        "gateway_context": None,
        "actual_implementation": None,
        "certificate_public_key_type": None,
        "certificate_verify_algorithm": None,
        "reason_codes": {
            "verify_compute_ns": "NOT_MEASURED",
            "verify_native_wall_ms": "NOT_MEASURED",
            "tls_phase_observed_ms": "NOT_MEASURED",
            "gateway_context": "NOT_MEASURED",
            "actual_implementation": "NOT_MEASURED",
            "certificate_public_key_type": "NOT_MEASURED",
            "certificate_verify_algorithm": "NOT_MEASURED",
        },
        "transport": None,
    }

    if transport_refs:
        ref = transport_refs[0]
        controlled_name = _get(ref, "controlled_name")
        digest = _get(ref, "sha256")
        if not isinstance(controlled_name, str) or not _TRANSPORT_NAME.fullmatch(controlled_name) or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ContractError("KEY_REF_INVALID", "Packet transport evidence reference is not controlled")
        transport_path = RUNTIME / "evidence" / controlled_name
        transport_raw = files.read(transport_path, 65536)
        if hashlib.sha256(transport_raw).hexdigest() != digest:
            raise ContractError("CONTENT_CONFLICT", "Packet transport evidence digest differs from its reference")
        transport_record = load_json(transport_raw)
        if not isinstance(transport_record, dict) or transport_record.get("evidence_schema") != "p05-transport-evidence-v1":
            raise ContractError("SCHEMA_INVALID", "Packet transport evidence has an unknown schema")
        identities = transport_record.get("identities")
        if not isinstance(identities, dict) or identities.get("run_id") != run_id:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Transport evidence belongs to a different Run")
        packet_id = identities.get("packet_id")
        request_id = identities.get("request_id")
        if not isinstance(packet_id, str) or not isinstance(request_id, str):
            raise ContractError("RESULT_INCOMPLETE", "Transport evidence lacks packet identity")
        verification = _get(packet_call, "verification_result")
        if isinstance(verification, Mapping):
            for key, observed in (("run_id", run_id), ("packet_id", packet_id), ("request_id", request_id)):
                if verification.get(key) != observed:
                    raise ContractError("RUN_CONTEXT_MISMATCH", "PacketCall response and persistent evidence identities differ", key)
        observation["packet_id"] = packet_id
        observation["request_id"] = request_id
        observation["evidence_refs"].append({"kind": "persistent_packet_evidence", "controlled_ref": controlled_name, "sha256": digest})

        transport = transport_record.get("transport")
        tls = transport_record.get("tls")
        curl_record = transport_record.get("curl_write_out")
        if not isinstance(transport, dict) or not isinstance(tls, dict) or not isinstance(curl_record, dict):
            raise ContractError("SCHEMA_INVALID", "Transport evidence is missing public transport observations")
        observation["transport"] = {
            "operation": transport_record.get("operation"),
            "profile_id": transport_record.get("profile_id"),
            "outcome": transport.get("outcome"),
            "curl_exit_code": transport.get("curl_exit_code"),
            "http_status": transport.get("http_status"),
            "request_bytes": transport.get("request_bytes"),
            "response_bytes": transport.get("response_bytes"),
            "request_body_sha256": transport.get("request_body_sha256"),
            "response_body_sha256": transport.get("response_body_sha256"),
            "tls": deepcopy(tls),
            "curl_write_out": {
                "sha256": curl_record.get("sha256"),
                "parse_status": curl_record.get("parse_status"),
            },
        }
        phase = tls.get("tls_phase_observed_ms")
        if _finite_positive(phase) and transport_record.get("operation") == "packets":
            observation["tls_phase_observed_ms"] = phase
            observation["reason_codes"]["tls_phase_observed_ms"] = None
        certificate = tls.get("certificate_public_facts")
        if isinstance(certificate, dict):
            public_key_type = certificate.get("public_key_type")
            verify_algorithm = certificate.get("handshake_certificate_verify_algorithm")
            if isinstance(public_key_type, str) and public_key_type:
                observation["certificate_public_key_type"] = public_key_type
                observation["reason_codes"]["certificate_public_key_type"] = None
            if isinstance(verify_algorithm, str) and verify_algorithm:
                observation["certificate_verify_algorithm"] = verify_algorithm
                observation["reason_codes"]["certificate_verify_algorithm"] = None

        journal_ref = transport_record.get("native_bank_journal_controlled_ref")
        nginx_id = identities.get("nginx_request_id")
        expected_ref = "bank-verify-" + nginx_id if isinstance(nginx_id, str) and re.fullmatch(r"[0-9a-f]{32}", nginx_id) else None
        if isinstance(journal_ref, str) and _JOURNAL_REF.fullmatch(journal_ref) and journal_ref == expected_ref:
            journal_path = RUNTIME / "bank" / "evidence" / (journal_ref + ".json")
            try:
                journal_raw = files.read(journal_path, 4 * 1024 * 1024)
            except FileNotFoundError:
                journal_raw = None
            if journal_raw is not None:
                journal = load_json(journal_raw)
                if not isinstance(journal, dict) or journal.get("run_id") != run_id or journal.get("packet_id") != packet_id or journal.get("request_id") != request_id:
                    raise ContractError("RUN_CONTEXT_MISMATCH", "Bank journal does not match the transport request")
                gateway_context = journal.get("gateway_context")
                if not isinstance(gateway_context, dict) or gateway_context.get("request_id") != request_id or gateway_context.get("nginx_request_id") != nginx_id:
                    raise ContractError("RUN_CONTEXT_MISMATCH", "Bank gateway context does not match the transport request")
                observation["gateway_context"] = deepcopy(gateway_context)
                observation["reason_codes"]["gateway_context"] = None
                observation["evidence_refs"].append({
                    "kind": "native_bank_journal",
                    "controlled_ref": journal_ref,
                    "sha256": hashlib.sha256(journal_raw).hexdigest(),
                })
                native_result = journal.get("native_result")
                if isinstance(native_result, dict) and native_result.get("operation") == "verify_batch":
                    verify_ns, verify_reason = _sum_native_item_timing(native_result, "verify_compute_ns")
                    verify_wall_ms, wall_reason = _native_wall(native_result)
                    observation["verify_compute_ns"] = verify_ns
                    observation["verify_native_wall_ms"] = verify_wall_ms
                    observation["reason_codes"]["verify_compute_ns"] = verify_reason
                    observation["reason_codes"]["verify_native_wall_ms"] = wall_reason
                # P05 journals do not persist the native runner's selected REF/AVX2
                # dispatch proof.  Never infer it from the requested triple.

    _append_observation(run_id, observation)
    return observation


def _append_observation(run_id: str, observation: dict[str, Any]) -> None:
    """Atomically append one compact public observation to the Run artifact."""
    from . import runtime_files as files

    path = files.run_directory(run_id) / "observations.json"
    try:
        current = load_json(files.read(path, 16 * 1024 * 1024))
    except FileNotFoundError:
        current = []
    if not isinstance(current, list):
        raise ContractError("CONTENT_CONFLICT", "Stored observations artifact is not a list")
    packet_id = observation.get("packet_id")
    request_id = observation.get("request_id")
    if packet_id is not None and request_id is not None:
        for existing in current:
            if isinstance(existing, dict) and existing.get("packet_id") == packet_id and existing.get("request_id") == request_id:
                if existing == observation:
                    return
                raise ContractError("CONTENT_CONFLICT", "A packet observation is immutable once published")
    current.append(deepcopy(observation))
    files.publish_json(path, current)
