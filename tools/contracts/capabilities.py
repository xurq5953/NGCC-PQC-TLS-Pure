"""Semantic checks for algorithm manifests and effective capability records."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .canonical_encoding import load_json
from .errors import ContractError
from .schema_validation import validate_instance, validate_schema_bundle


_ROOT = Path(__file__).resolve().parents[2]
_SCHEMA_PATH = _ROOT / "contracts" / "v1" / "schema.json"
_GLOBAL_LENGTH_LIMITS = {
    "public_key_max_bytes": 16 * 1024 * 1024,
    "private_key_max_bytes": 64 * 1024 * 1024,
    "signature_max_bytes": 1024 * 1024,
    "ciphertext_max_bytes": 16 * 1024 * 1024,
}
_SIGNATURE_OPERATIONS = {"keygen", "sign_batch", "verify_batch", "benchmark"}
_KEM_OPERATIONS = {"keygen", "kem_roundtrip", "benchmark"}


def _fail(code: str, message: str, field: str | None = None) -> None:
    raise ContractError(code, message, field)


def _load_bundle() -> dict[str, Any]:
    try:
        raw = _SCHEMA_PATH.read_bytes()
    except OSError as error:
        raise ContractError("SCHEMA_INVALID", "the merged contract schema is unavailable", "schema") from error
    bundle = load_json(raw)
    if not isinstance(bundle, dict):
        _fail("SCHEMA_INVALID", "the merged contract schema must be an object", "schema")
    validate_schema_bundle(bundle)
    return bundle


def _schema(name: str, bundle: dict[str, Any]) -> dict[str, Any]:
    definitions = bundle.get("$defs")
    schema = definitions.get(name) if isinstance(definitions, dict) else None
    if not isinstance(schema, dict):
        _fail("SCHEMA_INVALID", "the merged contract schema is missing a required definition", name)
    return schema


def _triple(value: dict[str, Any]) -> tuple[str, str, str]:
    return value["algorithm_id"], value["parameter_set_id"], value["implementation_id"]


def _check_manifest_semantics(value: dict[str, Any]) -> None:
    expected_registration = ":".join(_triple(value))
    if value["registration_id"] != expected_registration:
        _fail("SCHEMA_INVALID", "registration_id must equal the flat algorithm triple", "registration_id")

    kind = value["kind"]
    operations = set(value["operations"])
    if kind == "signature":
        if not {"keygen", "sign_batch", "verify_batch"} <= operations or not operations <= _SIGNATURE_OPERATIONS:
            _fail("SCHEMA_INVALID", "signature manifest operations do not match its kind", "operations")
        if value["signature_length_mode"] not in {"fixed", "variable"}:
            _fail("SCHEMA_INVALID", "signature manifests require a signature length mode", "signature_length_mode")
        if value["key_format"]["ciphertext"] is not None:
            _fail("SCHEMA_INVALID", "signature manifests cannot declare a ciphertext format", "key_format.ciphertext")
        if value["length_bounds"]["ciphertext_max_bytes"] is not None:
            _fail("SCHEMA_INVALID", "signature manifests cannot declare a ciphertext bound", "length_bounds.ciphertext_max_bytes")
    elif kind == "kem":
        if not {"keygen", "kem_roundtrip"} <= operations or not operations <= _KEM_OPERATIONS:
            _fail("SCHEMA_INVALID", "KEM manifest operations do not match its kind", "operations")
        if value["signature_length_mode"] is not None:
            _fail("SCHEMA_INVALID", "KEM manifests cannot declare a signature length mode", "signature_length_mode")
        if value["key_format"]["signature"] is not None or value["length_bounds"]["signature_max_bytes"] is not None:
            _fail("SCHEMA_INVALID", "KEM manifests cannot declare signature data", "key_format.signature")

    applicable_bounds = (
        ("public_key_max_bytes", "private_key_max_bytes", "signature_max_bytes")
        if kind == "signature"
        else ("public_key_max_bytes", "private_key_max_bytes", "ciphertext_max_bytes")
    )
    has_unknown_size = False
    for field, maximum in _GLOBAL_LENGTH_LIMITS.items():
        size = value["length_bounds"][field]
        if field not in applicable_bounds:
            continue
        if size is None:
            has_unknown_size = True
        elif type(size) is not int or size < 1 or size > maximum:
            _fail("LIMIT_EXCEEDED", "manifest length bound exceeds the global contract limit", f"length_bounds.{field}")
    if has_unknown_size and value["length_reason_code"] is None:
        _fail("SCHEMA_INVALID", "unknown length bounds require a reason code", "length_reason_code")

    formats = value["key_format"]
    applicable_formats = ("public_key", "private_key", "signature") if kind == "signature" else ("public_key", "private_key", "ciphertext")
    if any(formats[field] is None for field in applicable_formats) and value["length_reason_code"] is None:
        _fail("SCHEMA_INVALID", "unknown applicable key formats require a reason code", "length_reason_code")


def validate_manifest(value: dict[str, Any], *, bundle: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate one declared registration and its cross-field invariants."""
    active_bundle = bundle if bundle is not None else _load_bundle()
    validate_instance(value, _schema("algorithm_manifest", active_bundle), active_bundle)
    if not isinstance(value, dict):
        _fail("SCHEMA_INVALID", "algorithm manifest must be an object")
    _check_manifest_semantics(value)
    return value


def _check_capability_semantics(value: dict[str, Any]) -> None:
    declared = value["declared"]
    built = value["built"]
    selftest_passed = value["selftest_passed"]
    runtime_compatible = value["runtime_compatible"]
    available = value["available"]

    if built and not declared:
        _fail("SCHEMA_INVALID", "an undeclared registration cannot be built", "built")
    if selftest_passed and not built:
        _fail("SCHEMA_INVALID", "a registration cannot pass self-test before it is built", "selftest_passed")
    if runtime_compatible and not built:
        _fail("SCHEMA_INVALID", "runtime compatibility requires a built binary", "runtime_compatible")
    if available is not (declared and built and selftest_passed and runtime_compatible):
        _fail("SCHEMA_INVALID", "available must equal the conjunction of the four capability gates", "available")

    if built:
        if value["build_id"] is None or value["binary_sha256"] is None:
            _fail("SCHEMA_INVALID", "built registrations require build and binary evidence", "build_id")
    elif value["build_id"] is not None or value["binary_sha256"] is not None:
        _fail("SCHEMA_INVALID", "unbuilt registrations cannot claim build or binary evidence", "build_id")

    if available:
        if value["reason_code"] is not None:
            _fail("SCHEMA_INVALID", "available capability records cannot carry an unavailable reason", "reason_code")
        if value["implementation_evidence"] is None:
            _fail("SCHEMA_INVALID", "available registrations require implementation evidence", "implementation_evidence")
        requested = value["requested_implementation"]
        actual = value["actual_implementation"]
        if requested in {"ref", "avx2"} and actual != requested:
            _fail("IMPLEMENTATION_UNVERIFIED", "the requested implementation was not proven; fallback is forbidden", "actual_implementation")
    elif value["reason_code"] is None:
        _fail("SCHEMA_INVALID", "unavailable capability records require a reason code", "reason_code")


def validate_capability(value: dict[str, Any], *, bundle: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate one effective capability record, including availability evidence."""
    active_bundle = bundle if bundle is not None else _load_bundle()
    validate_instance(value, _schema("effective_capabilities", active_bundle), active_bundle)
    if not isinstance(value, dict):
        _fail("SCHEMA_INVALID", "effective capability must be an object")
    _check_capability_semantics(value)
    return value


def _as_records(values: Any, field: str) -> list[dict[str, Any]]:
    if not isinstance(values, (list, tuple)):
        _fail("SCHEMA_INVALID", "registries must be arrays of records", field)
    if any(not isinstance(item, dict) for item in values):
        _fail("SCHEMA_INVALID", "registry entries must be objects", field)
    return list(values)


def resolve_signature(
    selection: dict[str, Any],
    manifests: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    capabilities: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    bundle: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve an exact declared signature triple to its effective capability."""
    active_bundle = bundle if bundle is not None else _load_bundle()
    validate_instance(selection, _schema("algorithm_selection", active_bundle), active_bundle)
    if selection is None or not isinstance(selection, dict):
        _fail("SCHEMA_INVALID", "signature selection must be an object")
    all_manifests = _as_records(manifests, "manifests")
    all_capabilities = _as_records(capabilities, "capabilities")
    checked_manifests = [validate_manifest(item, bundle=active_bundle) for item in all_manifests]
    checked_capabilities = [validate_capability(item, bundle=active_bundle) for item in all_capabilities]

    selected = _triple(selection)
    manifest_matches = [item for item in checked_manifests if _triple(item) == selected]
    if not manifest_matches:
        same_parameter = any(item["algorithm_id"] == selected[0] and item["parameter_set_id"] == selected[1] for item in checked_manifests)
        if same_parameter:
            _fail("UNKNOWN_IMPLEMENTATION", "the selected implementation is not registered", "implementation_id")
        _fail("NOT_DECLARED", "the selected algorithm triple is not declared", "algorithm_id")
    if len(manifest_matches) != 1:
        _fail("CONTENT_CONFLICT", "the algorithm triple has duplicate manifests", "registration_id")
    manifest = manifest_matches[0]
    if manifest["kind"] != "signature":
        _fail("SCHEMA_INVALID", "KEM registrations cannot be used for payment signatures", "kind")

    capability_matches = [item for item in checked_capabilities if _triple(item) == selected]
    if len(capability_matches) != 1:
        if not capability_matches:
            _fail("IMPLEMENTATION_UNAVAILABLE", "no effective capability record exists for this registration", "available")
        _fail("CONTENT_CONFLICT", "the algorithm triple has duplicate capability records", "implementation_id")
    capability = capability_matches[0]
    if not capability["declared"]:
        _fail("NOT_DECLARED", "the selected registration is not declared", "declared")
    if not capability["available"]:
        _fail(capability["reason_code"] or "IMPLEMENTATION_UNAVAILABLE", "the selected registration is unavailable", "available")
    return manifest, capability
