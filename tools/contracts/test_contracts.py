"""Independent P02 contract gates; no network, installation, or crypto claims."""

from __future__ import annotations

import ast
import base64
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import typing
from pathlib import Path
from typing import Any, Callable

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Direct CLI execution binds the repository before these package imports.
from tools.contracts import business_validation, canonical_encoding, capabilities, schema_validation  # noqa: E402
from tools.contracts.boundary import normalize_bank, normalize_control  # noqa: E402
from tools.contracts.errors import ContractError  # noqa: E402
from tools.contracts.generate_types import _field_map, _formal_objects, _load_errors, _load_schema, _validate_type_generation_schema  # noqa: E402
from tools.contracts.validate import validate  # noqa: E402

EXAMPLES = ROOT / "contracts/v1/examples"
GENERATED = ROOT / "contracts/v1/generated"
GATES = {f"P02-G{number:02d}" for number in range(1, 7)}


class Checks:
    def __init__(self, gate_id: str):
        self.gate_id = gate_id
        self.assertions = 0

    def check(self, condition: Any, message: str) -> None:
        if not condition:
            raise AssertionError(message)
        self.assertions += 1

    def equal(self, actual: Any, expected: Any, message: str) -> None:
        self.check(actual == expected, message)

    def error(self, function: Callable[[], Any], code: str, message: str, *, status: int | None = None) -> None:
        try:
            function()
        except ContractError as error:
            self.equal(error.code, code, message + " (error code)")
            if status is not None:
                self.equal(getattr(error, "http_status", None), status, message + " (HTTP status)")
            return
        raise AssertionError(message + " was accepted")

    def raises(self, function: Callable[[], Any], expected: type[BaseException], message: str) -> None:
        try:
            function()
        except expected:
            self.assertions += 1
            return
        raise AssertionError(message + " was accepted")


def _pairs_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key in contract input")
        value[key] = item
    return value


def _read_json(path: Path) -> Any:
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_pairs_no_duplicates, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON number")))


def _example(name: str) -> Any:
    return _read_json(EXAMPLES / (name + ".json"))


def _walk_references(schema: Any):
    if isinstance(schema, list):
        for item in schema:
            yield from _walk_references(item)
    elif isinstance(schema, dict):
        reference = schema.get("$ref")
        if isinstance(reference, str):
            yield reference
        for key, item in schema.items():
            if key != "$ref":
                yield from _walk_references(item)


def _load_bundle() -> tuple[dict[str, Any], str]:
    bundle, digest = _load_schema()
    schema_validation.validate_schema_bundle(bundle)
    return bundle, digest


def _gate_g01(checks: Checks) -> None:
    bundle, schema_sha = _load_bundle()
    formal = bundle["x-formal-objects"]
    checks.equal(set(formal), set(__import__("tools.contracts.assemble_schema", fromlist=["FORMAL"]).FORMAL), "schema must retain core and register control objects")
    checks.equal(len(set(formal)), len(formal), "formal public object names must be unique")
    definitions = bundle["$defs"]
    for reference in _walk_references(definitions):
        target = schema_validation._pointer_target(bundle, reference, "test.$ref")
        checks.check(isinstance(target, dict), "every schema reference must resolve to a schema object")
    for name in formal:
        sample = _example(name)
        checks.check(isinstance(sample, dict), f"{name} example must be a bare object instance")
        checks.check(validate(name, sample, bundle=bundle) is sample, f"{name} example must validate through the production entry")
    # The internal aggregate DTO is intentionally separate from the 12 public objects.
    packet_result_path = EXAMPLES / "packet_result.json"
    if packet_result_path.is_file():
        packet_result = _read_json(packet_result_path)
        checks.check(validate("packet_result", packet_result, bundle=bundle) is packet_result, "internal packet_result example must validate through the production entry")
    checks.equal(hashlib.sha256((ROOT / "contracts/v1/schema.json").read_bytes()).hexdigest(), schema_sha, "validated schema source digest must remain stable")
    for module in ("tools.contracts.freeze", "tools.contracts.assemble_schema"):
        result = subprocess.run([sys.executable, "-B", "-m", module, "--check"], cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
        checks.check(result.returncode == 0, f"{module} --check failed: {result.stderr.strip() or result.stdout.strip()}")


def _lp(value: str) -> bytes:
    raw = value.encode("utf-8", errors="strict")
    return len(raw).to_bytes(4, "big") + raw


def _independent_record(record: dict[str, Any]) -> bytes:
    return _lp(record["payment_id"]) + _lp(record["payer_id"]) + _lp(record["payee_id"]) + record["amount_fen"].to_bytes(8, "big") + _lp(record["currency"]) + _lp(record["purpose"])


def _independent_dataset(records: list[dict[str, Any]]) -> bytes:
    ordered = sorted(records, key=lambda item: item["payment_id"].encode("ascii"))
    return b"PQFIN-DATASET-V1\0" + len(ordered).to_bytes(4, "big") + b"".join(_independent_record(item) for item in ordered)


def _independent_payload(context: dict[str, Any], record: dict[str, Any]) -> tuple[bytes, list[tuple[str, bytes, int]]]:
    fields = ("run_id", "dataset_id", "dataset_digest", "algorithm_id", "parameter_set_id", "key_id", "tls_profile_id")
    segments: list[tuple[str, bytes, int]] = [("domain", b"PQFIN-PAY-V1\0", 0)]
    segments.extend((name, _lp(context[name]), len(context[name].encode("utf-8"))) for name in fields)
    segments.extend((name, _lp(record[name]), len(record[name].encode("utf-8"))) for name in ("payment_id", "payer_id", "payee_id"))
    segments.append(("amount_fen", record["amount_fen"].to_bytes(8, "big"), 8))
    segments.extend((name, _lp(record[name]), len(record[name].encode("utf-8"))) for name in ("currency", "purpose"))
    return b"".join(data for _, data, _ in segments), segments


def _gate_g02(checks: Checks) -> None:
    for name in ("ascii", "chinese"):
        directory = ROOT / "contracts/v1/vectors" / name
        metadata = _read_json(directory / "fields.json")
        dataset = _independent_dataset(metadata["items"])
        checks.equal(dataset, (directory / "dataset.bin").read_bytes(), f"{name} dataset bytes must match independent B05 construction")
        checks.equal(hashlib.sha256(dataset).hexdigest(), metadata["dataset"]["sha256"], f"{name} dataset SHA256 must match")
        checks.equal(dataset.hex(), metadata["dataset"]["hex"], f"{name} dataset hex must match")
        checks.equal(canonical_encoding.encode_dataset(metadata["items"]), dataset, f"{name} canonical encoder must match independent dataset bytes")
        checks.equal(
            canonical_encoding.decode_dataset(dataset), sorted(metadata["items"], key=lambda item: item["payment_id"].encode("ascii")), f"{name} dataset decoder must round-trip the sorted records"
        )

        payload, segments = _independent_payload(metadata["context"], metadata["selected_payment"])
        checks.equal(payload, (directory / "payload.bin").read_bytes(), f"{name} payload bytes must match independent B05 construction")
        checks.equal(payload.hex(), (directory / "payload.hex").read_text(encoding="ascii").strip(), f"{name} payload hex must match the binary vector")
        checks.equal(payload.hex(), metadata["payload"]["hex"], f"{name} payload metadata hex must match")
        checks.equal(hashlib.sha256(payload).hexdigest(), metadata["payload"]["sha256"], f"{name} payload SHA256 must match")
        checks.equal(canonical_encoding.encode_payload(metadata["context"], metadata["selected_payment"]), payload, f"{name} canonical encoder must match independent payload bytes")
        decoded_context, decoded_payment = canonical_encoding.decode_payload(payload)
        checks.equal(decoded_context, metadata["context"], f"{name} payload context must round-trip")
        checks.equal(decoded_payment, metadata["selected_payment"], f"{name} payload payment must round-trip")

        reordered_context = dict(reversed(list(metadata["context"].items())))
        reordered_payment = dict(reversed(list(metadata["selected_payment"].items())))
        checks.equal(canonical_encoding.encode_payload(reordered_context, reordered_payment), payload, f"{name} JSON key order must not change signing bytes")
        expected_offset = 0
        for entry, (field, raw, utf8_length) in zip(metadata["payload"]["segments"], segments, strict=True):
            checks.equal(
                (entry["field"], entry["offset"], entry["length"], entry["utf8_byte_length"], entry["hex"]),
                (field, expected_offset, len(raw), utf8_length, raw.hex()),
                f"{name} {field} segment must have correct big-endian offset/length",
            )
            expected_offset += len(raw)
        checks.equal(expected_offset, len(payload), f"{name} payload segment lengths must exhaust payload")
    chinese = _read_json(ROOT / "contracts/v1/vectors/chinese/fields.json")
    purpose = chinese["selected_payment"]["purpose"]
    checks.check(len(purpose) < len(purpose.encode("utf-8")), "Chinese purpose length must use UTF-8 byte count, not character count")


def _packet_from_golden() -> dict[str, Any]:
    metadata = _read_json(ROOT / "contracts/v1/vectors/chinese/fields.json")
    payload = canonical_encoding.encode_payload(metadata["context"], metadata["selected_payment"])
    return {
        "run_id": metadata["context"]["run_id"],
        "packet_id": "33333333-3333-4333-8333-333333333333",
        "request_id": "44444444-4444-4444-8444-444444444444",
        "records": [{"payment_id": metadata["selected_payment"]["payment_id"], "payload_b64": base64.b64encode(payload).decode("ascii"), "signature_b64": base64.b64encode(b"sig").decode("ascii")}],
    }


def _gate_g03(checks: Checks) -> None:
    from tools.contracts.test_compiled_schema import run_checks

    run_checks(checks)
    checks.error(lambda: canonical_encoding.load_json('{"x":1,"x":2}'), "DUPLICATE_JSON_KEY", "duplicate JSON members must be rejected")
    checks.error(lambda: canonical_encoding.load_json(b"\xff"), "INVALID_JSON", "invalid UTF-8 JSON must be rejected")
    checks.error(lambda: canonical_encoding.load_json('{"amount":NaN}'), "INVALID_JSON", "nonfinite JSON numbers must be rejected")
    checks.error(lambda: canonical_encoding.load_json('{"amount":1e999}'), "INVALID_JSON", "overflowing JSON floats must be rejected")
    checks.error(lambda: canonical_encoding.load_json('{"amount":' + ("9" * 10000) + "}"), "INVALID_JSON", "oversized JSON integers must fail as a contract error, not leak ValueError")
    metadata = _read_json(ROOT / "contracts/v1/vectors/chinese/fields.json")
    payload = canonical_encoding.encode_payload(metadata["context"], metadata["selected_payment"])
    checks.error(lambda: canonical_encoding.decode_payload(payload + b"\x00"), "TRAILING_BYTES", "payload parser must exhaust all bytes")
    for amount in (True, 1.0, 10**12 + 1):
        record = copy.deepcopy(metadata["selected_payment"])
        record["amount_fen"] = amount
        checks.error(lambda record=record: canonical_encoding.validate_payment(record), "INVALID_AMOUNT", "bool, float, and over-limit fen amounts must be rejected")
    long_purpose = copy.deepcopy(metadata["selected_payment"])
    long_purpose["purpose"] = "x" * 257
    checks.error(lambda: canonical_encoding.validate_payment(long_purpose), "LIMIT_EXCEEDED", "over-limit purpose must not be truncated")
    unknown_field = copy.deepcopy(metadata["selected_payment"])
    unknown_field["path"] = "C:/secret"
    checks.error(lambda: canonical_encoding.validate_payment(unknown_field), "SCHEMA_INVALID", "uncontrolled path fields must be rejected")
    checks.error(lambda: canonical_encoding.decode_base64("YQ=", 16), "INVALID_BASE64", "noncanonical base64 padding must be rejected")
    checks.error(lambda: canonical_encoding.decode_base64("YQ===", 16), "INVALID_BASE64", "excess base64 padding must be rejected")
    checks.error(lambda: canonical_encoding.decode_payload(payload[:-1]), "INVALID_ENCODING", "truncated payload must be rejected")
    bad_utf8 = bytearray(payload)
    bad_utf8[17] = 0xFF  # first byte of the run_id after domain + u32 length
    checks.error(lambda: canonical_encoding.decode_payload(bytes(bad_utf8)), "INVALID_ENCODING", "invalid UTF-8 in a length-prefixed field must be rejected")

    bundle, _ = _load_bundle()
    patterns = {
        "controlled_ref": "p01-build-report",
        "algorithm_id": "ml-dsa",
        "uuid": "11111111-1111-4111-8111-111111111111",
        "sha256": "a" * 64,
    }
    for definition, valid in patterns.items():
        schema = bundle["$defs"][definition]
        checks.equal(schema_validation.validate_instance(valid, schema, bundle), valid, f"{definition} pattern must accept a canonical sample")
        for suffix in ("\n", "\r\n"):
            checks.error(
                lambda value=valid + suffix, schema=schema: schema_validation.validate_instance(value, schema, bundle), "SCHEMA_INVALID", f"{definition} pattern must reject trailing {suffix!r}"
            )
    controlled = bundle["$defs"]["controlled_ref"]
    for value in ("/etc/passwd", "../private-key", "p01/ref", "p01-build-report\n"):
        checks.error(lambda value=value: schema_validation.validate_instance(value, controlled, bundle), "SCHEMA_INVALID", "controlled_ref must reject path separators, traversal, and line endings")

    task = _example("crypto_task")
    missing = copy.deepcopy(task)
    missing.pop("signature_refs")
    checks.error(lambda: validate("crypto_task", missing, bundle=bundle), "SCHEMA_INVALID", "crypto task missing fields must be rejected")
    wrong_operation = copy.deepcopy(task)
    wrong_operation["operation"] = "connect"
    checks.error(lambda: validate("crypto_task", wrong_operation, bundle=bundle), "SCHEMA_INVALID", "unknown crypto operation must be rejected")
    for path in ("/etc/passwd", "../private-key", "registered-key\n"):
        external = copy.deepcopy(task)
        external["key_ref"] = path
        checks.error(lambda external=external: validate("crypto_task", external, bundle=bundle), "SCHEMA_INVALID", "crypto task controlled refs must reject arbitrary paths and line endings")

    result = _example("crypto_result")
    checks.check(validate("crypto_result", result, bundle=bundle, task=task) is result, "unavailable native result must validate when it identifies its submitted task")
    wrong_identity = copy.deepcopy(result)
    wrong_identity["task_id"] = "22222222-2222-4222-8222-222222222222"
    checks.error(lambda: validate("crypto_result", wrong_identity, bundle=bundle, task=task), "RESULT_INCOMPLETE", "native result task identity must match the submitted task")
    wrong_exit = copy.deepcopy(result)
    wrong_exit["exit_code"] = 4
    checks.error(lambda: validate("crypto_result", wrong_exit, bundle=bundle, task=task), "RESULT_INCOMPLETE", "native error category must agree with the frozen exit-code registry")

    processed_verify = copy.deepcopy(result)
    processed_verify.update(
        status="PROCESSED",
        exit_code=0,
        error=None,
        native_wall_ms=0,
        native_wall_reason_code=None,
        items=[
            {
                "message_ref": "different-message",
                "signature_ref": task["signature_refs"][0],
                "valid": True,
                "signature_actual_length": None,
                "buffer_capacity": None,
                "sign_compute_ns": None,
                "verify_compute_ns": None,
                "timing_reasons": {"sign_compute_ns": "NOT_MEASURED", "verify_compute_ns": "NOT_MEASURED"},
                "reason_code": None,
            }
        ],
    )
    checks.error(lambda: validate("crypto_result", processed_verify, bundle=bundle, task=task), "RESULT_INCOMPLETE", "processed native result refs must match submitted message and signature refs")
    short_batch = copy.deepcopy(processed_verify)
    short_batch["items"] = []
    checks.error(lambda: validate("crypto_result", short_batch, bundle=bundle, task=task), "RESULT_INCOMPLETE", "processed native result cardinality must close the submitted batch")

    sign_task = copy.deepcopy(task)
    sign_task.update(operation="sign_batch", signature_refs=[], output_refs=["signature-output"])
    processed_sign = copy.deepcopy(result)
    processed_sign.update(
        operation="sign_batch",
        status="PROCESSED",
        exit_code=0,
        error=None,
        native_wall_ms=0,
        native_wall_reason_code=None,
        items=[
            {
                "message_ref": sign_task["message_refs"][0],
                "signature_ref": sign_task["output_refs"][0],
                "valid": None,
                "signature_actual_length": 0,
                "buffer_capacity": 1,
                "sign_compute_ns": 0,
                "verify_compute_ns": None,
                "timing_reasons": {"sign_compute_ns": None, "verify_compute_ns": "NOT_MEASURED"},
                "reason_code": None,
            }
        ],
    )
    checks.error(lambda: validate("crypto_result", processed_sign, bundle=bundle, task=sign_task), "RESULT_INCOMPLETE", "processed signing must report a positive actual signature length")

    keygen_task = copy.deepcopy(task)
    keygen_task.update(operation="keygen", key_ref=None, message_refs=[], signature_refs=[], output_refs=["public-key-output", "private-key-output"])
    keygen_result = copy.deepcopy(result)
    keygen_result.update(
        operation="keygen",
        status="PROCESSED",
        exit_code=0,
        error=None,
        native_wall_ms=0,
        native_wall_reason_code=None,
        key_refs={"public_key_ref": keygen_task["output_refs"][0], "private_key_ref": keygen_task["output_refs"][1]},
    )
    checks.check(validate("crypto_result", keygen_result, bundle=bundle, task=keygen_task) is keygen_result, "processed keygen refs must match the declared public/private output refs")
    wrong_keygen_refs = copy.deepcopy(keygen_result)
    wrong_keygen_refs["key_refs"]["public_key_ref"] = "unrequested-public-key"
    checks.error(lambda: validate("crypto_result", wrong_keygen_refs, bundle=bundle, task=keygen_task), "RESULT_INCOMPLETE", "keygen result refs must match task output refs in order")

    empty_valid_signature = copy.deepcopy(processed_verify)
    empty_valid_signature["items"][0].update(message_ref=task["message_refs"][0], signature_ref=task["signature_refs"][0], signature_actual_length=0, buffer_capacity=1)
    checks.error(lambda: validate("crypto_result", empty_valid_signature, bundle=bundle, task=task), "RESULT_INCOMPLETE", "verify cannot accept a valid decision for an empty signature")

    unbounded_manifest = copy.deepcopy(_example("algorithm_manifest"))
    unbounded_manifest.update(
        algorithm_id=task["algorithm_id"],
        parameter_set_id=task["parameter_set_id"],
        implementation_id=task["implementation_id"],
        registration_id=f"{task['algorithm_id']}:{task['parameter_set_id']}:{task['implementation_id']}",
    )
    unbounded_manifest["length_bounds"]["signature_max_bytes"] = None
    unbounded_verify = copy.deepcopy(processed_verify)
    unbounded_verify["items"][0].update(
        message_ref=task["message_refs"][0], signature_ref=task["signature_refs"][0], valid=False, signature_actual_length=1, buffer_capacity=1, reason_code="SIGNATURE_INVALID"
    )
    checks.check(
        validate("crypto_result", unbounded_verify, bundle=bundle, manifest=unbounded_manifest, task=task) is unbounded_verify,
        "unknown signature maximum must not be misclassified as an exceeded bound",
    )
    over_signature = base64.b64encode(b"s" * (canonical_encoding.MAX_SIGNATURE + 1)).decode("ascii")
    checks.error(lambda: canonical_encoding.decode_base64(over_signature, canonical_encoding.MAX_SIGNATURE), "LIMIT_EXCEEDED", "signature bytes above the global bound must be rejected")

    packet = _packet_from_golden()
    manifest = _example("algorithm_manifest")
    bounded = copy.deepcopy(manifest)
    bounded["length_bounds"]["signature_max_bytes"] = 3
    checks.check(
        business_validation.validate_payment_packet(packet, bounded)["records"][0]["payment_id"] == packet["records"][0]["payment_id"],
        "syntactic packet should pass at the declared signature bound without claiming verification",
    )
    too_small = copy.deepcopy(bounded)
    too_small["length_bounds"]["signature_max_bytes"] = 2
    checks.error(lambda: business_validation.validate_payment_packet(packet, too_small), "LIMIT_EXCEEDED", "signature above the manifest bound must be rejected")


def _gate_g04(checks: Checks) -> None:
    bundle, _ = _load_bundle()
    manifest = _example("algorithm_manifest")
    capability = _example("effective_capabilities")
    checks.check(validate("algorithm_manifest", manifest, bundle=bundle) is manifest, "declared manifest example must be accepted independently of build availability")
    checks.check(validate("effective_capabilities", capability, bundle=bundle) is capability, "unbuilt capability example must remain a valid unavailable record")
    selection = {key: manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    checks.error(
        lambda: capabilities.resolve_signature(selection, [manifest], [capability], bundle=bundle), capability["reason_code"], "a declaration without built/runtime availability must not resolve"
    )

    unknown = dict(selection, implementation_id="not-registered")
    checks.error(lambda: capabilities.resolve_signature(unknown, [manifest], [capability], bundle=bundle), "UNKNOWN_IMPLEMENTATION", "unknown implementation triples must be rejected")

    kem_manifest = copy.deepcopy(manifest)
    kem_manifest.update(
        algorithm_id="ml-kem", parameter_set_id="768", registration_id="ml-kem:768:" + manifest["implementation_id"], kind="kem", operations=["keygen", "kem_roundtrip"], signature_length_mode=None
    )
    kem_manifest["key_format"]["signature"] = None
    kem_manifest["key_format"]["ciphertext"] = "liboqs-raw"
    kem_manifest["length_bounds"]["signature_max_bytes"] = None
    kem_manifest["length_bounds"]["ciphertext_max_bytes"] = None
    if not kem_manifest.get("length_reason_code"):
        kem_manifest["length_reason_code"] = "NOT_MEASURED"
    kem_capability = copy.deepcopy(capability)
    kem_capability.update(algorithm_id="ml-kem", parameter_set_id="768", reason_code="NOT_BUILT")
    kem_selection = {key: kem_manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    checks.check(capabilities.validate_manifest(kem_manifest, bundle=bundle)["kind"] == "kem", "KEM declaration must validate as a distinct operation family")
    checks.error(lambda: capabilities.resolve_signature(kem_selection, [kem_manifest], [kem_capability], bundle=bundle), "SCHEMA_INVALID", "KEM must never resolve as a payment-signature capability")

    def task_for(operation: str, source_manifest: dict[str, Any], *, implementation_id: str | None = None) -> dict[str, Any]:
        algorithm = source_manifest["algorithm_id"]
        parameter = source_manifest["parameter_set_id"]
        implementation = implementation_id or source_manifest["implementation_id"]
        base = {
            "schema_version": "1.0.0",
            "task_id": "88888888-8888-4888-8888-888888888888",
            "operation": operation,
            "algorithm_id": algorithm,
            "parameter_set_id": parameter,
            "implementation_id": implementation,
            "key_ref": None,
            "message_refs": [],
            "signature_refs": [],
            "ciphertext_ref": None,
            "output_refs": [],
            "iterations": None,
        }
        if operation == "keygen":
            base["output_refs"] = ["public-output", "private-output"]
        elif operation in {"sign_batch", "verify_batch"}:
            base["key_ref"] = "registered-key"
            base["message_refs"] = ["message-1"]
            if operation == "sign_batch":
                base["output_refs"] = ["signature-output"]
            else:
                base["signature_refs"] = ["signature-input"]
        elif operation == "kem_roundtrip":
            base["key_ref"] = "registered-kem-key"
            base["ciphertext_ref"] = "registered-ciphertext"
        elif operation == "benchmark":
            base["iterations"] = 1
        return base

    # Every operation family must fail closed when its implementation triple is absent.
    for operation in ("keygen", "sign_batch", "verify_batch", "benchmark"):
        unknown_task = task_for(operation, manifest, implementation_id="not-registered")
        checks.error(
            lambda unknown_task=unknown_task: validate("crypto_task", unknown_task, bundle=bundle, manifests=[manifest], capabilities=[capability]),
            "UNKNOWN_IMPLEMENTATION",
            f"{operation} task must reject an unregistered implementation",
        )
    unknown_kem_task = task_for("kem_roundtrip", kem_manifest, implementation_id="not-registered")
    checks.error(
        lambda: validate("crypto_task", unknown_kem_task, bundle=bundle, manifests=[kem_manifest], capabilities=[kem_capability]),
        "UNKNOWN_IMPLEMENTATION",
        "KEM task must reject an unregistered implementation",
    )

    kem_task = task_for("kem_roundtrip", kem_manifest)
    checks.check(validate("crypto_task", kem_task, bundle=bundle, manifest=kem_manifest) is kem_task, "KEM may carry controlled key and ciphertext references")
    kem_as_signature = task_for("sign_batch", kem_manifest)
    checks.error(lambda: validate("crypto_task", kem_as_signature, bundle=bundle, manifest=kem_manifest), "NATIVE_INPUT_INVALID", "KEM references must never authorize payment signing")

    profile = _example("tls_profile")
    checks.check(validate("tls_profile", profile, bundle=bundle) is profile, "verified TLS profile must validate independently")
    inconsistent = copy.deepcopy(profile)
    inconsistent["expected_group"] = "X25519MLKEM768" if profile["id"] == "tls-classical-v1" else "X25519"
    checks.error(lambda: validate("tls_profile", inconsistent, bundle=bundle), "SCHEMA_INVALID", "TLS profile discriminator/group relationship must be enforced by runtime schema validation")
    tls_selection = {"algorithm_id": profile["id"], "parameter_set_id": "1.3", "implementation_id": "auto"}
    checks.error(lambda: capabilities.resolve_signature(tls_selection, [manifest], [capability], bundle=bundle), "NOT_DECLARED", "TLS profile identity must not imply a payment signature capability")

    fallback = {
        "available": True,
        "requested_implementation": "avx2",
        "actual_implementation": "ref",
        "reason_code": None,
        "implementation_evidence": "test-only-invalid-evidence",
        "built": True,
        "selftest_passed": True,
        "runtime_compatible": True,
        "declared": True,
        "build_id": "test-build",
        "binary_sha256": "0" * 64,
    }
    checks.error(lambda: capabilities._check_capability_semantics(fallback), "IMPLEMENTATION_UNVERIFIED", "an explicit optimized request must not silently fall back to ref")


def _unknown_item(payment_id: str) -> dict[str, Any]:
    return {"payment_id": payment_id, "state": "UNKNOWN", "valid": None, "duplicate": False, "reason_code": "NATIVE_TIMEOUT", "payload_digest": None}


def _gate_g05(checks: Checks) -> None:
    bundle, _ = _load_bundle()
    dataset = _example("dataset")
    original = copy.deepcopy(dataset)
    checks.check(validate("dataset", dataset, bundle=bundle) is dataset, "frozen Dataset must pass canonical digest validation")
    digest_before = canonical_encoding.dataset_digest(dataset["items"])
    run = _example("run_result")
    run["config"]["dataset_digest"] = dataset["dataset_digest"]
    checks.check(validate("run_result", run, bundle=bundle) is run, "Run result must validate without mutating Dataset")
    checks.equal(dataset, original, "validating a Run must not mutate the frozen Dataset")
    checks.equal(canonical_encoding.dataset_digest(dataset["items"]), digest_before, "frozen Dataset bytes remain unchanged after Run validation")

    cancelled = copy.deepcopy(run)
    cancelled["state"] = "CANCELLED"
    cancelled["items"] = [
        _unknown_item("pay-0001"),
        {"payment_id": "pay-0002", "state": "NOT_SENT", "valid": None, "duplicate": False, "reason_code": "CANCELLED", "payload_digest": None},
    ]
    cancelled["counts"].update(total=2, accepted=0, rejected=0, not_sent=1, unknown=1, pending=0)
    checks.check(validate("run_result", cancelled, bundle=bundle)["state"] == "CANCELLED", "CANCELLED terminal Run may close with distinct UNKNOWN and NOT_SENT items")

    partial = copy.deepcopy(cancelled)
    partial["state"] = "COMPLETED_WITH_REJECTIONS"
    partial["items"] = [
        {"payment_id": "pay-0001", "state": "ACCEPTED", "valid": True, "duplicate": False, "reason_code": None, "payload_digest": "a" * 64},
        {"payment_id": "pay-0002", "state": "REJECTED", "valid": False, "duplicate": False, "reason_code": "SIGNATURE_INVALID", "payload_digest": None},
    ]
    partial["counts"].update(total=2, accepted=1, rejected=1, not_sent=0, unknown=0, pending=0)
    partial["timings"]["batch_elapsed_ms"] = 1
    partial["timings"]["reason_codes"]["batch_elapsed_ms"] = None
    partial["accepted_throughput"] = 1000.0
    partial["throughput_reason_code"] = None
    partial["acceptance_curve"] = [{"elapsed_ms": 1, "unique_accepted": 1}]
    checks.check(validate("run_result", partial, bundle=bundle)["counts"]["accepted"] == 1, "COMPLETED_WITH_REJECTIONS requires closed counts and accepted-curve total")
    invalid_sum = copy.deepcopy(partial)
    invalid_sum["counts"]["accepted"] = 2
    checks.error(lambda: validate("run_result", invalid_sum, bundle=bundle), "RESULT_INCOMPLETE", "terminal item state sums must match all declared counts")

    terminal_pending = copy.deepcopy(cancelled)
    terminal_pending["items"][1] = {"payment_id": "pay-0002", "state": "PENDING", "valid": None, "duplicate": False, "reason_code": None, "payload_digest": None}
    terminal_pending["counts"].update(not_sent=0, pending=1)
    checks.error(lambda: validate("run_result", terminal_pending, bundle=bundle), "RESULT_INCOMPLETE", "terminal Runs must not retain pending items")

    completed_unknown = copy.deepcopy(cancelled)
    completed_unknown["state"] = "COMPLETED"
    completed_unknown["items"][1] = {"payment_id": "pay-0002", "state": "ACCEPTED", "valid": True, "duplicate": False, "reason_code": None, "payload_digest": "b" * 64}
    completed_unknown["counts"].update(accepted=1, not_sent=0, unknown=1)
    completed_unknown["acceptance_curve"] = [{"elapsed_ms": 0, "unique_accepted": 1}]
    checks.error(lambda: validate("run_result", completed_unknown, bundle=bundle), "RESULT_INCOMPLETE", "COMPLETED cannot contain UNKNOWN outcomes")

    checks.check(business_validation.validate_transition("QUEUED", "PREFLIGHT", bundle=bundle) == "PREFLIGHT", "the normal Run transition must be accepted")
    checks.error(lambda: business_validation.validate_transition("QUEUED", "RUNNING", bundle=bundle), "INVALID_STATE_TRANSITION", "Run state machine must reject skipped phases")
    missing_throughput_reason = copy.deepcopy(run)
    missing_throughput_reason["throughput_reason_code"] = None
    checks.error(lambda: validate("run_result", missing_throughput_reason, bundle=bundle), "RESULT_INCOMPLETE", "null throughput with unknown elapsed time requires an explicit reason")
    null_throughput_for_measured = copy.deepcopy(partial)
    null_throughput_for_measured["accepted_throughput"] = None
    null_throughput_for_measured["throughput_reason_code"] = "NOT_MEASURED"
    checks.error(lambda: validate("run_result", null_throughput_for_measured, bundle=bundle), "SCHEMA_INVALID", "measured elapsed time cannot pair with null throughput")

    pending_run = copy.deepcopy(run)
    pending_run["state"] = "RUNNING"
    pending_run["items"][0] = _unknown_item(pending_run["items"][0]["payment_id"])
    pending_run["counts"]["pending"] -= 1
    pending_run["counts"]["unknown"] += 1
    checks.check(validate("run_result", pending_run, bundle=bundle)["counts"]["unknown"] == 1, "UNKNOWN must remain distinct from accepted, rejected, and pending")
    invalid_unknown = copy.deepcopy(pending_run)
    invalid_unknown["items"][0]["valid"] = True
    checks.error(lambda: validate("run_result", invalid_unknown, bundle=bundle), "RESULT_INCOMPLETE", "UNKNOWN cannot imply a successful or failed verification decision")

    attempt_run = copy.deepcopy(run)
    attempt_run["state"] = "RUNNING"
    attempt_run["attempts"].append({
        "attempt_id": "55555555-5555-4555-8555-555555555555",
        "run_id": attempt_run["run_id"],
        "packet_id": "66666666-6666-4666-8666-666666666666",
        "request_id": "77777777-7777-4777-8777-777777777777",
        "state": "UNKNOWN",
        "duplicate": False,
        "payment_ids": [attempt_run["items"][0]["payment_id"]],
        "started_at": "2026-01-01T00:00:00Z",
        "ended_at": "2026-01-01T00:00:01Z",
        "reason_code": "NATIVE_TIMEOUT",
        "http_status": 409,
    })
    checks.check(validate("run_result", attempt_run, bundle=bundle)["counts"]["total"] == len(attempt_run["items"]), "Attempt history must stay separate from Dataset item totals")
    checks.equal(attempt_run["counts"]["duplicate_attempts"], run["counts"]["duplicate_attempts"], "an additional transport Attempt does not silently alter the frozen item count")

    duplicate_attempt_run = copy.deepcopy(run)
    duplicate_attempt_run["state"] = "RUNNING"
    duplicate_attempt_run["attempts"] = [
        {
            "attempt_id": "88888888-8888-4888-8888-888888888888",
            "run_id": duplicate_attempt_run["run_id"],
            "packet_id": "99999999-9999-4999-8999-999999999999",
            "request_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "state": "CONFIRMED",
            "duplicate": True,
            "payment_ids": [duplicate_attempt_run["items"][0]["payment_id"]],
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-01T00:00:01Z",
            "reason_code": None,
            "http_status": 200,
        }
    ]
    duplicate_attempt_run["counts"]["duplicate_attempts"] = 1
    checks.check(validate("run_result", duplicate_attempt_run, bundle=bundle)["counts"]["duplicate_attempts"] == 1, "duplicate_attempts counts confirmed duplicate HTTP Attempts")
    duplicate_count_mismatch = copy.deepcopy(duplicate_attempt_run)
    duplicate_count_mismatch["counts"]["duplicate_attempts"] = 0
    checks.error(lambda: validate("run_result", duplicate_count_mismatch, bundle=bundle), "RESULT_INCOMPLETE", "duplicate_attempts must equal confirmed duplicate Attempt count")


def _stable_json(value: Any) -> Any:
    if isinstance(value, list):
        return [_stable_json(item) for item in value]
    if isinstance(value, dict):
        return {key: _stable_json(value[key]) for key in sorted(value)}
    return value


def _node_path(path: Path) -> str:
    """Map workspace paths to the private Linux runtime when invoked from Windows."""
    resolved = path.resolve()
    if os.name != "nt":
        return str(resolved)
    value = resolved.as_posix()
    match = re.match(r"^([A-Za-z]):/(.*)$", value)
    if not match:
        raise RuntimeError("cannot map workspace path into WSL")
    return f"/mnt/{match.group(1).lower()}/{match.group(2)}"


def _node_prefix() -> list[str]:
    private_node = ROOT / ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
    if not private_node.is_file():
        raise RuntimeError("frozen private Node runtime is missing; G06 cannot PASS")
    if os.name == "nt":
        wsl = shutil.which("wsl.exe")
        if not wsl:
            raise RuntimeError("WSL is required to run the frozen private Linux Node runtime")
        return [wsl, "--exec", _node_path(private_node)]
    if not os.access(private_node, os.X_OK):
        raise RuntimeError("frozen private Node runtime is not executable; G06 cannot PASS")
    return [str(private_node.resolve())]


def _python_fixture(checks: Checks, name: str, fixture: dict[str, Any]) -> None:
    bank = name.startswith("bank_")
    function = normalize_bank if bank else normalize_control
    try:
        actual = function(fixture["http_status"], fixture["body"])
    except ContractError as error:
        checks.check("expected_error" in fixture, f"{name} unexpectedly failed with {error.code}")
        checks.equal(error.code, fixture["expected_error"], f"{name} fixed boundary error code")
        if "expected_http_status" in fixture:
            checks.equal(getattr(error, "http_status", None), fixture["expected_http_status"], f"{name} must preserve original HTTP status")
    else:
        checks.check("expected_error" not in fixture, f"{name} should have failed with {fixture.get('expected_error')}")
        checks.equal(_stable_json(actual), _stable_json(fixture["expected"]), f"{name} normalized output")


def _run_typescript_boundary(checks: Checks, fixture_path: Path, boundary_path: Path) -> None:
    node = _node_prefix()
    boundary_url = boundary_path.resolve().as_uri() if os.name != "nt" else "file://" + _node_path(boundary_path)
    fixture_node_path = _node_path(fixture_path)
    script = r"""import fs from 'node:fs';
const mod = await import(__BOUNDARY_URL__);
const fixtures = JSON.parse(fs.readFileSync(__FIXTURE_PATH__, 'utf8'));
const stable = value => Array.isArray(value) ? value.map(stable) : value !== null && typeof value === 'object'
  ? Object.fromEntries(Object.keys(value).sort().map(key => [key, stable(value[key])])) : value;
let assertions = 0;
function check(condition, message) { if (!condition) throw new Error(message); assertions += 1; }
function exercise(name, fixture) {
  const fn = name.startsWith('bank_') ? mod.normalizeBank : mod.normalizeControl;
  try {
    const value = fn(fixture.http_status, fixture.body);
    check(!Object.hasOwn(fixture, 'expected_error'), `${name} unexpectedly succeeded`);
    check(JSON.stringify(stable(value)) === JSON.stringify(stable(fixture.expected)), `${name} output mismatch`);
  } catch (error) {
    check(Object.hasOwn(fixture, 'expected_error'), `${name} unexpectedly failed: ${error?.code}`);
    check(error.code === fixture.expected_error, `${name} error code mismatch`);
    if (Object.hasOwn(fixture, 'expected_http_status'))
      check(error.http_status === fixture.expected_http_status, `${name} lost HTTP status`);
  }
}
for (const [name, fixture] of Object.entries(fixtures)) {
  if (name.endsWith('_source_sha256') || name === 'regex_pattern_checks') continue;
  if (Array.isArray(fixture)) fixture.forEach((item, index) => exercise(`${name}_${index}`, item));
  else exercise(name, fixture);
}
for (const [name, fixture] of Object.entries(fixtures.regex_pattern_checks)) {
  const pattern = new RegExp(fixture.pattern);
  check(pattern.test(fixture.valid), `${name} pattern rejected canonical value`);
  for (const suffix of fixture.invalid_suffixes)
    check(!pattern.test(fixture.valid + suffix), `${name} pattern accepted trailing bytes`);
}
console.log(JSON.stringify({status: 'PASS', assertions, skipped: 0}));
""".replace("__BOUNDARY_URL__", json.dumps(boundary_url)).replace("__FIXTURE_PATH__", json.dumps(fixture_node_path))
    result = subprocess.run([*node, "--experimental-strip-types", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=30, check=False)
    checks.check(result.returncode == 0, "Node boundary fixture run failed: " + (result.stderr.strip() or result.stdout.strip()))
    reports = [line for line in result.stdout.splitlines() if line.strip()]
    report = json.loads(reports[-1]) if reports else {}
    checks.check(report.get("status") == "PASS" and report.get("assertions", 0) > 0 and report.get("skipped") == 0, "TypeScript boundary runner must report executed, non-skipped checks")
    checks.assertions += report["assertions"]


def _run_typescript_assignments(checks: Checks, typescript_root: Path) -> None:
    node = _node_prefix()
    packet = _example("payment_packet")
    missing_packet = copy.deepcopy(packet)
    missing_packet.pop("records")
    extra_packet = dict(packet, untrusted_path="../private-key")
    dataset = _example("dataset")
    invalid_dataset = dict(dataset, state="NOT_A_DATASET_STATE")
    event = _example("run_event")
    source = "\n".join((
        "import type { PaymentPacket, Dataset, RunEvent } from './contracts';",
        f"const validPacket: PaymentPacket = {json.dumps(packet, ensure_ascii=False)};",
        f"const validDataset: Dataset = {json.dumps(dataset, ensure_ascii=False)};",
        f"const validEvent: RunEvent = {json.dumps(event, ensure_ascii=False)};",
        "// @ts-expect-error required records field must not be optional",
        f"const missingRequired: PaymentPacket = {json.dumps(missing_packet, ensure_ascii=False)};",
        "// @ts-expect-error schema enum values must stay closed",
        f"const invalidEnum: Dataset = {json.dumps(invalid_dataset, ensure_ascii=False)};",
        "// @ts-expect-error closed object types reject unknown fields",
        f"const extraField: PaymentPacket = {json.dumps(extra_packet, ensure_ascii=False)};",
        "void [validPacket, validDataset, validEvent, missingRequired, invalidEnum, extraField];",
        "",
    ))
    typescript_module = typescript_root / "lib/typescript.js"
    virtual_file = ROOT / "contracts/v1/generated/__p02_typecheck__.ts"
    script = (
        r"""const path = require('node:path');
const ts = require(__TYPESCRIPT_MODULE__);
const virtualFile = path.resolve(__VIRTUAL_FILE__);
const virtualText = __VIRTUAL_TEXT__;
const options = {
  target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler,
  strict: true,
  noEmit: true,
  skipLibCheck: true
};
const host = ts.createCompilerHost(options);
const originalGetSourceFile = host.getSourceFile.bind(host);
host.getSourceFile = (fileName, languageVersion, onError, shouldCreateNewSourceFile) =>
  path.resolve(fileName) === virtualFile
    ? ts.createSourceFile(fileName, virtualText, languageVersion, true)
    : originalGetSourceFile(fileName, languageVersion, onError, shouldCreateNewSourceFile);
const program = ts.createProgram([virtualFile], options, host);
const diagnostics = ts.getPreEmitDiagnostics(program);
console.log(JSON.stringify({diagnostics: diagnostics.map(item => ({code: item.code, message: ts.flattenDiagnosticMessageText(item.messageText, '\n')}))}));
if (diagnostics.length) process.exitCode = 1;
"""
        .replace("__TYPESCRIPT_MODULE__", json.dumps(_node_path(typescript_module)))
        .replace("__VIRTUAL_FILE__", json.dumps(_node_path(virtual_file)))
        .replace("__VIRTUAL_TEXT__", json.dumps(source, ensure_ascii=False))
    )
    result = subprocess.run([*node, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    checks.check(result.returncode == 0, "TypeScript positive/negative assignment checks failed: " + (result.stderr.strip() or result.stdout.strip()))
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    report = json.loads(lines[-1]) if lines else {}
    checks.equal(report.get("diagnostics"), [], "@ts-expect-error must prove each negative type assignment was rejected")


def _gate_g06(checks: Checks) -> None:
    bundle, schema_sha = _load_bundle()
    schema_path = ROOT / "contracts/v1/schema.json"
    schema_raw_sha = hashlib.sha256(schema_path.read_bytes()).hexdigest()
    checks.equal(schema_sha, schema_raw_sha, "generator schema digest must match the frozen source bytes")
    outputs = {name: GENERATED / name for name in ("models.py", "contracts.ts", "field-map.json", "boundary.ts", "boundary-fixtures.json")}
    for path in outputs.values():
        checks.check(path.is_file(), f"generated output is required and source-backed: {path.name}")
    field_map = _read_json(outputs["field-map.json"])
    checks.equal(field_map.get("schema_source_sha256"), schema_sha, "field map must bind to the exact schema SHA256")
    checks.equal(field_map, _field_map(_formal_objects(bundle), schema_sha), "field map must match every formal schema property")

    models_source = outputs["models.py"].read_text(encoding="utf-8")
    types_source = outputs["contracts.ts"].read_text(encoding="utf-8")
    for source, marker in ((models_source, f"sha256: {schema_sha}"), (types_source, f"sha256: {schema_sha}")):
        checks.check(marker in source, "generated type header must declare current schema SHA256")
    python_tree = ast.parse(models_source)
    python_fields: dict[str, set[str]] = {}
    for node in python_tree.body:
        if isinstance(node, ast.ClassDef):
            python_fields[node.name] = {child.target.id for child in node.body if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name)}
    ts_fields: dict[str, set[str]] = {}
    for match in re.finditer(r"export type (\w+) = \{(?P<body>.*?)\n\};", types_source, flags=re.S):
        ts_fields[match.group(1)] = set(re.findall(r'^\s*"([^"\n]+)"\??\s*:', match.group("body"), flags=re.M))
    for name, specification in field_map["objects"].items():
        type_name = specification["type_name"]
        field_names = {field["name"] for field in specification["fields"]}
        checks.equal(python_fields.get(type_name), field_names, f"Python type fields must match {name} schema fields")
        checks.equal(ts_fields.get(type_name), field_names, f"TypeScript type fields must match {name} schema fields")

    spec = importlib.util.spec_from_file_location("p02_generated_contract_models", outputs["models.py"])
    if spec is None or spec.loader is None:
        raise RuntimeError("generated Python models cannot be imported")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    # Resolve annotations on inline TypedDicts too; top-level reflection alone
    # would miss a broken nested-union or nested-object alias path.
    for type_name, declared_fields in python_fields.items():
        model = getattr(module, type_name, None)
        checks.check(model is not None and typing.is_typeddict(model), f"generated Python object {type_name} must be a resolvable TypedDict")
        reflected = typing.get_type_hints(model, include_extras=True)
        checks.equal(set(reflected), declared_fields, f"Python reflected annotations must resolve for every inline and named object {type_name}")
    for name, specification in field_map["objects"].items():
        model = getattr(module, specification["type_name"], None)
        checks.check(model is not None and typing.is_typeddict(model), f"{name} must reflect as a Python TypedDict")
        reflected = typing.get_type_hints(model, include_extras=True)
        checks.equal(set(reflected), {field["name"] for field in specification["fields"]}, f"Python reflected type hints must match {name} schema fields")

    tls = bundle["$defs"].get("tls_profile")
    checks.check(isinstance(tls, dict) and "allOf" in tls, "TLS profile must preserve its conditional profile relation")
    _validate_type_generation_schema(tls, bundle, "$defs.tls_profile")
    checks.assertions += 1
    for mutation, label in (
        (lambda value: value["allOf"][0]["then"]["properties"].update(undeclared_member={"const": "x"}), "undeclared conditional member"),
        (lambda value: value["allOf"][0]["then"]["properties"].update(expected_group={"type": "integer"}), "conditional field type change"),
    ):
        modified = copy.deepcopy(tls)
        mutation(modified)
        checks.raises(lambda modified=modified: _validate_type_generation_schema(modified, bundle, "$defs.tls_profile"), ValueError, "type generator must reject " + label)

    fixtures_path = outputs["boundary-fixtures.json"]
    fixtures = _read_json(fixtures_path)
    errors_registry, errors_sha = _load_errors()
    del errors_registry
    checks.equal(fixtures.get("schema_source_sha256"), schema_sha, "boundary fixtures must bind to the schema digest")
    checks.equal(fixtures.get("errors_source_sha256"), errors_sha, "boundary fixtures must bind to the error registry digest")
    regex_checks = fixtures.get("regex_pattern_checks")
    checks.check(isinstance(regex_checks, dict), "boundary fixtures must carry schema-derived cross-language regex checks")
    for name in ("controlled_ref", "algorithm_id", "uuid", "sha256"):
        checks.equal(regex_checks[name]["pattern"], bundle["$defs"][name]["pattern"], f"TypeScript regex test for {name} must use the frozen schema pattern")
    for name, fixture in fixtures.items():
        if name.endswith("_source_sha256") or name == "regex_pattern_checks":
            continue
        if isinstance(fixture, list):
            for index, item in enumerate(fixture):
                _python_fixture(checks, f"{name}_{index}", item)
        else:
            _python_fixture(checks, name, fixture)

    typescript_root = ROOT / "web/node_modules/.pnpm/typescript@6.0.3/node_modules/typescript"
    tsc = typescript_root / "bin/tsc"
    if not tsc.is_file():
        raise RuntimeError("frozen frontend TypeScript 6.0.3 compiler is unavailable; G06 cannot PASS")
    node = _node_prefix()
    result = subprocess.run(
        [
            *node,
            _node_path(tsc),
            "--noEmit",
            "--strict",
            "--target",
            "ES2022",
            "--module",
            "ESNext",
            "--moduleResolution",
            "Bundler",
            "--skipLibCheck",
            _node_path(outputs["contracts.ts"]),
            _node_path(outputs["boundary.ts"]),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    checks.check(result.returncode == 0, "private frontend TypeScript compiler failed: " + (result.stderr.strip() or result.stdout.strip()))
    _run_typescript_assignments(checks, typescript_root)
    _run_typescript_boundary(checks, fixtures_path, outputs["boundary.ts"])

    result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/contracts/generate_types.py"), "--check"], cwd=ROOT, capture_output=True, text=True, timeout=30, check=False)
    checks.check(result.returncode == 0, "generated Python/TypeScript outputs are stale: " + (result.stderr.strip() or result.stdout.strip()))


def main() -> int:
    gate_id = sys.argv[1] if len(sys.argv) == 2 else ""
    if gate_id not in GATES:
        print(json.dumps({"gate_id": gate_id, "status": "FAIL", "assertions": 0, "skipped": 0, "error": "expected one registered P02-G01..P02-G06 identifier"}))
        return 2
    checks = Checks(gate_id)
    status = "PASS"
    error = None
    try:
        {"P02-G01": _gate_g01, "P02-G02": _gate_g02, "P02-G03": _gate_g03, "P02-G04": _gate_g04, "P02-G05": _gate_g05, "P02-G06": _gate_g06}[gate_id](checks)
        if checks.assertions < 1:
            raise AssertionError("gate executed zero assertions")
    except Exception as exc:
        status = "FAIL"
        error = f"{type(exc).__name__}: {exc}"
    report = {"gate_id": gate_id, "status": status, "assertions": checks.assertions, "skipped": 0, "known_limits": []}
    if error:
        report["error"] = error
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
