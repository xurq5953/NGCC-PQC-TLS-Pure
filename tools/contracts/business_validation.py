"""Reference validators for the shared business contract.

This module deliberately delegates primitive encoding rules to
``canonical_encoding`` and resolves shared definitions from the merged
``contracts/v1/schema.json``. It validates data shape and cross-field business
invariants; it does not verify signatures or mint trusted instructions.
"""

from __future__ import annotations

import json
import math
from contextvars import ContextVar
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any

from . import canonical_encoding as encoding
from .errors import ContractError
from .schema_validation import CompiledSchemaBundle

_ROOT = Path(__file__).resolve().parents[2]
_SCHEMA_PATH = _ROOT / "contracts" / "v1" / "schema.json"
_MAX_PACKET_BODY = 16 * 1024 * 1024
_ACTIVE_BUNDLE: ContextVar[dict[str, Any] | None] = ContextVar("business_contract_bundle", default=None)
_ACTIVE_SCHEMA: ContextVar[CompiledSchemaBundle | None] = ContextVar("business_contract_schema", default=None)


def _fail(code: str, message: str, field: str | None = None) -> None:
    raise ContractError(code, message, field)


@lru_cache(maxsize=1)
def _read_formal_defs() -> dict[str, Any]:
    try:
        value = encoding.load_json(_SCHEMA_PATH.read_bytes())
    except (OSError, UnicodeError) as error:
        raise RuntimeError(f"cannot load merged business contract definitions: {_SCHEMA_PATH}") from error
    definitions = value.get("$defs") if isinstance(value, dict) else None
    if not isinstance(definitions, dict):
        raise RuntimeError("contracts/v1/schema.json has no merged $defs object")
    return definitions


def _load_defs() -> dict[str, Any]:
    active = _ACTIVE_BUNDLE.get()
    if active is not None:
        definitions = active.get("$defs")
        if not isinstance(definitions, dict):
            raise RuntimeError("active contract bundle has no merged $defs object")
        return definitions
    return _read_formal_defs()


def _with_bundle(function):
    """Accept the assembled in-memory bundle while retaining strict standalone loading."""

    @wraps(function)
    def wrapped(value: Any, *args: Any, bundle: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        # An outer business validation owns one immutable schema snapshot.
        # Reuse it for primitive refs and nested validators, never for instances.
        active_bundle = _ACTIVE_BUNDLE.get()
        if _ACTIVE_SCHEMA.get() is not None and (bundle is None or bundle is active_bundle):
            return function(value, *args, **kwargs)
        if bundle is not None and (not isinstance(bundle, dict) or not isinstance(bundle.get("$defs"), dict)):
            raise RuntimeError("bundle must be the assembled schema.json object with $defs")
        token = _ACTIVE_BUNDLE.set(bundle if bundle is not None else active_bundle)
        try:
            compiled = CompiledSchemaBundle(bundle if bundle is not None else {"$defs": _load_defs()})
            schema_token = _ACTIVE_SCHEMA.set(compiled)
            try:
                return function(value, *args, **kwargs)
            finally:
                _ACTIVE_SCHEMA.reset(schema_token)
        finally:
            _ACTIVE_BUNDLE.reset(token)

    return wrapped


def _validate_schema(schema: dict[str, Any], value: Any, field: str | None = None) -> None:
    """Delegate shared definitions to the canonical P02 schema validator."""
    try:
        from .schema_validation import validate_instance
    except ImportError as error:
        raise RuntimeError("P02 schema_validation is not available") from error
    validate_instance(value, schema, {"$defs": _load_defs()}, path=f"$.{field}" if field else "$")


def _check_ref(name: str, value: Any, field: str | None = None) -> None:
    compiled = _ACTIVE_SCHEMA.get()
    if compiled is not None:
        compiled.validate_definition(name, value, path=f"$.{field}" if field else "$")
        return
    schema = _load_defs().get(name)
    if not isinstance(schema, dict):
        raise RuntimeError(f"shared definition is missing: {name}")
    _validate_schema(schema, value, field)


def _exact_object(value: Any, fields: tuple[str, ...], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail("SCHEMA_INVALID", f"{label} must be an object")
    unknown = [key for key in value if key not in fields]
    if unknown:
        _fail("UNKNOWN_FIELD", f"unknown {label} field: {unknown[0]}", str(unknown[0]))
    missing = [name for name in fields if name not in value]
    if missing:
        _fail("SCHEMA_INVALID", f"missing {label} field: {missing[0]}", missing[0])
    return value


def _nonempty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        _fail("SCHEMA_INVALID", "expected non-empty string", field)
    return value


@_with_bundle
def validate_item_result(value: Any) -> dict[str, Any]:
    """Validate one result while keeping UNKNOWN distinct from failure/success."""
    _check_ref("item_result", value, "item_result")
    state = value["state"]
    if value["duplicate"] and state != "ACCEPTED":
        _fail("RESULT_INCOMPLETE", "duplicate is only valid for ACCEPTED items", "duplicate")
    if state == "ACCEPTED":
        if value["valid"] is not True or value["payload_digest"] is None or value["reason_code"] is not None:
            _fail("RESULT_INCOMPLETE", "ACCEPTED requires valid=true, a payload digest, and no reason", "state")
    elif state == "REJECTED":
        if value["reason_code"] is None:
            _fail("RESULT_INCOMPLETE", "REJECTED requires a reason code", "reason_code")
        if value["reason_code"] == "SIGNATURE_INVALID" and value["valid"] is not False:
            _fail("RESULT_INCOMPLETE", "SIGNATURE_INVALID requires valid=false", "valid")
        if value["duplicate"]:
            _fail("RESULT_INCOMPLETE", "rejected items cannot be duplicates", "duplicate")
    elif state == "UNKNOWN":
        if value["valid"] is not None or value["reason_code"] is None or value["duplicate"]:
            _fail("RESULT_INCOMPLETE", "UNKNOWN requires valid=null, a reason, and duplicate=false", "state")
    elif state == "NOT_SENT":
        if value["valid"] is not None or value["reason_code"] is None or value["duplicate"]:
            _fail("RESULT_INCOMPLETE", "NOT_SENT requires valid=null, a reason, and duplicate=false", "state")
    elif state == "PENDING":
        if value["valid"] is not None or value["reason_code"] is not None or value["duplicate"]:
            _fail("RESULT_INCOMPLETE", "PENDING cannot imply a decision or duplicate", "state")
    return value


@_with_bundle
def validate_attempt(value: Any) -> dict[str, Any]:
    """Validate attempt lifecycle without turning transport uncertainty into a decision."""
    _check_ref("attempt", value, "attempt")
    state = value["state"]
    if state != "SENT" and value["ended_at"] is None:
        _fail("RESULT_INCOMPLETE", "terminal attempt requires ended_at", "ended_at")
    if state in {"UNKNOWN", "TRANSPORT_FAILED"} and value["reason_code"] is None:
        _fail("RESULT_INCOMPLETE", f"{state} attempt requires a reason code", "reason_code")
    if value["duplicate"] and state != "CONFIRMED":
        _fail("RESULT_INCOMPLETE", "only a confirmed response can establish a duplicate Attempt", "duplicate")
    return value


@_with_bundle
def validate_acceptance_result(value: Any) -> dict[str, Any]:
    """Validate the single-item result returned by accept_verified."""
    fields = ("schema_version", "run_id", "item")
    result = _exact_object(value, fields, "acceptance_result")
    _check_ref("schema_version", result["schema_version"], "schema_version")
    _check_ref("uuid", result["run_id"], "run_id")
    validate_item_result(result["item"])
    if result["item"]["state"] not in {"ACCEPTED", "REJECTED"}:
        _fail("RESULT_INCOMPLETE", "acceptance result item must be ACCEPTED or REJECTED", "item.state")
    return result


@_with_bundle
def validate_packet_result(value: Any) -> dict[str, Any]:
    """Validate the internal multi-item response used by the bank HTTP adapter."""
    fields = ("schema_version", "run_id", "packet_id", "request_id", "items", "accepted_count", "rejected_count", "duplicate_count")
    result = _exact_object(value, fields, "packet_result")
    _check_ref("schema_version", result["schema_version"], "schema_version")
    for name in ("run_id", "packet_id", "request_id"):
        _check_ref("uuid", result[name], name)
    items = result["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        _fail("LIMIT_EXCEEDED", "packet result requires 1..100 items", "items")
    seen: set[str] = set()
    accepted = rejected = duplicates = 0
    for item in items:
        validate_item_result(item)
        if item["payment_id"] in seen:
            _fail("CONTENT_CONFLICT", "packet result item IDs must be unique", "items.payment_id")
        seen.add(item["payment_id"])
        if item["state"] == "ACCEPTED":
            accepted += 1
        elif item["state"] == "REJECTED":
            rejected += 1
        else:
            _fail("RESULT_INCOMPLETE", "packet response items must be ACCEPTED or REJECTED", "items.state")
        duplicates += int(item["duplicate"])
    for name, actual in (("accepted_count", accepted), ("rejected_count", rejected), ("duplicate_count", duplicates)):
        _check_ref("count", result[name], name)
        if result[name] != actual:
            _fail("RESULT_INCOMPLETE", f"{name} does not match response items", name)
    return result


@_with_bundle
def validate_run_event(value: Any) -> dict[str, Any]:
    """Validate event payload relationships; sequence monotonicity belongs to storage."""
    fields = ("schema_version", "run_id", "seq", "event_type", "state", "elapsed_ms", "occurred_at", "payment_id", "packet_id", "item_result", "reason_code")
    event = _exact_object(value, fields, "run_event")
    _check_ref("schema_version", event["schema_version"], "schema_version")
    _check_ref("uuid", event["run_id"], "run_id")
    if type(event["seq"]) is not int or event["seq"] < 0:
        _fail("LIMIT_EXCEEDED", "event seq must be a nonnegative integer", "seq")
    _check_ref("event_type", event["event_type"], "event_type")
    _validate_schema({"anyOf": [{"$ref": "#/$defs/run_state"}, {"type": "null"}]}, event["state"], "state")
    _validate_schema({"anyOf": [{"type": "number", "minimum": 0}, {"type": "null"}]}, event["elapsed_ms"], "elapsed_ms")
    _check_ref("timestamp", event["occurred_at"], "occurred_at")
    _validate_schema({"anyOf": [{"$ref": "#/$defs/entity_id"}, {"type": "null"}]}, event["payment_id"], "payment_id")
    _validate_schema({"anyOf": [{"$ref": "#/$defs/uuid"}, {"type": "null"}]}, event["packet_id"], "packet_id")
    if event["item_result"] is not None:
        validate_item_result(event["item_result"])
    _check_ref("reason_code", event["reason_code"], "reason_code")
    kind = event["event_type"]
    if kind == "STATE_CHANGED" and event["state"] is None:
        _fail("RESULT_INCOMPLETE", "STATE_CHANGED requires a state", "state")
    if kind in {"PACKET_SENT", "ATTEMPT_RESULT"} and event["packet_id"] is None:
        _fail("RESULT_INCOMPLETE", f"{kind} requires packet_id", "packet_id")
    if kind == "ITEM_RESULT":
        if event["item_result"] is None or event["payment_id"] is None:
            _fail("RESULT_INCOMPLETE", "ITEM_RESULT requires item_result and payment_id")
        if event["item_result"]["payment_id"] != event["payment_id"]:
            _fail("RUN_CONTEXT_MISMATCH", "event payment_id does not match item_result", "payment_id")
    if kind == "RECOVERY_REQUIRED" and event["state"] != "RECOVERY_REQUIRED":
        _fail("RESULT_INCOMPLETE", "RECOVERY_REQUIRED event requires the matching state", "state")
    if kind == "FINAL_RESULT" and event["state"] not in _TERMINAL_STATES:
        _fail("RESULT_INCOMPLETE", "FINAL_RESULT requires a terminal state", "state")
    if kind == "ERROR" and event["reason_code"] is None:
        _fail("RESULT_INCOMPLETE", "ERROR event requires a reason code", "reason_code")
    return event


@_with_bundle
def validate_dataset(value: Any) -> dict[str, Any]:
    """Validate Dataset shape, frozen ordering, and the canonical B05 digest."""
    fields = ("schema_version", "dataset_id", "state", "generator_version", "seed", "currency", "items", "dataset_digest", "created_at")
    dataset = _exact_object(value, fields, "dataset")
    _check_ref("schema_version", dataset["schema_version"], "schema_version")
    _check_ref("uuid", dataset["dataset_id"], "dataset_id")
    _check_ref("dataset_state", dataset["state"], "state")
    _nonempty_string(dataset["generator_version"], "generator_version")
    if type(dataset["seed"]) is not int or not 0 <= dataset["seed"] <= 0xFFFFFFFF:
        _fail("LIMIT_EXCEEDED", "business seed must be uint32", "seed")
    if dataset["currency"] != "CNY":
        _fail("SCHEMA_INVALID", "dataset currency must be CNY", "currency")
    _check_ref("timestamp", dataset["created_at"], "created_at")
    if not isinstance(dataset["items"], list):
        _fail("SCHEMA_INVALID", "dataset items must be an array", "items")
    ordered = encoding.sorted_payments(dataset["items"])
    if dataset["state"] == "FROZEN":
        if dataset["items"] != ordered:
            _fail("INVALID_ENCODING", "frozen dataset items must be sorted by ASCII payment_id", "items")
        _check_ref("sha256", dataset["dataset_digest"], "dataset_digest")
        expected = encoding.dataset_digest(dataset["items"])
        if dataset["dataset_digest"] != expected:
            _fail("DATASET_CONFLICT", "frozen dataset digest does not match canonical bytes", "dataset_digest")
    elif dataset["dataset_digest"] is not None:
        _fail("SCHEMA_INVALID", "draft dataset digest must be null", "dataset_digest")
    return dataset


@_with_bundle
def validate_payment_packet(value: Any, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate packet syntax and payload bindings; this does not verify signatures."""
    fields = ("run_id", "packet_id", "request_id", "records")
    packet = _exact_object(value, fields, "payment_packet")
    for name in ("run_id", "packet_id", "request_id"):
        _check_ref("uuid", packet[name], name)
    records = packet["records"]
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        _fail("LIMIT_EXCEEDED", "packet must contain 1..100 records", "records")
    seen: set[str] = set()
    for index, raw_record in enumerate(records):
        prefix = f"records[{index}]"
        record = _exact_object(raw_record, ("payment_id", "payload_b64", "signature_b64"), prefix)
        _check_ref("entity_id", record["payment_id"], f"{prefix}.payment_id")
        if record["payment_id"] in seen:
            _fail("CONTENT_CONFLICT", "packet contains duplicate payment_id", f"{prefix}.payment_id")
        seen.add(record["payment_id"])
        payload_bytes = encoding.decode_base64(record["payload_b64"], encoding.MAX_PAYLOAD)
        signature = encoding.decode_base64(record["signature_b64"], encoding.MAX_SIGNATURE)
        context, payment = encoding.decode_payload(payload_bytes)
        if context["run_id"] != packet["run_id"]:
            _fail("RUN_CONTEXT_MISMATCH", "packet run_id does not match signed payload", f"{prefix}.payload_b64")
        if payment["payment_id"] != record["payment_id"]:
            _fail("RUN_CONTEXT_MISMATCH", "packet payment_id does not match signed payload", f"{prefix}.payment_id")
        _validate_manifest_signature_limit(manifest, len(signature), f"{prefix}.signature_b64")
    try:
        compact_body = json.dumps(packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as error:
        raise ContractError("SCHEMA_INVALID", "packet is not valid JSON data") from error
    if len(compact_body) > _MAX_PACKET_BODY:
        _fail("LIMIT_EXCEEDED", "packet JSON body exceeds 16 MiB")
    return packet


def _validate_manifest_signature_limit(manifest: dict[str, Any] | None, actual: int, field: str) -> None:
    """Apply the frozen manifest's signature bound when one is supplied."""
    if manifest is None:
        return
    if not isinstance(manifest, dict):
        _fail("SCHEMA_INVALID", "manifest must be an object", "manifest")
    if manifest.get("kind") != "signature":
        _fail("SCHEMA_INVALID", "payment packet requires a signature manifest", "manifest.kind")
    bounds = manifest.get("length_bounds")
    if not isinstance(bounds, dict):
        _fail("SCHEMA_INVALID", "manifest length_bounds is required", "manifest.length_bounds")
    maximum = bounds.get("signature_max_bytes")
    if type(maximum) is not int:
        _fail("SCHEMA_INVALID", "signature manifest bound must be an integer", "manifest.length_bounds.signature_max_bytes")
    if not 1 <= maximum <= encoding.MAX_SIGNATURE:
        _fail("SCHEMA_INVALID", "manifest signature bound is outside the global limit", "manifest.length_bounds.signature_max_bytes")
    if actual > maximum:
        _fail("LIMIT_EXCEEDED", "signature exceeds manifest bound", field)


@_with_bundle
def validate_run_context(value: Any) -> dict[str, Any]:
    """Validate registered RunContext references and public metadata only."""
    fields = (
        "schema_version",
        "run_id",
        "dataset_id",
        "dataset_digest",
        "payer_id",
        "algorithm_id",
        "parameter_set_id",
        "key_id",
        "public_key_ref",
        "public_key_format",
        "public_key_digest",
        "tls_profile_id",
        "session_auth_ref",
        "allowed_records",
    )
    context = _exact_object(value, fields, "run_context")
    _check_ref("schema_version", context["schema_version"], "schema_version")
    _check_ref("uuid", context["run_id"], "run_id")
    _check_ref("uuid", context["dataset_id"], "dataset_id")
    _check_ref("sha256", context["dataset_digest"], "dataset_digest")
    _check_ref("entity_id", context["payer_id"], "payer_id")
    for name in ("algorithm_id", "parameter_set_id", "tls_profile_id"):
        _check_ref("algorithm_id", context[name], name)
    _check_ref("entity_id", context["key_id"], "key_id")
    _check_ref("controlled_ref", context["public_key_ref"], "public_key_ref")
    _check_ref("sha256", context["public_key_digest"], "public_key_digest")
    _check_ref("controlled_ref", context["session_auth_ref"], "session_auth_ref")
    _nonempty_string(context["public_key_format"], "public_key_format")
    allowed = context["allowed_records"]
    if not isinstance(allowed, list) or not 1 <= len(allowed) <= 1000:
        _fail("LIMIT_EXCEEDED", "allowed_records must contain 1..1000 entries", "allowed_records")
    seen: set[str] = set()
    for index, item in enumerate(allowed):
        record = _exact_object(item, ("payment_id", "record_digest"), f"allowed_records[{index}]")
        _check_ref("entity_id", record["payment_id"], "payment_id")
        _check_ref("sha256", record["record_digest"], "record_digest")
        if record["payment_id"] in seen:
            _fail("CONTENT_CONFLICT", "allowed_records contains duplicate payment_id", "payment_id")
        seen.add(record["payment_id"])
    return context


@_with_bundle
def validate_run_config(value: Any) -> dict[str, Any]:
    """Validate an immutable Run configuration snapshot."""
    fields = (
        "schema_version",
        "run_id",
        "dataset_id",
        "dataset_digest",
        "generator_version",
        "algorithm",
        "tls_profile_id",
        "tls_profile",
        "packet_size",
        "concurrency",
        "threads",
        "connection_policy",
        "connect_timeout_s",
        "packet_timeout_s",
        "run_timeout_s",
        "timing_policy",
    )
    config = _exact_object(value, fields, "run_config")
    _check_ref("schema_version", config["schema_version"], "schema_version")
    _check_ref("uuid", config["run_id"], "run_id")
    _check_ref("uuid", config["dataset_id"], "dataset_id")
    _check_ref("sha256", config["dataset_digest"], "dataset_digest")
    _nonempty_string(config["generator_version"], "generator_version")
    _check_ref("algorithm_selection", config["algorithm"], "algorithm")
    _check_ref("algorithm_id", config["tls_profile_id"], "tls_profile_id")
    _check_ref("tls_profile", config["tls_profile"], "tls_profile")
    profile_id = config["tls_profile"].get("id") if isinstance(config["tls_profile"], dict) else None
    if profile_id != config["tls_profile_id"]:
        _fail("PROFILE_MISMATCH", "tls_profile.id must match tls_profile_id", "tls_profile.id")
    if type(config["packet_size"]) is not int or not 1 <= config["packet_size"] <= 100:
        _fail("LIMIT_EXCEEDED", "packet_size must be in 1..100", "packet_size")
    if type(config["concurrency"]) is not int or config["concurrency"] != 1:
        _fail("SCHEMA_INVALID", "concurrency is fixed at one", "concurrency")
    if type(config["threads"]) is not int or config["threads"] != 1:
        _fail("SCHEMA_INVALID", "threads is fixed at one", "threads")
    if config["connection_policy"] != "fresh_per_packet":
        _fail("SCHEMA_INVALID", "connection_policy must be fresh_per_packet", "connection_policy")
    for field, expected in (("connect_timeout_s", 10), ("packet_timeout_s", 120), ("run_timeout_s", 600)):
        if type(config[field]) is not int or config[field] != expected:
            _fail("SCHEMA_INVALID", f"{field} is fixed at {expected}", field)
    if config["timing_policy"] != "batch-monotonic-v1":
        _fail("SCHEMA_INVALID", "unknown timing policy", "timing_policy")
    return config


def _validate_counts(counts: Any, items: list[Any], state: str) -> None:
    _check_ref("counts", counts, "counts")
    tally = {name: 0 for name in ("ACCEPTED", "REJECTED", "NOT_SENT", "UNKNOWN", "PENDING")}
    seen: set[str] = set()
    for index, value in enumerate(items):
        try:
            validate_item_result(value)
        except ContractError as error:
            raise ContractError(error.code, str(error), f"items[{index}].{error.field}" if error.field else f"items[{index}]") from error
        payment_id = value["payment_id"]
        if payment_id in seen:
            _fail("CONTENT_CONFLICT", "run items contain duplicate payment_id", "items.payment_id")
        seen.add(payment_id)
        tally[value["state"]] += 1
    mapping = {"accepted": "ACCEPTED", "rejected": "REJECTED", "not_sent": "NOT_SENT", "unknown": "UNKNOWN", "pending": "PENDING"}
    for count_name, item_state in mapping.items():
        if counts[count_name] != tally[item_state]:
            _fail("RESULT_INCOMPLETE", f"counts.{count_name} does not match item states", f"counts.{count_name}")
    if counts["total"] != len(items) or counts["total"] != sum(counts[name] for name in mapping):
        _fail("RESULT_INCOMPLETE", "counts.total does not equal item-state sum", "counts.total")
    terminal = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}
    if state in terminal and counts["pending"] != 0:
        _fail("RESULT_INCOMPLETE", "terminal Run must have pending=0", "counts.pending")
    if state == "COMPLETED" and (counts["accepted"] != counts["total"] or any(counts[name] for name in ("rejected", "not_sent", "unknown", "pending"))):
        _fail("RESULT_INCOMPLETE", "COMPLETED requires every item to be ACCEPTED", "state")
    if state == "COMPLETED_WITH_REJECTIONS" and counts["rejected"] == 0:
        _fail("RESULT_INCOMPLETE", "COMPLETED_WITH_REJECTIONS requires at least one rejection", "state")


@_with_bundle
def validate_run_result(value: Any) -> dict[str, Any]:
    """Validate Run result fields, count conservation, terminal state, and throughput."""
    fields = (
        "schema_version",
        "run_id",
        "state",
        "mode",
        "config",
        "counts",
        "items",
        "attempts",
        "timings",
        "accepted_throughput",
        "throughput_reason_code",
        "acceptance_curve",
        "environment_digest",
        "build_ids",
        "combined_change",
        "error",
    )
    result = _exact_object(value, fields, "run_result")
    _check_ref("schema_version", result["schema_version"], "schema_version")
    _check_ref("uuid", result["run_id"], "run_id")
    _check_ref("run_state", result["state"], "state")
    _check_ref("display_mode", result["mode"], "mode")
    validate_run_config(result["config"])
    if result["config"]["run_id"] != result["run_id"]:
        _fail("RUN_CONTEXT_MISMATCH", "config.run_id does not match result run_id", "config.run_id")
    if not isinstance(result["items"], list) or len(result["items"]) > 1000:
        _fail("LIMIT_EXCEEDED", "run items must contain at most 1000 entries", "items")
    _validate_counts(result["counts"], result["items"], result["state"])
    if not isinstance(result["attempts"], list):
        _fail("SCHEMA_INVALID", "attempts must be an array", "attempts")
    attempt_ids: set[str] = set()
    for index, attempt in enumerate(result["attempts"]):
        validate_attempt(attempt)
        if attempt["run_id"] != result["run_id"]:
            _fail("RUN_CONTEXT_MISMATCH", "attempt run_id does not match result", f"attempts[{index}].run_id")
        if attempt["attempt_id"] in attempt_ids:
            _fail("CONTENT_CONFLICT", "attempt_id must be unique", f"attempts[{index}].attempt_id")
        attempt_ids.add(attempt["attempt_id"])
        if not set(attempt["payment_ids"]) <= {item["payment_id"] for item in result["items"]}:
            _fail("RUN_CONTEXT_MISMATCH", "Attempt contains an item outside this Run", "attempts.payment_ids")
    if result["counts"]["duplicate_attempts"] != sum(attempt["duplicate"] for attempt in result["attempts"]):
        _fail("RESULT_INCOMPLETE", "duplicate_attempts counts confirmed duplicate HTTP Attempts", "counts.duplicate_attempts")
    _check_ref("timings", result["timings"], "timings")
    timing_names = ("sign_compute_ns", "verify_compute_ns", "native_wall_ms", "batch_elapsed_ms", "tls_phase_observed_ms")
    reasons = result["timings"]["reason_codes"]
    _exact_object(reasons, timing_names, "timings.reason_codes")
    for name in timing_names:
        if result["timings"][name] is None and reasons[name] is None:
            _fail("RESULT_INCOMPLETE", "null timing requires a reason code", f"timings.reason_codes.{name}")
        if result["timings"][name] is not None and reasons[name] is not None:
            _fail("RESULT_INCOMPLETE", "measured timing must not carry an absence reason", f"timings.reason_codes.{name}")
    throughput = result["accepted_throughput"]
    reason = result["throughput_reason_code"]
    _check_ref("reason_code", reason, "throughput_reason_code")
    elapsed = result["timings"]["batch_elapsed_ms"]
    if elapsed is None or elapsed == 0:
        if throughput is not None or reason is None:
            _fail("RESULT_INCOMPLETE", "unknown or zero elapsed time requires null throughput and reason", "accepted_throughput")
    else:
        if isinstance(throughput, bool) or not isinstance(throughput, (int, float)) or not math.isfinite(throughput) or throughput < 0:
            _fail("SCHEMA_INVALID", "accepted_throughput must be non-negative or null", "accepted_throughput")
        expected = result["counts"]["accepted"] / (elapsed / 1000)
        if not math.isclose(float(throughput), expected, rel_tol=1e-12, abs_tol=1e-12) or reason is not None:
            _fail("RESULT_INCOMPLETE", "accepted_throughput must use unique accepted items and batch elapsed time", "accepted_throughput")
    curve = result["acceptance_curve"]
    if not isinstance(curve, list):
        _fail("SCHEMA_INVALID", "acceptance_curve must be an array", "acceptance_curve")
    if result["counts"]["accepted"] == 0 and curve:
        _fail("RESULT_INCOMPLETE", "acceptance curve cannot report points with no accepted items", "acceptance_curve")
    prior_elapsed = -math.inf
    prior_accepted = 0
    for index, point in enumerate(curve):
        _exact_object(point, ("elapsed_ms", "unique_accepted"), f"acceptance_curve[{index}]")
        elapsed_ms = point["elapsed_ms"]
        if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or not math.isfinite(elapsed_ms) or elapsed_ms < 0:
            _fail("SCHEMA_INVALID", "curve elapsed_ms must be non-negative", f"acceptance_curve[{index}].elapsed_ms")
        _check_ref("count", point["unique_accepted"], f"acceptance_curve[{index}].unique_accepted")
        if elapsed_ms < prior_elapsed or point["unique_accepted"] < prior_accepted:
            _fail("SCHEMA_INVALID", "acceptance curve must be monotonic", "acceptance_curve")
        if point["unique_accepted"] > result["counts"]["accepted"]:
            _fail("RESULT_INCOMPLETE", "curve cannot exceed the Run accepted count", f"acceptance_curve[{index}].unique_accepted")
        if elapsed is not None and elapsed_ms > elapsed:
            _fail("RESULT_INCOMPLETE", "curve elapsed_ms cannot exceed batch elapsed time", f"acceptance_curve[{index}].elapsed_ms")
        prior_elapsed = elapsed_ms
        prior_accepted = point["unique_accepted"]
    if result["state"] in _TERMINAL_STATES and result["counts"]["accepted"]:
        if not curve or curve[-1]["unique_accepted"] != result["counts"]["accepted"]:
            _fail("RESULT_INCOMPLETE", "terminal acceptance curve must close at the accepted count", "acceptance_curve")
    _check_ref("sha256", result["environment_digest"], "environment_digest")
    if not isinstance(result["build_ids"], list):
        _fail("SCHEMA_INVALID", "build_ids must be an array", "build_ids")
    for index, build_id in enumerate(result["build_ids"]):
        _check_ref("controlled_ref", build_id, f"build_ids[{index}]")
    if type(result["combined_change"]) is not bool:
        _fail("SCHEMA_INVALID", "combined_change must be boolean", "combined_change")
    _validate_schema({"anyOf": [{"$ref": "#/$defs/error"}, {"type": "null"}]}, result["error"], "error")
    return result


_NORMAL_TRANSITIONS = {
    "QUEUED": {"PREFLIGHT"},
    "PREFLIGHT": {"PREPARING"},
    "PREPARING": {"RUNNING"},
    "RUNNING": {"FINALIZING"},
    "FINALIZING": {"COMPLETED", "COMPLETED_WITH_REJECTIONS"},
    "RECOVERY_REQUIRED": set(),
}
_TERMINAL_STATES = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}


@_with_bundle
def validate_transition(before: Any, after: Any) -> Any:
    """Validate a Run state transition; accepts state strings or objects with ``state``."""

    def state_of(value: Any, name: str) -> str:
        state = value.get("state") if isinstance(value, dict) else value
        _check_ref("run_state", state, name)
        return state

    prior = state_of(before, "before.state")
    next_state = state_of(after, "after.state")
    if prior == next_state:
        return after
    allowed = set(_NORMAL_TRANSITIONS.get(prior, set()))
    if prior not in _TERMINAL_STATES:
        allowed.update({"FAILED", "CANCELLED", "RECOVERY_REQUIRED"})
    if next_state not in allowed:
        _fail("INVALID_STATE_TRANSITION", f"Run transition {prior} -> {next_state} is not allowed", "state")
    return after
