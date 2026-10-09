"""Strict validator for the deliberately small Contract 1.0.0 schema subset."""

from __future__ import annotations

import datetime as _datetime
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .canonical_encoding import decode_base64
from .errors import ContractError

_TYPES = {"array", "boolean", "integer", "null", "number", "object", "string"}
_SCHEMA_KEYS = {
    "$ref",
    "type",
    "enum",
    "const",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "anyOf",
    "allOf",
    "if",
    "then",
    "else",
    "format",
    "x-nfc",
    "x-utf8-max-bytes",
    "x-base64-max-bytes",
    "x-no-dotdot",
    "description",
    "title",
}
_BUNDLE_KEYS = {"$schema", "$id", "schema_version", "description", "title", "$defs", "x-formal-objects"}
_SCHEMA_REF = re.compile(r"^#/\$defs/([A-Za-z0-9_-]+)$")
_DATETIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})$")


def _fail(code: str, message: str, field: str | None = None) -> None:
    raise ContractError(code, message, field)


def _schema_error(message: str, field: str | None = None) -> None:
    _fail("SCHEMA_INVALID", message, field)


def _is_json_integer(value: Any) -> bool:
    return type(value) is int


def _is_finite_number(value: Any) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _same_json_value(left: Any, right: Any) -> bool:
    """Compare JSON values without Python's bool-is-an-int equality quirk."""
    # Compiled schemas freeze their JSON containers; instance types stay strict.
    if isinstance(left, dict) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_same_json_value(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(_same_json_value(a, b) for a, b in zip(left, right))
    if type(left) is not type(right):
        return False
    return left == right


def _pointer_target(bundle: Mapping[str, Any], ref: str, field: str) -> Mapping[str, Any]:
    match = _SCHEMA_REF.fullmatch(ref)
    if match is None:
        _schema_error("only closed #/$defs/name references are supported", field)
    definitions = bundle.get("$defs")
    name = match.group(1)
    if not isinstance(definitions, Mapping) or name not in definitions:
        _schema_error("schema reference does not resolve inside this bundle", field)
    target = definitions[name]
    if not isinstance(target, Mapping):
        _schema_error("referenced definition must be a schema object", field)
    return target


def _check_schema_node(schema: Any, bundle: dict[str, Any], path: str, seen: set[int]) -> None:
    if type(schema) is bool:
        return
    if not isinstance(schema, dict):
        _schema_error("schema node must be an object", path)
    if any(not isinstance(key, str) for key in schema):
        _schema_error("schema keywords must be strings", path)
    identity = id(schema)
    if identity in seen:
        return
    seen.add(identity)

    unknown = set(schema) - _SCHEMA_KEYS
    if unknown:
        _schema_error("unsupported schema keyword", f"{path}.{sorted(unknown)[0]}")

    if "$ref" in schema:
        if not isinstance(schema["$ref"], str):
            _schema_error("$ref must be a string", f"{path}.$ref")
        _pointer_target(bundle, schema["$ref"], f"{path}.$ref")
    if "type" in schema:
        value = schema["type"]
        types = value if isinstance(value, list) else [value]
        if not types or any(not isinstance(item, str) or item not in _TYPES for item in types):
            _schema_error("type must name supported JSON types", f"{path}.type")
        if len(set(types)) != len(types):
            _schema_error("type list contains duplicates", f"{path}.type")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        _schema_error("enum must be a nonempty array", f"{path}.enum")
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties):
            _schema_error("properties must be an object keyed by strings", f"{path}.properties")
        for key, child in properties.items():
            _check_schema_node(child, bundle, f"{path}.properties.{key}", seen)
    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
            _schema_error("required must be an array of strings", f"{path}.required")
        if len(set(required)) != len(required):
            _schema_error("required contains duplicates", f"{path}.required")
        if "properties" in schema and not set(required) <= set(schema["properties"]):
            _schema_error("required member is not declared in properties", f"{path}.required")
    if "additionalProperties" in schema:
        child = schema["additionalProperties"]
        if type(child) is not bool and not isinstance(child, dict):
            _schema_error("additionalProperties must be boolean or a schema", f"{path}.additionalProperties")
        if isinstance(child, dict):
            _check_schema_node(child, bundle, f"{path}.additionalProperties", seen)
    if "items" in schema:
        _check_schema_node(schema["items"], bundle, f"{path}.items", seen)

    for keyword in ("minItems", "maxItems", "minLength", "maxLength", "x-utf8-max-bytes", "x-base64-max-bytes"):
        if keyword in schema and (not _is_json_integer(schema[keyword]) or schema[keyword] < 0):
            _schema_error(f"{keyword} must be a nonnegative integer", f"{path}.{keyword}")
    for keyword in ("minimum", "maximum"):
        if keyword in schema and (not _is_finite_number(schema[keyword]) or type(schema[keyword]) is bool):
            _schema_error(f"{keyword} must be a finite number", f"{path}.{keyword}")
    for minimum, maximum in (("minItems", "maxItems"), ("minLength", "maxLength"), ("minimum", "maximum")):
        if minimum in schema and maximum in schema and schema[minimum] > schema[maximum]:
            _schema_error(f"{minimum} cannot exceed {maximum}", path)
    if "uniqueItems" in schema and type(schema["uniqueItems"]) is not bool:
        _schema_error("uniqueItems must be boolean", f"{path}.uniqueItems")
    for keyword in ("x-nfc", "x-no-dotdot"):
        if keyword in schema and type(schema[keyword]) is not bool:
            _schema_error(f"{keyword} must be boolean", f"{path}.{keyword}")
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            _schema_error("pattern must be a string", f"{path}.pattern")
        try:
            re.compile(schema["pattern"])
        except re.error as error:
            raise ContractError("SCHEMA_INVALID", "invalid schema regular expression", f"{path}.pattern") from error
    if "format" in schema and schema["format"] != "date-time":
        _schema_error("only format=date-time is supported", f"{path}.format")
    for keyword in ("anyOf", "allOf"):
        if keyword in schema:
            branches = schema[keyword]
            if not isinstance(branches, list) or not branches:
                _schema_error(f"{keyword} must be a nonempty array", f"{path}.{keyword}")
            for index, child in enumerate(branches):
                _check_schema_node(child, bundle, f"{path}.{keyword}[{index}]", seen)
    for keyword in ("if", "then", "else"):
        if keyword in schema:
            _check_schema_node(schema[keyword], bundle, f"{path}.{keyword}", seen)


def validate_schema_bundle(bundle: dict[str, Any]) -> None:
    """Check bundle shape, supported keywords, and closed internal references."""
    if not isinstance(bundle, dict):
        _schema_error("schema bundle must be an object")
    if any(not isinstance(key, str) for key in bundle):
        _schema_error("schema bundle members must use string keys")
    unknown = set(bundle) - _BUNDLE_KEYS
    if unknown:
        _schema_error("unsupported schema bundle member", f"$.{sorted(unknown)[0]}")
    definitions = bundle.get("$defs")
    if not isinstance(definitions, dict):
        _schema_error("schema bundle requires a $defs object", "$.$defs")
    if "schema_version" in bundle and bundle["schema_version"] != "1.0.0":
        _schema_error("unsupported schema version", "$.schema_version")
    if "x-formal-objects" in bundle:
        formal_objects = bundle["x-formal-objects"]
        if not isinstance(formal_objects, list) or any(not isinstance(name, str) for name in formal_objects):
            _schema_error("x-formal-objects must be an array of definition names", "$.x-formal-objects")
        if len(set(formal_objects)) != len(formal_objects):
            _schema_error("x-formal-objects contains duplicates", "$.x-formal-objects")
        if any(name not in definitions for name in formal_objects):
            _schema_error("x-formal-objects contains an undefined definition", "$.x-formal-objects")
    for name, schema in definitions.items():
        if not isinstance(name, str) or not name:
            _schema_error("definition names must be nonempty strings", "$.$defs")
        _check_schema_node(schema, bundle, f"$.$defs.{name}", set())


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return type(value) is bool
    if expected == "integer":
        return type(value) is int
    if expected == "number":
        return _is_finite_number(value)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return False


def _matches_date_time(value: str) -> bool:
    if _DATETIME.fullmatch(value) is None:
        return False
    try:
        parsed = _datetime.datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _assert_json_instance(value: Any, path: str, active: set[int]) -> None:
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            _schema_error("JSON numbers must be finite", path)
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeError as error:
            raise ContractError("SCHEMA_INVALID", "string is not valid Unicode", path) from error
        return
    if isinstance(value, (list, dict)):
        identity = id(value)
        if identity in active:
            _schema_error("cyclic Python values are not JSON instances", path)
        active.add(identity)
        if isinstance(value, list):
            for index, item in enumerate(value):
                _assert_json_instance(item, f"{path}[{index}]", active)
        else:
            for key, item in value.items():
                if not isinstance(key, str):
                    _schema_error("object member names must be strings", path)
                _assert_json_instance(item, f"{path}.{key}", active)
        active.remove(identity)
        return
    _schema_error("value is not representable as JSON", path)


def _validate(value: Any, schema: Any, bundle: Mapping[str, Any], path: str, ref_stack: set[tuple[str, int]]) -> None:
    if type(schema) is bool:
        if not schema:
            _schema_error("value is rejected by a false schema", path)
        return
    if not isinstance(schema, Mapping):
        _schema_error("schema node must be an object", path)

    if "$ref" in schema:
        ref = schema["$ref"]
        target = _pointer_target(bundle, ref, f"{path}.$ref")
        marker = (ref, id(value))
        if marker in ref_stack:
            _schema_error("cyclic instance/reference pair is unsupported", path)
        _validate(value, target, bundle, path, ref_stack | {marker})

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], (list, tuple)) else [schema["type"]]
        if not any(_matches_type(value, expected) for expected in types):
            _schema_error("value has the wrong JSON type", path)
    if "const" in schema and not _same_json_value(value, schema["const"]):
        _schema_error("value does not match const", path)
    if "enum" in schema and not any(_same_json_value(value, item) for item in schema["enum"]):
        _schema_error("value is outside the allowed enum", path)

    if "anyOf" in schema:
        failures = 0
        for branch in schema["anyOf"]:
            try:
                _validate(value, branch, bundle, path, ref_stack)
                break
            except ContractError:
                failures += 1
        if failures == len(schema["anyOf"]):
            _schema_error("value does not match any allowed schema", path)
    if "allOf" in schema:
        for branch in schema["allOf"]:
            _validate(value, branch, bundle, path, ref_stack)
    if "if" in schema:
        try:
            _validate(value, schema["if"], bundle, path, ref_stack)
            condition = True
        except ContractError:
            condition = False
        branch = schema.get("then") if condition else schema.get("else")
        if branch is not None:
            _validate(value, branch, bundle, path, ref_stack)

    if isinstance(value, dict):
        if any(not isinstance(name, str) for name in value):
            _schema_error("object member names must be strings", path)
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                _schema_error("required object member is missing", f"{path}.{name}")
        for name, member in value.items():
            child_path = f"{path}.{name}"
            if name in properties:
                _validate(member, properties[name], bundle, child_path, ref_stack)
            elif schema.get("additionalProperties", True) is False:
                _fail("UNKNOWN_FIELD", "unknown object member", child_path)
            elif isinstance(schema.get("additionalProperties"), Mapping):
                _validate(member, schema["additionalProperties"], bundle, child_path, ref_stack)

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            _fail("LIMIT_EXCEEDED", "array has too few items", path)
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            _fail("LIMIT_EXCEEDED", "array has too many items", path)
        if schema.get("uniqueItems") is True:
            for index, member in enumerate(value):
                if any(_same_json_value(member, previous) for previous in value[:index]):
                    _schema_error("array items must be unique", path)
        if "items" in schema:
            for index, member in enumerate(value):
                _validate(member, schema["items"], bundle, f"{path}[{index}]", ref_stack)

    if isinstance(value, str):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeError as error:
            raise ContractError("SCHEMA_INVALID", "string is not valid Unicode", path) from error
        if "minLength" in schema and len(value) < schema["minLength"]:
            _fail("LIMIT_EXCEEDED", "string is shorter than its minimum", path)
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            _fail("LIMIT_EXCEEDED", "string exceeds its character limit", path)
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            _schema_error("string does not match the required pattern", path)
        if schema.get("format") == "date-time" and not _matches_date_time(value):
            _schema_error("string is not an RFC 3339 date-time", path)
        if schema.get("x-nfc") and unicodedata.normalize("NFC", value) != value:
            _schema_error("string must use NFC normalization", path)
        if "x-utf8-max-bytes" in schema:
            try:
                size = len(value.encode("utf-8", errors="strict"))
            except UnicodeError as error:
                raise ContractError("SCHEMA_INVALID", "string is not valid Unicode", path) from error
            if size > schema["x-utf8-max-bytes"]:
                _fail("LIMIT_EXCEEDED", "string exceeds its UTF-8 byte limit", path)
        if "x-base64-max-bytes" in schema:
            try:
                decode_base64(value, schema["x-base64-max-bytes"])
            except ContractError as error:
                raise ContractError(error.code, str(error), path) from error
        if schema.get("x-no-dotdot") and ".." in value:
            _schema_error("reference token contains a forbidden dot-dot sequence", path)

    if type(value) in (int, float):
        if not _is_finite_number(value):
            _schema_error("number must be finite", path)
        if "minimum" in schema and value < schema["minimum"]:
            _fail("LIMIT_EXCEEDED", "number is below its minimum", path)
        if "maximum" in schema and value > schema["maximum"]:
            _fail("LIMIT_EXCEEDED", "number exceeds its maximum", path)


def validate_instance(value: Any, schema: dict[str, Any], bundle: dict[str, Any], path: str = "$") -> Any:
    """Validate an instance against one schema node and return the same value."""
    validate_schema_bundle(bundle)
    _check_schema_node(schema, bundle, f"{path}.$schema", set())
    _assert_json_instance(value, path, set())
    _validate(value, schema, bundle, path, set())
    return value


def _freeze_schema(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({name: _freeze_schema(item) for name, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_schema(item) for item in value)
    return value


def _snapshot_schema(value: Any, path: str, active: set[int]) -> Any:
    """Copy plain JSON containers without invoking caller-defined copy hooks."""
    if value is None or type(value) in (bool, int, float, str):
        return value
    if type(value) not in (dict, list):
        _schema_error("compiled schema requires plain JSON values", path)
    identity = id(value)
    if identity in active:
        _schema_error("cyclic schema containers are not JSON", path)
    active.add(identity)
    try:
        if type(value) is list:
            return [_snapshot_schema(item, f"{path}[{index}]", active) for index, item in enumerate(value)]
        result = {}
        for name, item in value.items():
            if type(name) is not str:
                _schema_error("schema member names must be plain strings", path)
            result[name] = _snapshot_schema(item, f"{path}.{name}", active)
        return result
    finally:
        active.remove(identity)


@dataclass(frozen=True, slots=True, init=False)
class CompiledSchemaBundle:
    """Validated immutable snapshot for repeated definitions within one operation.

    This reuses schema metadata only. Every instance still undergoes the complete
    JSON, shape, reference and value checks. Mutable caller bundles continue to
    use validate_instance, or must be compiled into a fresh independent snapshot.
    """

    _bundle: Mapping[str, Any]

    def __init__(self, bundle: dict[str, Any]) -> None:
        if type(bundle) is not dict:
            _schema_error("compiled schema bundle must be a plain JSON object")
        snapshot = _snapshot_schema(bundle, "$schema", set())
        _assert_json_instance(snapshot, "$schema", set())
        validate_schema_bundle(snapshot)
        object.__setattr__(self, "_bundle", _freeze_schema(snapshot))

    def validate_definition(self, name: str, value: Any, path: str = "$") -> Any:
        definitions = self._bundle["$defs"]
        if name not in definitions:
            _schema_error("unknown contract object", name)
        _assert_json_instance(value, path, set())
        _validate(value, definitions[name], self._bundle, path, set())
        return value
