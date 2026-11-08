"""Thread CPU observations, separate from the legacy TLS wall-clock trace."""

from __future__ import annotations

import re
from pathlib import Path

from .stage_trace import OPERATIONS

FIELDS = {
    "kem_keygen_cpu_ns": ("client", "keygen"),
    "kem_encaps_cpu_ns": ("server", "encaps"),
    "kem_decaps_cpu_ns": ("client", "decaps"),
    "tls_certverify_sign_cpu_ns": ("server", "sign"),
    "tls_certverify_verify_cpu_ns": ("client", "verify"),
}
HYBRID_FIELDS = {
    "hybrid_keygen_cpu_ns": ("client", "keygen"),
    "hybrid_encaps_cpu_ns": ("server", "encaps"),
    "hybrid_decaps_cpu_ns": ("client", "decaps"),
}
ALL_FIELDS = {**FIELDS, **HYBRID_FIELDS}
TRACE = re.compile(rb"^NGCC_CPU1 ([0-9a-f]{64}) (client|server) ([01]) ([012])((?: [0-9]{1,20}){12})$", re.MULTILINE)


def unavailable(packet: dict, profile: dict, reason: str = "not_instrumented") -> dict:
    fields = ALL_FIELDS if profile.get("tls_mode") == "hybrid" else FIELDS
    return {
        "schema_version": "tls-crypto-cpu-v1",
        "source": "instrumented_tls_handshake",
        "clock": "CLOCK_THREAD_CPUTIME_ID",
        "scope": "eal_operation_boundary" if profile.get("tls_backend_id") == "openhitls" else "evp_operation_boundary",
        "kem_scope": "hybrid_combined" if profile.get("tls_mode") == "hybrid" else "pure_pqc",
        "trace_status": reason,
        "handshake_trace_id": None,
        "identity": {key: packet.get(key) for key in ("group_id", "case_id", "repeat_index", "request_id")},
        "backend": profile.get("tls_backend_id"),
        "algorithms": {"kem": profile.get("key_establishment_id"), "signature": profile.get("tls_authentication_id"), "group": profile.get("expected_group")},
        "implementations": {"kem": profile.get("kem_implementation"), "signature": profile.get("signature_implementation")},
        "client": {key: None for key, (role, _) in fields.items() if role == "client"},
        "server": {key: None for key, (role, _) in fields.items() if role == "server"},
        "operation_counts": {},
        "missing_reasons": dict.fromkeys(fields, reason),
    }


def connection_cpu(client: bytes, server: bytes, packet: dict, profile: dict) -> dict:
    result = unavailable(packet, profile)
    local = list(TRACE.finditer(client))
    if not local:
        return result
    identities = {row[1] for row in local}
    if len(identities) != 1 or any(row[2] != b"client" for row in local):
        return unavailable(packet, profile, "ambiguous_connection")
    identity = next(iter(identities))
    peer = [row for row in TRACE.finditer(server) if row[1] == identity]
    if not peer or any(row[2] != b"server" for row in peer):
        return unavailable(packet, profile, "peer_trace_missing")
    if any(sum(row[3] == b"1" for row in rows) != 1 or rows[-1][3] != b"1" for rows in (local, peer)):
        return unavailable(packet, profile, "incomplete_or_duplicate_handshake")
    if any(row[4] == b"2" for row in (*local, *peer)):
        return unavailable(packet, profile, "async_execution_not_supported")
    if any(row[4] != b"0" for row in (*local, *peer)):
        return unavailable(packet, profile, "clock_error")
    result.update(trace_status="verified", handshake_trace_id=identity.decode("ascii"))
    totals = {}
    for role, rows in (("client", local), ("server", peer)):
        vectors = [list(map(int, row[5].split())) for row in rows]
        totals[role] = {op: (sum(v[2 * i] for v in vectors), sum(v[2 * i + 1] for v in vectors)) for i, op in enumerate(OPERATIONS)}
    fields = ALL_FIELDS if profile.get("tls_mode") == "hybrid" else FIELDS
    for key, (role, op) in fields.items():
        count, ns = totals[role][op]
        # The EVP boundary of a hybrid operation includes classical work.
        if key.startswith("kem_") and profile.get("tls_mode") != "pure_pqc":
            result["missing_reasons"][key] = "hybrid_pqc_component_not_isolated"
        elif count != 1:
            result["missing_reasons"][key] = "operation_not_observed" if count == 0 else "multiple_operations_not_isolated"
        else:
            result[role][key] = str(ns)
            result["operation_counts"][key] = count
            del result["missing_reasons"][key]
    return result


def read_cpu(client: bytes, server_log: Path, packet: dict, profile: dict) -> dict:
    if b"NGCC_CPU1 " not in client:
        return unavailable(packet, profile)
    try:
        with server_log.open("rb") as source:
            source.seek(max(0, source.seek(0, 2) - 262144))
            return connection_cpu(client, source.read(262144), packet, profile)
    except OSError:
        return unavailable(packet, profile, "peer_trace_unreadable")


def verified_value(sample: dict, key: str) -> str | None:
    trace = sample.get("tls_crypto_cpu") or {}
    role, _ = ALL_FIELDS[key]
    value = (trace.get(role) or {}).get(key)
    if (
        sample.get("status") == "success"
        and trace.get("schema_version") == "tls-crypto-cpu-v1"
        and trace.get("source") == "instrumented_tls_handshake"
        and trace.get("clock") == "CLOCK_THREAD_CPUTIME_ID"
        and trace.get("scope") in {"evp_operation_boundary", "eal_operation_boundary"}
        and trace.get("trace_status") == "verified"
        and re.fullmatch(r"[0-9a-f]{64}", trace.get("handshake_trace_id") or "")
        and all(trace.get("identity", {}).get(field) == sample.get(field) and sample.get(field) is not None for field in ("group_id", "case_id", "repeat_index", "request_id"))
        and key not in trace.get("missing_reasons", {})
        and trace.get("operation_counts", {}).get(key) == 1
        and type(value) is str
        and re.fullmatch(r"(?:0|[1-9][0-9]{0,23})", value)
    ):
        return value
    return None
