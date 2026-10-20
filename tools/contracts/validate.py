"""Single production validation entry for contract 1.0.0.

Shape validation does not establish cryptographic validity or availability.
Runtime callers supply a manifest and effective registry before execution.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any

from .canonical_encoding import load_json, validate_payment
from .errors import ContractError
from .schema_validation import validate_instance, validate_schema_bundle

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts/v1/schema.json"


def load_bundle() -> dict:
    bundle = load_json(SCHEMA_PATH.read_bytes())
    validate_schema_bundle(bundle)
    return bundle


def _require(condition: bool, code: str, message: str, field: str | None = None):
    if not condition:
        raise ContractError(code, message, field)


def _timing(value, reason, field):
    _require((value is None) == (reason is not None), "RESULT_INCOMPLETE",
             "unmeasured timings require a reason; measured timings require null reason", field)


def _task(task: dict, manifest: dict | None):
    op = task["operation"]
    messages, signatures = task["message_refs"], task["signature_refs"]
    _require(len(set(task["output_refs"])) == len(task["output_refs"]), "CONTENT_CONFLICT",
             "output references must be unique", "output_refs")
    inputs = set(messages + signatures + [ref for ref in (task["key_ref"], task["ciphertext_ref"]) if ref is not None])
    _require(not inputs.intersection(task["output_refs"]), "CONTENT_CONFLICT", "output references cannot overwrite inputs", "output_refs")
    _require(task["iterations"] is not None if op == "benchmark" else task["iterations"] is None,
             "NATIVE_INPUT_INVALID", "iterations applies only to benchmark", "iterations")
    if op == "keygen":
        _require(not messages and not signatures and task["key_ref"] is None and task["ciphertext_ref"] is None,
                 "NATIVE_INPUT_INVALID", "keygen has no input key/message/signature/ciphertext")
        _require(len(task["output_refs"]) == 2, "NATIVE_INPUT_INVALID", "keygen requires public and private outputs", "output_refs")
    elif op in {"sign_batch", "verify_batch"}:
        _require(bool(messages) and task["key_ref"] is not None and task["ciphertext_ref"] is None,
                 "NATIVE_INPUT_INVALID", "signature batches require messages and a key")
        if op == "sign_batch":
            _require(not signatures and len(task["output_refs"]) == len(messages), "NATIVE_INPUT_INVALID",
                     "sign_batch requires one signature output per message")
        else:
            _require(len(signatures) == len(messages) and not task["output_refs"], "NATIVE_INPUT_INVALID",
                     "verify_batch requires one input signature per message and no binary outputs")
    elif op == "kem_roundtrip":
        _require(not messages and not signatures and len(task["output_refs"]) <= 1, "NATIVE_INPUT_INVALID",
                 "kem_roundtrip has no signature messages and at most one ciphertext output")
        _require(task["ciphertext_ref"] is None or task["key_ref"] is not None, "NATIVE_INPUT_INVALID",
                 "external ciphertext requires its registered key pair", "ciphertext_ref")
    elif op == "benchmark":
        _require(not messages and not signatures and task["key_ref"] is None and task["ciphertext_ref"] is None
                 and not task["output_refs"], "NATIVE_INPUT_INVALID", "benchmark uses internal ephemeral fixtures")
    if manifest is not None:
        triple = ("algorithm_id", "parameter_set_id", "implementation_id")
        _require(all(task[k] == manifest[k] for k in triple), "UNKNOWN_IMPLEMENTATION", "task triple differs from manifest")
        _require(op in manifest["operations"], "NATIVE_INPUT_INVALID", "operation is not declared", "operation")
        _require(not (manifest["kind"] == "kem" and op in {"sign_batch", "verify_batch"}), "NATIVE_INPUT_INVALID",
                 "KEM cannot sign payments", "operation")
        _require(not (manifest["kind"] == "signature" and op == "kem_roundtrip"), "NATIVE_INPUT_INVALID",
                 "signature registration cannot execute KEM", "operation")


def _result(result: dict, manifest: dict | None, task: dict | None):
    processed = result["status"] == "PROCESSED"
    _require((result["exit_code"] == 0) == processed and (result["error"] is None) == processed,
             "RESULT_INCOMPLETE", "status, exit code and error disagree")
    if not processed:
        registry = load_json((ROOT / "contracts/v1/errors.json").read_bytes())
        expected_exit = registry[result["error"]["error_code"]]["native_exit_code"]
        _require(expected_exit == result["exit_code"], "RESULT_INCOMPLETE", "error category and native exit code disagree")
    if manifest is not None:
        _require(all(result[name] == manifest[name] for name in ("algorithm_id", "parameter_set_id", "implementation_id")),
                 "UNKNOWN_IMPLEMENTATION", "result triple differs from manifest")
        _require(result["operation"] in manifest["operations"], "NATIVE_INPUT_INVALID", "result operation is not declared")
    if task is not None:
        _require(all(result[name] == task[name] for name in ("schema_version", "task_id", "operation", "algorithm_id", "parameter_set_id", "implementation_id")),
                 "RESULT_INCOMPLETE", "result identity differs from the submitted task")
        if task["operation"] in {"sign_batch", "verify_batch"}:
            expected_count = len(task["message_refs"])
            _require(len(result["items"]) == expected_count if processed else len(result["items"]) <= expected_count,
                     "RESULT_INCOMPLETE", "result cardinality differs from submitted batch")
            for index, item in enumerate(result["items"]):
                refs = task["output_refs"] if task["operation"] == "sign_batch" else task["signature_refs"]
                _require(item["message_ref"] == task["message_refs"][index] and item["signature_ref"] == refs[index],
                         "RESULT_INCOMPLETE", "result input/output references differ from submitted task")
    _timing(result["native_wall_ms"], result["native_wall_reason_code"], "native_wall_ms")
    if result["operation"] != "kem_roundtrip":
        _require(result["shared_secret_match"] is None and result["shared_secret_length"] is None,
                 "RESULT_INCOMPLETE", "only KEM reports secret match/length")
    elif processed:
        _require(type(result["shared_secret_match"]) is bool and type(result["shared_secret_length"]) is int,
                 "RESULT_INCOMPLETE", "processed KEM requires match and actual secret length")
    for index, item in enumerate(result["items"]):
        prefix = f"items[{index}]"
        for name in ("sign_compute_ns", "verify_compute_ns"):
            _timing(item[name], item["timing_reasons"][name], f"{prefix}.{name}")
        actual, capacity = item["signature_actual_length"], item["buffer_capacity"]
        _require(actual is None or (capacity is not None and actual <= capacity), "LIMIT_EXCEEDED",
                 "actual signature length exceeds buffer capacity", prefix)
        if actual is not None and manifest is not None:
            bound = manifest["length_bounds"]["signature_max_bytes"]
            _require(bound is None or actual <= bound, "LIMIT_EXCEEDED", "signature exceeds manifest bound", prefix)
        if result["operation"] == "verify_batch" and processed:
            _require(type(item["valid"]) is bool and item["message_ref"] is not None and item["signature_ref"] is not None,
                     "RESULT_INCOMPLETE", "processed verification requires a decision and original input refs", prefix)
            _require(item["reason_code"] == (None if item["valid"] else "SIGNATURE_INVALID"), "RESULT_INCOMPLETE",
                     "verification decision reason is inconsistent", prefix)
            _require(not item["valid"] or (actual is not None and actual > 0), "RESULT_INCOMPLETE",
                     "valid signature requires a positive actual input length", prefix)
        elif result["operation"] == "sign_batch" and processed:
            _require(item["message_ref"] is not None and item["signature_ref"] is not None
                     and actual is not None and actual > 0 and capacity is not None and item["reason_code"] is None,
                     "RESULT_INCOMPLETE", "processed sign requires real output refs and positive actual signature length", prefix)
            _require(item["valid"] is None, "RESULT_INCOMPLETE", "sign output cannot claim a verification decision", prefix)
        elif item["valid"] is not None:
            raise ContractError("RESULT_INCOMPLETE", "only processed verify_batch reports valid", prefix)
    if processed and result["operation"] in {"sign_batch", "verify_batch"}:
        _require(bool(result["items"]), "RESULT_INCOMPLETE", "processed batch requires result items")
    if processed and result["operation"] == "keygen":
        _require(result["key_refs"] is not None, "RESULT_INCOMPLETE", "processed keygen requires both key refs")
        _require(result["key_refs"]["public_key_ref"] != result["key_refs"]["private_key_ref"],
                 "RESULT_INCOMPLETE", "public and private key references must differ")
        if task is not None:
            _require([result["key_refs"]["public_key_ref"], result["key_refs"]["private_key_ref"]] == task["output_refs"],
                     "RESULT_INCOMPLETE", "generated key refs differ from submitted public/private outputs")
    if result["operation"] != "keygen":
        _require(result["key_refs"] is None, "RESULT_INCOMPLETE", "only keygen returns key refs")


def _resolve_task(task, manifests, capability_records, bundle):
    from .capabilities import validate_manifest, validate_capability
    _require(isinstance(manifests, (list, tuple)) and isinstance(capability_records, (list, tuple)),
             "SCHEMA_INVALID", "runtime registries must be arrays")
    triple_names = ("algorithm_id", "parameter_set_id", "implementation_id")
    triple = tuple(task[name] for name in triple_names)
    declarations = [validate_manifest(item, bundle=bundle) for item in manifests]
    records = [validate_capability(item, bundle=bundle) for item in capability_records]
    matches = [item for item in declarations if tuple(item[name] for name in triple_names) == triple]
    if not matches:
        same_parameter = any(item["algorithm_id"] == triple[0] and item["parameter_set_id"] == triple[1] for item in declarations)
        raise ContractError("UNKNOWN_IMPLEMENTATION" if same_parameter else "NOT_DECLARED", "task triple is not registered")
    _require(len(matches) == 1, "CONTENT_CONFLICT", "task registration is ambiguous")
    effective = [item for item in records if tuple(item[name] for name in triple_names) == triple]
    _require(len(effective) == 1, "IMPLEMENTATION_UNAVAILABLE" if not effective else "CONTENT_CONFLICT", "task capability is absent or ambiguous")
    _require(effective[0]["available"], effective[0]["reason_code"] or "IMPLEMENTATION_UNAVAILABLE", "task registration is unavailable")
    _task(task, matches[0])
    return matches[0]


def validate(name: str, value: Any, *, bundle: dict | None = None, manifest: dict | None = None,
             manifests=None, capabilities=None, task: dict | None = None):
    """Validate public shape and mandatory semantic assertions; return input."""
    active = load_bundle() if bundle is None else bundle
    definitions = active.get("$defs", {})
    _require(name in definitions, "SCHEMA_INVALID", "unknown contract object", name)
    validate_instance(value, definitions[name], active)
    from .define_experiments import FORMAL as CONTROL_FORMAL
    if name in CONTROL_FORMAL:
        from .experiment_validation import validate_control
        validate_control(name, value)
    if manifest is not None:
        from .capabilities import validate_manifest
        validate_manifest(manifest, bundle=active)
    if name == "payment":
        validate_payment(value)
    elif name in {"algorithm_manifest", "effective_capabilities"}:
        from .capabilities import validate_manifest, validate_capability
        (validate_manifest if name == "algorithm_manifest" else validate_capability)(value, bundle=active)
    elif name == "crypto_task":
        _task(value, manifest)
    elif name == "crypto_result":
        if task is not None:
            validate("crypto_task", task, bundle=active, manifest=manifest, manifests=manifests, capabilities=capabilities)
        _result(value, manifest, task)
    elif name in {"dataset", "run_config", "run_result", "payment_packet", "run_context", "item_result",
                  "attempt", "acceptance_result", "packet_result", "run_event"}:
        from . import business_validation
        function = getattr(business_validation, "validate_" + name)
        if name == "payment_packet":
            function(value, manifest=manifest, bundle=active)
        else:
            function(value, bundle=active)
    elif name == "verified_instruction":
        validate_payment(value["payment"])
    elif name in {"verification_item", "verification_result"}:
        items = [value] if name == "verification_item" else value["items"]
        for item in items:
            _require(item["reason_code"] == (None if item["valid"] else "SIGNATURE_INVALID"),
                     "RESULT_INCOMPLETE", "verification decision reason is inconsistent")
        if name == "verification_result":
            _require(len({item["payment_id"] for item in items}) == len(items), "CONTENT_CONFLICT", "duplicate decision ID")
            _require(value["verified_count"] == sum(item["valid"] for item in items)
                     and value["rejected_count"] == sum(not item["valid"] for item in items),
                     "RESULT_INCOMPLETE", "verification counts do not match actual decisions")
    if manifests is not None or capabilities is not None:
        _require(manifests is not None and capabilities is not None, "SCHEMA_INVALID", "both runtime registries are required")
        from .capabilities import resolve_signature
        if name == "run_config":
            resolve_signature(value["algorithm"], manifests, capabilities, bundle=active)
        elif name in {"crypto_task", "crypto_result"}:
            if name == "crypto_task":
                _resolve_task(value, manifests, capabilities, active)
            else:
                _require(task is not None, "SCHEMA_INVALID", "result runtime resolution requires submitted task")
                resolved = _resolve_task(task, manifests, capabilities, active)
                _result(value, resolved, task)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("object_name")
    parser.add_argument("json_path", type=Path)
    args = parser.parse_args()
    try:
        raw = args.json_path.read_bytes()
        if args.object_name == "payment_packet" and len(raw) > 16 * 1024 * 1024:
            raise ContractError("LIMIT_EXCEEDED", "raw packet HTTP body exceeds 16 MiB")
        validate(args.object_name, load_json(raw))
    except ContractError as error:
        import json
        print(json.dumps(error.as_dict(), ensure_ascii=True))
        return 2
    print('{"status":"VALID","cryptographic_validity":"NOT_ESTABLISHED"}')
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
