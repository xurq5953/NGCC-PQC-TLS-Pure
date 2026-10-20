"""Main-owned source for shared contract definitions; emits deterministic JSON."""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[2]
ERRORS = {
    "INVALID_JSON": (422, 2), "DUPLICATE_JSON_KEY": (422, 2), "SCHEMA_INVALID": (422, 2),
    "UNKNOWN_FIELD": (422, 2), "INVALID_ENCODING": (422, 2), "INVALID_BASE64": (422, 2),
    "INVALID_ID": (422, 2), "INVALID_AMOUNT": (422, 2), "INVALID_PURPOSE": (422, 2),
    "LIMIT_EXCEEDED": (413, 2), "TRAILING_BYTES": (422, 2), "KEY_REF_INVALID": (422, 2),
    "DATASET_NOT_FROZEN": (409, 2), "DATASET_CONFLICT": (409, 2), "CONTENT_CONFLICT": (409, 2),
    "RUN_CONTEXT_MISMATCH": (409, 2), "RUN_NOT_FOUND": (409, 2), "UNAUTHORIZED": (403, 2),
    "PROFILE_MISMATCH": (409, 2), "PROFILE_UNVERIFIED": (409, 3), "TLS_CERTIFICATE_ERROR": (502, 4),
    "TLS_HANDSHAKE_FAILED": (502, 4), "TLS_TRANSPORT_ERROR": (502, 4), "NATIVE_INPUT_INVALID": (422, 2),
    "NATIVE_UNAVAILABLE": (409, 3), "NATIVE_FAILURE": (500, 4), "NATIVE_TIMEOUT": (504, 4),
    "IMPLEMENTATION_UNAVAILABLE": (409, 3), "IMPLEMENTATION_UNVERIFIED": (409, 3),
    "CPU_INCOMPATIBLE": (409, 3), "UNKNOWN_IMPLEMENTATION": (422, 3), "NOT_BUILT": (409, 3),
    "NOT_DECLARED": (409, 3), "SELFTEST_FAILED": (409, 3), "SOURCE_UNVERIFIED": (409, 3),
    "NOT_MEASURED": (200, 0), "CANCELLED": (200, 0), "RECOVERY_REQUIRED": (409, 4),
    "HTTP_ERROR": (502, 4), "CONTROL_API_ERROR": (400, 2), "RESULT_INCOMPLETE": (502, 4),
    "INVALID_STATE_TRANSITION": (409, 2), "RUN_ALREADY_ACTIVE": (409, 2),
    "SIGNATURE_INVALID": (200, 0), "PACKET_SYNTAX_INVALID": (422, 2), "INTERNAL_ERROR": (500, 4),
    "DB_UNAVAILABLE": (503, 4),
    **{code: (409, 2) for code in ("DATASET_IN_USE", "DATASET_DELETED", "EXPERIMENT_NOT_FOUND", "EMPTY_SELECTION", "INVALID_EXPERIMENT_SELECTION", "EXPERIMENT_LIMIT_EXCEEDED", "PREVIEW_STALE", "IDEMPOTENCY_CONFLICT")},
}


def ref(name):
    return {"$ref": "#/$defs/" + name}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def obj(properties, optional=(), description=""):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": [name for name in properties if name not in optional], "description": description}


def definitions():
    enums = {
        "algorithm_kind": ["signature", "kem"], "backend": ["openssl", "liboqs", "external_executable"],
        "operation": ["keygen", "sign_batch", "verify_batch", "kem_roundtrip", "benchmark"],
        "implementation": ["ref", "avx2", "auto", "unknown"], "signature_length_mode": ["fixed", "variable"],
        "dataset_state": ["DRAFT", "FROZEN"],
        "run_state": ["QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING", "COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"],
        "item_state": ["PENDING", "ACCEPTED", "REJECTED", "NOT_SENT", "UNKNOWN"],
        "attempt_state": ["SENT", "CONFIRMED", "TRANSPORT_FAILED", "UNKNOWN"],
        "display_mode": ["realtime", "history"],
        "event_type": ["STATE_CHANGED", "PACKET_SENT", "ITEM_RESULT", "ATTEMPT_RESULT", "CANCEL_REQUESTED", "RECOVERY_REQUIRED", "FINAL_RESULT", "ERROR"],
        "actual_group": ["X25519", "X25519MLKEM768"],
    }
    result = {name: {"type": "string", "enum": values} for name, values in enums.items()}
    result.update({
        "schema_version": {"type": "string", "const": "1.0.0"},
        "uuid": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"},
        "algorithm_id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,63}$"},
        "entity_id": {"type": "string", "pattern": "^[\\x21-\\x7e]{1,64}$", "description": "Printable ASCII test identifier, never a path or real customer identifier"},
        "controlled_ref": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", "x-no-dotdot": True,
                           "description": "Server-owned reference token; resolve only in the controlled reference map, never as an arbitrary path"},
        "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "timestamp": {"type": "string", "format": "date-time"},
        "reason_code": nullable({"type": "string", "enum": list(ERRORS)}),
        "amount_fen": {"type": "integer", "minimum": 1, "maximum": 10**12},
        "purpose": {"type": "string", "minLength": 1, "pattern": "^[^\\u0000\\r\\n]+$", "x-utf8-max-bytes": 256, "x-nfc": True},
        "payload_b64": {"type": "string", "maxLength": 5464, "x-base64-max-bytes": 4096},
        "signature_b64": {"type": "string", "maxLength": 1398104, "x-base64-max-bytes": 1048576},
        "count": {"type": "integer", "minimum": 0, "maximum": 1000},
        "compute_ns": nullable({"type": "integer", "minimum": 0}),
        "observed_ms": nullable({"type": "number", "minimum": 0}),
        "error": obj({"error_code": {"type": "string", "enum": list(ERRORS)}, "message": {"type": "string", "maxLength": 512}, "field": nullable({"type": "string", "maxLength": 128})}),
    })
    result["algorithm_selection"] = obj({name: ref("algorithm_id") for name in ("algorithm_id", "parameter_set_id", "implementation_id")})
    result["payment"] = obj({"payment_id": ref("entity_id"), "payer_id": ref("entity_id"), "payee_id": ref("entity_id"),
                             "amount_fen": ref("amount_fen"), "currency": {"type": "string", "const": "CNY"}, "purpose": ref("purpose")})
    result["counts"] = obj({name: ref("count") for name in ("total", "accepted", "rejected", "not_sent", "unknown", "pending")} | {"duplicate_attempts": {"type": "integer", "minimum": 0}})
    result["timing_reasons"] = obj({name: ref("reason_code") for name in ("sign_compute_ns", "verify_compute_ns", "native_wall_ms", "batch_elapsed_ms", "tls_phase_observed_ms")})
    result["compute_timing_reasons"] = obj({name: ref("reason_code") for name in ("sign_compute_ns", "verify_compute_ns")})
    result["timings"] = obj({"sign_compute_ns": ref("compute_ns"), "verify_compute_ns": ref("compute_ns"),
                             "native_wall_ms": ref("observed_ms"), "batch_elapsed_ms": ref("observed_ms"),
                             "tls_phase_observed_ms": ref("observed_ms"), "reason_codes": ref("timing_reasons")})
    result["item_result"] = obj({"payment_id": ref("entity_id"), "state": ref("item_state"), "valid": nullable({"type": "boolean"}),
                                 "duplicate": {"type": "boolean"}, "reason_code": ref("reason_code"), "payload_digest": nullable(ref("sha256"))})
    result["attempt"] = obj({"attempt_id": ref("uuid"), "run_id": ref("uuid"), "packet_id": ref("uuid"), "request_id": ref("uuid"),
                             "state": ref("attempt_state"), "duplicate": {"type": "boolean"},
                             "payment_ids": {"type": "array", "items": ref("entity_id"), "minItems": 1, "maxItems": 100, "uniqueItems": True},
                             "started_at": ref("timestamp"), "ended_at": nullable(ref("timestamp")), "reason_code": ref("reason_code"),
                             "http_status": nullable({"type": "integer", "minimum": 100, "maximum": 599})})
    result["gateway_context"] = obj({"request_id": ref("uuid"), "nginx_request_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                                     "tls_profile_id": ref("algorithm_id"), "tls_version": {"const": "TLSv1.3", "type": "string"},
                                     "actual_group": ref("actual_group"), "cipher": {"type": "string", "const": "TLS_AES_128_GCM_SHA256"},
                                     "connection_id": ref("entity_id"), "connection_requests": {"type": "integer", "const": 1},
                                     "session_reused": {"type": "boolean", "const": False}, "early_data": {"type": "boolean", "const": False},
                                     "gateway_auth_ref": ref("controlled_ref")}, description="Trusted internal object after source/credential checks, never accepted from browser JSON")
    return result


def main():
    destination = ROOT / "contracts/v1"
    destination.mkdir(parents=True, exist_ok=True)
    defs = {"$schema": "https://json-schema.org/draft/2020-12/schema", "schema_version": "1.0.0",
            "description": "Shared definitions. Generated deterministically by tools/contracts/define_common.py; object schemas reference these names.", "$defs": definitions()}
    (destination / "defs.json").write_text(json.dumps(defs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destination / "errors.json").write_text(json.dumps({code: {"bank_http_status": http, "native_exit_code": native,
        "control_wrapper_code": "4400" if http >= 400 else "0000"} for code, (http, native) in ERRORS.items()}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
