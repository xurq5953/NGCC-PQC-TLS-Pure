"""Main-owned shared native and sealed-interface contract fragments."""
import json
from pathlib import Path
from .define_common import obj, ref, nullable

ROOT = Path(__file__).resolve().parents[2]


def schemas():
    triple = {name: ref("algorithm_id") for name in ("algorithm_id", "parameter_set_id", "implementation_id")}
    refs = {"type": "array", "items": ref("controlled_ref"), "maxItems": 1000}
    key_refs = obj({"public_key_ref": ref("controlled_ref"), "private_key_ref": ref("controlled_ref")})
    task = obj({"schema_version": ref("schema_version"), "task_id": ref("uuid"), "operation": ref("operation"), **triple,
                "key_ref": nullable(ref("controlled_ref")), "message_refs": refs, "signature_refs": refs,
                "ciphertext_ref": nullable(ref("controlled_ref")), "output_refs": refs,
                "iterations": nullable({"type": "integer", "minimum": 1, "maximum": 10000})},
               description="B07 task. Operation-specific cardinality, availability and ref containment are mandatory service/native assertions.")
    item = obj({"message_ref": nullable(ref("controlled_ref")), "signature_ref": nullable(ref("controlled_ref")),
                "valid": nullable({"type": "boolean"}), "signature_actual_length": nullable({"type": "integer", "minimum": 0, "maximum": 1048576}),
                "buffer_capacity": nullable({"type": "integer", "minimum": 1, "maximum": 1048576}),
                "sign_compute_ns": ref("compute_ns"), "verify_compute_ns": ref("compute_ns"),
                "timing_reasons": ref("compute_timing_reasons"), "reason_code": ref("reason_code")})
    result = obj({"schema_version": ref("schema_version"), "task_id": ref("uuid"), "operation": ref("operation"), **triple,
                  "status": {"type": "string", "enum": ["PROCESSED", "ERROR"]}, "exit_code": {"type": "integer", "enum": [0, 2, 3, 4]},
                  "items": {"type": "array", "items": ref("crypto_result_item"), "maxItems": 1000},
                  "key_refs": nullable(ref("crypto_key_refs")), "shared_secret_match": nullable({"type": "boolean"}),
                  "shared_secret_length": nullable({"type": "integer", "minimum": 1, "maximum": 1048576}),
                  "native_wall_ms": ref("observed_ms"), "native_wall_reason_code": ref("reason_code"), "error": nullable(ref("error"))})
    instruction = obj({"run_id": ref("uuid"), "dataset_id": ref("uuid"), "dataset_digest": ref("sha256"), "payment": ref("payment"),
                       "payload_digest": ref("sha256"), "key_id": ref("entity_id"), "algorithm_id": ref("algorithm_id"),
                       "parameter_set_id": ref("algorithm_id"), "tls_profile_id": ref("algorithm_id")},
                      description="Internal sealed value. This schema is documentation/output only, never an HTTP input constructor.")
    verified = obj({"run_id": ref("uuid"), "packet_id": ref("uuid"), "request_id": ref("uuid"),
                    "instructions": {"type": "array", "items": ref("verified_instruction"), "maxItems": 100},
                    "rejections": {"type": "array", "items": obj({"payment_id": ref("entity_id"), "reason_code": ref("reason_code")}), "maxItems": 100},
                    "gateway_context": ref("gateway_context")})
    event = obj({"schema_version": ref("schema_version"), "task_id": ref("uuid"), "seq": {"type": "integer", "minimum": 0},
                 "event_type": {"type": "string", "enum": ["STARTED", "ITEM_PROCESSED", "RESULT_WRITTEN", "ERROR"]},
                 "item_index": nullable({"type": "integer", "minimum": 0, "maximum": 999}), "reason_code": ref("reason_code")})
    verification_item = obj({"payment_id": ref("entity_id"), "valid": {"type": "boolean"},
                             "reason_code": ref("reason_code"), "payload_digest": ref("sha256")})
    verification_result = obj({"schema_version": ref("schema_version"), "run_id": ref("uuid"), "packet_id": ref("uuid"),
                               "request_id": ref("uuid"), "items": {"type": "array", "items": ref("verification_item"), "minItems": 1, "maxItems": 100},
                               "verified_count": ref("count"), "rejected_count": ref("count")},
                              description="P05 public verification-only response. No business acceptance state or internal gateway credential ref.")
    return {"crypto_task": task, "crypto_result": result, "crypto_key_refs": key_refs, "crypto_result_item": item,
            "verified_instruction": instruction, "verified_packet": verified, "native_event": event,
            "verification_item": verification_item, "verification_result": verification_result}


def examples():
    uid = "11111111-1111-4111-8111-111111111111"
    triple = {"algorithm_id": "ecdsa", "parameter_set_id": "p256-sha256", "implementation_id": "openssl-auto"}
    return {
        "crypto_task": {"schema_version": "1.0.0", "task_id": uid, "operation": "verify_batch", **triple,
                        "key_ref": "registered-public-key", "message_refs": ["original-payload"], "signature_refs": ["invalid-signature-fixture"],
                        "ciphertext_ref": None, "output_refs": [], "iterations": None},
        "crypto_result": {"schema_version": "1.0.0", "task_id": uid, "operation": "verify_batch", **triple,
                          "status": "ERROR", "exit_code": 3, "items": [], "key_refs": None, "shared_secret_match": None,
                          "shared_secret_length": None, "native_wall_ms": None, "native_wall_reason_code": "NATIVE_UNAVAILABLE",
                          "error": {"error_code": "NATIVE_UNAVAILABLE", "message": "Contract example; adapter not yet registered", "field": None}},
    }


if __name__ == "__main__":
    path = ROOT / "contracts/v1/crypto-fragments.json"
    path.write_text(json.dumps({"schemas": schemas(), "examples": examples()}, indent=2) + "\n", encoding="utf-8")
