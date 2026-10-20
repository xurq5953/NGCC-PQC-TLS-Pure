"""Generate the Python and TypeScript views of the frozen P02 schema."""
from __future__ import annotations

import argparse
import hashlib
import json
import keyword
from pathlib import Path
import re
import sys
from typing import Any

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCHEMA_PATH = ROOT / "contracts/v1/schema.json"
OUTPUT_DIR = ROOT / "contracts/v1/generated"
_PYTHON_MEMBER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SNAKE_KEY = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("schema contains a duplicate JSON member")
        value[key] = item
    return value


def _registered_formal_objects() -> set[str]:
    from tools.contracts.assemble_schema import FORMAL
    return set(FORMAL)


def _load_schema() -> tuple[dict[str, Any], str]:
    raw = SCHEMA_PATH.read_bytes()
    document = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_strict_pairs)
    if not isinstance(document, dict) or not isinstance(document.get("$defs"), dict):
        raise ValueError("schema.json must contain a $defs object")
    formal = document.get("x-formal-objects")
    if (not isinstance(formal, list) or set(formal) != _registered_formal_objects()
            or any(not isinstance(name, str) or not name for name in formal)
            or len(set(formal)) != len(formal)):
        raise ValueError("schema.json must list all registered unique x-formal-objects names")
    return document, hashlib.sha256(raw).hexdigest()


def _load_errors() -> tuple[dict[str, Any], str]:
    path = ROOT / "contracts/v1/errors.json"
    raw = path.read_bytes()
    registry = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_strict_pairs)
    if not isinstance(registry, dict) or any(not isinstance(code, str) or not isinstance(record, dict)
                                              for code, record in registry.items()):
        raise ValueError("errors.json must map fixed error codes to records")
    if any(type(record.get("bank_http_status")) is not int for record in registry.values()):
        raise ValueError("every fixed error code needs an integer bank HTTP status")
    return registry, hashlib.sha256(raw).hexdigest()


def _words(value: str) -> list[str]:
    words = re.findall(r"[A-Za-z]+|[0-9]+", value)
    return words or ["Contract"]


def _type_name(value: str) -> str:
    name = "".join(word[:1].upper() + word[1:] for word in _words(value))
    return "T" + name if name[:1].isdigit() else name


def _py_literal(value: Any) -> str:
    if value is None:
        return "None"
    if value is True:
        return "True"
    if value is False:
        return "False"
    if isinstance(value, str):
        return repr(value)
    return repr(value)


def _ts_literal(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _decode_pointer_part(value: str) -> str:
    return value.replace("~1", "/").replace("~0", "~")


def _resolve_pointer(document: dict[str, Any], reference: str) -> Any:
    if not reference.startswith("#/"):
        raise ValueError("only local JSON Schema references are allowed: " + reference)
    current: Any = document
    for part in reference[2:].split("/"):
        key = _decode_pointer_part(part)
        if isinstance(current, list):
            current = current[int(key)]
        elif isinstance(current, dict):
            current = current[key]
        else:
            raise ValueError("JSON Schema reference does not resolve: " + reference)
    return current


def _inferred_types(schema: Any, document: dict[str, Any], seen: set[int] | None = None) -> set[str]:
    """Return the JSON value types a schema can describe, when inferable."""
    if not isinstance(schema, dict):
        return set()
    visited = set() if seen is None else seen
    if id(schema) in visited:
        return set()
    visited.add(id(schema))
    reference = schema.get("$ref")
    if isinstance(reference, str):
        return _inferred_types(_resolve_pointer(document, reference), document, visited)
    declared = schema.get("type")
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list) and all(isinstance(item, str) for item in declared):
        return set(declared)
    if isinstance(schema.get("properties"), dict):
        return {"object"}
    if "const" in schema:
        value = schema["const"]
        return {"null" if value is None else "boolean" if type(value) is bool else
                "integer" if type(value) is int else "number" if type(value) is float else
                "string" if isinstance(value, str) else "array" if isinstance(value, list) else
                "object" if isinstance(value, dict) else "unknown"}
    if isinstance(schema.get("enum"), list):
        result: set[str] = set()
        for value in schema["enum"]:
            result.add("null" if value is None else "boolean" if type(value) is bool else
                       "integer" if type(value) is int else "number" if type(value) is float else
                       "string" if isinstance(value, str) else "array" if isinstance(value, list) else
                       "object" if isinstance(value, dict) else "unknown")
        return result
    return set()


def _literal_type(value: Any) -> str:
    return ("null" if value is None else "boolean" if type(value) is bool else
            "integer" if type(value) is int else "number" if type(value) is float else
            "string" if isinstance(value, str) else "array" if isinstance(value, list) else
            "object" if isinstance(value, dict) else "unknown")


def _normalized_types(values: set[str]) -> set[str]:
    # JSON Schema's integer values are members of the number type.
    return {"number" if value == "integer" else value for value in values}


def _validate_refinement_property(
    base: Any, refinement: Any, document: dict[str, Any], path: str
) -> None:
    """Accept only type-preserving literal refinements in a conditional branch."""
    if not isinstance(base, dict) or not isinstance(refinement, dict):
        raise ValueError("conditional refinement must be an object at " + path)
    unsupported = set(refinement) - {"type", "const", "enum"}
    if unsupported:
        raise ValueError("conditional refinement has unsupported keywords at " + path)
    if "type" in refinement:
        refined = refinement["type"]
        refined_types = {refined} if isinstance(refined, str) else set(refined) if isinstance(refined, list) else set()
        base_types = _inferred_types(base, document)
        if not refined_types or _normalized_types(refined_types) != _normalized_types(base_types):
            raise ValueError("conditional refinement changes or obscures a field type at " + path)
    allowed_types = _inferred_types(base, document)
    literals: list[Any] = []
    if "const" in refinement:
        literals.append(refinement["const"])
    if "enum" in refinement:
        enum_values = refinement["enum"]
        if not isinstance(enum_values, list) or not enum_values:
            raise ValueError("conditional enum refinement must be nonempty at " + path)
        literals.extend(enum_values)
    for value in literals:
        value_type = _literal_type(value)
        if not allowed_types or _normalized_types({value_type}) != _normalized_types(allowed_types):
            raise ValueError("conditional literal refinement changes a field type at " + path)


def _validate_conditional_allof(schema: dict[str, Any], document: dict[str, Any], path: str) -> None:
    """Validate the narrow if/then shape kept runtime-only by generated types."""
    base_properties = schema.get("properties")
    branches = schema.get("allOf")
    if schema.get("type") != "object" or not isinstance(base_properties, dict):
        raise ValueError("allOf type generation requires a complete base object at " + path)
    if not isinstance(branches, list) or not branches:
        raise ValueError("allOf must be a nonempty array at " + path)
    for index, branch in enumerate(branches):
        branch_path = f"{path}.allOf[{index}]"
        if not isinstance(branch, dict) or set(branch) != {"if", "then"}:
            raise ValueError("allOf type generation only supports exact if/then refinements at " + branch_path)
        for arm_name in ("if", "then"):
            arm = branch[arm_name]
            if not isinstance(arm, dict) or set(arm) - {"properties", "required"}:
                raise ValueError("conditional branch has unsupported structure at " + branch_path + "." + arm_name)
            properties = arm.get("properties", {})
            required = arm.get("required", [])
            if not isinstance(properties, dict) or not isinstance(required, list) or any(not isinstance(name, str) for name in required):
                raise ValueError("conditional branch has malformed properties or required at " + branch_path + "." + arm_name)
            names = set(properties) | set(required)
            unknown = names - set(base_properties)
            if unknown:
                raise ValueError("conditional branch adds undeclared object members at " + branch_path + ": " + ", ".join(sorted(unknown)))
            if arm_name == "if" and not required:
                raise ValueError("conditional if branch must explicitly select required discriminators at " + branch_path)
            if any(name not in properties for name in required):
                raise ValueError("conditional required member needs a property assertion at " + branch_path)
            for name, refinement in properties.items():
                _validate_refinement_property(base_properties[name], refinement, document, branch_path + "." + arm_name + "." + name)


def _validate_type_generation_schema(schema: Any, document: dict[str, Any], path: str) -> None:
    if isinstance(schema, list):
        for index, item in enumerate(schema):
            _validate_type_generation_schema(item, document, f"{path}[{index}]")
    elif isinstance(schema, dict):
        if "allOf" in schema:
            _validate_conditional_allof(schema, document, path)
        if ("if" in schema or "then" in schema or "else" in schema) and "allOf" not in schema:
            raise ValueError("conditional schema outside supported allOf form at " + path)
        for keyword in ("properties", "items", "additionalProperties", "anyOf", "oneOf"):
            child = schema.get(keyword)
            if isinstance(child, (dict, list)):
                if keyword == "properties" and isinstance(child, dict):
                    for name, value in child.items():
                        _validate_type_generation_schema(value, document, f"{path}.properties.{name}")
                else:
                    _validate_type_generation_schema(child, document, path + "." + keyword)


def _formal_objects(document: dict[str, Any]) -> dict[str, Any]:
    raw = document["x-formal-objects"]
    definitions = document["$defs"]
    if not isinstance(raw, list) or set(raw) != _registered_formal_objects() or len(set(raw)) != len(raw):
        raise ValueError("x-formal-objects must contain all registered unique definition names")
    result: dict[str, Any] = {}
    for name in raw:
        target = definitions.get(name) if isinstance(name, str) else None
        if not isinstance(target, dict) or (target.get("type") != "object" and not isinstance(target.get("properties"), dict)):
            raise ValueError("formal object must name an object definition: " + str(name))
        result[name] = target
    return result


def _inline_name(path: tuple[str, ...]) -> str:
    return _type_name("_".join(path) + "_inline")


def _collect_inline(schema: Any, path: tuple[str, ...],
                    result: dict[str, tuple[tuple[str, ...], dict[str, Any]]], *,
                    include_self: bool = True) -> None:
    if isinstance(schema, list):
        for index, item in enumerate(schema):
            _collect_inline(item, path + (str(index),), result)
    elif isinstance(schema, dict):
        if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
            if include_self:
                name = _inline_name(path)
                previous = result.get(name)
                if previous is not None and (previous[0] != path or previous[1] != schema):
                    raise ValueError("inline schema paths collide after type-name generation: " + name)
                result[name] = (path, schema)
            for key, child in schema["properties"].items():
                _collect_inline(child, path + (key,), result)
        for keyword in ("items", "additionalProperties"):
            child = schema.get(keyword)
            if isinstance(child, (dict, list)):
                _collect_inline(child, path + (keyword,), result)
        for keyword in ("anyOf", "oneOf", "allOf"):
            children = schema.get(keyword)
            if isinstance(children, list):
                _collect_inline(children, path + (keyword,), result)


def _union(types: list[str], none_type: str) -> str:
    unique = list(dict.fromkeys(types))
    return " | ".join(unique) if unique else none_type


def _type_for(schema: dict[str, Any], path: tuple[str, ...], language: str) -> str:
    if isinstance(schema.get("$ref"), str):
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError("code generation only supports $defs references: " + ref)
        name = _decode_pointer_part(ref.rsplit("/", 1)[1])
        return _type_name(name)

    for keyword in ("anyOf", "oneOf"):
        choices = schema.get(keyword)
        if isinstance(choices, list):
            return _union([_type_for(item, path + (keyword, str(index)), language)
                           for index, item in enumerate(choices)],
                          "Never" if language == "python" else "never")

    if "allOf" in schema and not (schema.get("type") == "object" and isinstance(schema.get("properties"), dict)):
        raise ValueError("only complete object allOf refinements are supported in generated types")

    if "const" in schema:
        literal = _py_literal(schema["const"]) if language == "python" else _ts_literal(schema["const"])
        return f"Literal[{literal}]" if language == "python" else literal
    if isinstance(schema.get("enum"), list):
        literals = [_py_literal(item) if language == "python" else _ts_literal(item) for item in schema["enum"]]
        return f"Literal[{', '.join(literals)}]" if language == "python" else _union(literals, "never")

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return _union([_type_for({"type": item}, path + (str(item),), language) for item in schema_type], "Never" if language == "python" else "never")
    if schema_type == "null":
        return "None" if language == "python" else "null"
    if schema_type == "string":
        return "str" if language == "python" else "string"
    if schema_type == "integer":
        return "int" if language == "python" else "number"
    if schema_type == "number":
        return "float" if language == "python" else "number"
    if schema_type == "boolean":
        return "bool" if language == "python" else "boolean"
    if schema_type == "array":
        item = schema.get("items", {})
        item_type = _type_for(item if isinstance(item, dict) else {}, path + ("items",), language)
        return f"list[{item_type}]" if language == "python" else f"Array<{item_type}>"
    if schema_type == "object" or "properties" in schema:
        if isinstance(schema.get("properties"), dict):
            return _inline_name(path)
        additional = schema.get("additionalProperties")
        value_type = _type_for(additional, path + ("additionalProperties",), language) if isinstance(additional, dict) else ("Any" if language == "python" else "unknown")
        return f"dict[str, {value_type}]" if language == "python" else f"Record<string, {value_type}>"
    return "Any" if language == "python" else "unknown"


def _schema_properties(schema: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        properties = {}
    required = schema.get("required", list(properties))
    if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
        raise ValueError("schema required must be an array of member names")
    unknown = set(required) - set(properties)
    if unknown:
        raise ValueError("schema requires undefined properties: " + ", ".join(sorted(unknown)))
    return properties, set(required)


def _py_object(name: str, schema: dict[str, Any], path: tuple[str, ...]) -> str:
    properties, required = _schema_properties(schema)
    lines = [f"class {name}(TypedDict):"]
    if not properties:
        if schema.get("additionalProperties") is False:
            return f"class {name}(TypedDict):\n    pass"
        return f"{name}: TypeAlias = dict[str, Any]"
    for key in sorted(properties):
        child = properties[key]
        if not isinstance(child, dict):
            raise ValueError("property schema must be an object: " + key)
        if not _PYTHON_MEMBER.fullmatch(key) or keyword.iskeyword(key):
            raise ValueError("schema member cannot be represented as a Python TypedDict field: " + key)
        value_type = _type_for(child, path + (key,), "python")
        annotation = value_type if key in required else f"NotRequired[{value_type}]"
        lines.append(f"    {key}: {annotation}")
    return "\n".join(lines)


def _ts_object(name: str, schema: dict[str, Any], path: tuple[str, ...]) -> str:
    properties, required = _schema_properties(schema)
    if not properties:
        if schema.get("additionalProperties") is False:
            return f"export type {name} = Record<string, never>;"
        return f"export type {name} = Record<string, unknown>;"
    lines = [f"export type {name} = {{"]
    for key in sorted(properties):
        child = properties[key]
        if not isinstance(child, dict):
            raise ValueError("property schema must be an object: " + key)
        if not _PYTHON_MEMBER.fullmatch(key) or keyword.iskeyword(key):
            raise ValueError("schema member cannot be represented as a Python TypedDict field: " + key)
        optional = "" if key in required else "?"
        value_type = _type_for(child, path + (key,), "typescript")
        lines.append(f"  {json.dumps(key, ensure_ascii=False)}{optional}: {value_type};")
    lines.append("};")
    return "\n".join(lines)


def _type_declaration(name: str, schema: dict[str, Any], path: tuple[str, ...], language: str) -> str:
    if schema.get("type") == "object" or isinstance(schema.get("properties"), dict):
        return _py_object(name, schema, path) if language == "python" else _ts_object(name, schema, path)
    alias = _type_for(schema, path, language)
    if language == "python":
        return f"{name}: TypeAlias = {alias}"
    return f"export type {name} = {alias};"


def _field_map(formal: dict[str, Any], source_sha256: str) -> dict[str, Any]:
    objects: dict[str, Any] = {}
    for raw_name in sorted(formal):
        schema = formal[raw_name]
        properties, required = _schema_properties(schema)
        entries = []
        for key in sorted(properties):
            field_schema = properties[key]
            if not isinstance(field_schema, dict):
                raise ValueError("property schema must be an object: " + key)
            entries.append({
                "name": key,
                "required": key in required,
                "python_type": _type_for(field_schema, (raw_name, key), "python"),
                "typescript_type": _type_for(field_schema, (raw_name, key), "typescript"),
            })
        objects[raw_name] = {"type_name": _type_name(raw_name), "fields": entries}
    return {"schema_source_sha256": source_sha256, "objects": objects}


def _referenced_definitions(schema: Any) -> set[str]:
    references: set[str] = set()
    if isinstance(schema, list):
        for item in schema:
            references.update(_referenced_definitions(item))
    elif isinstance(schema, dict):
        reference = schema.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/$defs/"):
            references.add(_decode_pointer_part(reference.rsplit("/", 1)[1]))
        else:
            for key in ("properties", "items", "additionalProperties", "anyOf", "oneOf"):
                child = schema.get(key)
                if isinstance(child, (dict, list)):
                    references.update(_referenced_definitions(child))
    return references


def _ordered_aliases(definitions: dict[str, Any], aliases: list[str]) -> list[str]:
    pending = set(aliases)
    ordered: list[str] = []
    while pending:
        ready = sorted(name for name in pending
                       if not ((_referenced_definitions(definitions[name]) & pending) - {name}))
        # A self-reference or mutually-recursive alias cannot be emitted as an
        # evaluated Python TypeAlias without lying about its runtime type.
        ready = [name for name in ready if name not in _referenced_definitions(definitions[name])]
        if not ready:
            raise ValueError("cyclic or unresolved type aliases cannot be represented safely")
        for name in ready:
            pending.remove(name)
            ordered.append(name)
    return ordered


def render(document: dict[str, Any], source_sha256: str) -> dict[str, bytes]:
    formal = _formal_objects(document)
    definitions = document["$defs"]
    if any(not isinstance(name, str) or not isinstance(value, dict) for name, value in definitions.items()):
        raise ValueError("all $defs entries must be named JSON Schema objects")
    for raw_name, definition in definitions.items():
        _validate_type_generation_schema(definition, document, "$defs." + raw_name)
    for raw_name, definition in formal.items():
        _validate_type_generation_schema(definition, document, "x-formal-objects." + raw_name)

    inline: dict[str, dict[str, Any]] = {}
    for raw_name, definition in definitions.items():
        _collect_inline(definition, (raw_name,), inline, include_self=False)
    for raw_name, definition in formal.items():
        _collect_inline(definition, (raw_name,), inline, include_self=False)

    python_parts = [
        f"# Generated from contracts/v1/schema.json; sha256: {source_sha256}",
        "# Regenerate with tools/contracts/generate_types.py.",
        "from __future__ import annotations",
        "from typing import Any, Literal, NotRequired, TypeAlias, TypedDict",
        "",
    ]
    ts_parts = [
        f"// Generated from contracts/v1/schema.json; sha256: {source_sha256}",
        "// Regenerate with tools/contracts/generate_types.py.",
        "",
    ]

    # Named inline object schemas are declared first; forward references are safe in both outputs.
    for name in sorted(inline):
        path, schema = inline[name]
        python_parts.append(_py_object(name, schema, path))
        ts_parts.append(_ts_object(name, schema, path))
    object_definitions = [name for name, schema in definitions.items()
                          if schema.get("type") == "object" or isinstance(schema.get("properties"), dict)]
    alias_definitions = [name for name in definitions if name not in object_definitions]
    declared_type_names = [_type_name(name) for name in definitions]
    inline_type_names = list(inline)
    if len(declared_type_names) != len(set(declared_type_names)):
        raise ValueError("$defs names collide after type-name generation")
    if set(declared_type_names) & set(inline_type_names):
        raise ValueError("inline and named schema type names collide")
    for raw_name in sorted(object_definitions):
        name = _type_name(raw_name)
        schema = definitions[raw_name]
        python_parts.append(_type_declaration(name, schema, (raw_name,), "python"))
        ts_parts.append(_type_declaration(name, schema, (raw_name,), "typescript"))
    for raw_name in _ordered_aliases(definitions, alias_definitions):
        name = _type_name(raw_name)
        schema = definitions[raw_name]
        python_parts.append(_type_declaration(name, schema, (raw_name,), "python"))
        ts_parts.append(_type_declaration(name, schema, (raw_name,), "typescript"))

    for raw_name in sorted(formal):
        alias = _type_name(raw_name)
        target = formal[raw_name]
        # A formal name may be a friendly alias to a differently named $defs object.
        if raw_name in definitions and target is definitions[raw_name]:
            continue
        schema_type = _type_for(target, (raw_name,), "python")
        ts_type = _type_for(target, (raw_name,), "typescript")
        if alias not in {_type_name(item) for item in definitions}:
            python_parts.append(f"{alias}: TypeAlias = {schema_type}")
            ts_parts.append(f"export type {alias} = {ts_type};")

    header = f"schema_source_sha256 = {source_sha256!r}"
    python_output = "\n\n".join([*python_parts[:4], header, *python_parts[4:]]).rstrip() + "\n"
    ts_output = "\n\n".join(ts_parts).rstrip() + "\n"
    field_map = json.dumps(_field_map(formal, source_sha256), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    registry, errors_sha256 = _load_errors()
    bank_status = {code: record["bank_http_status"] for code, record in registry.items()}
    boundary = _render_boundary_typescript(source_sha256, errors_sha256, bank_status).rstrip() + "\n"
    fixtures = _boundary_fixtures(document, source_sha256, errors_sha256)
    return {
        "models.py": python_output.encode("utf-8"),
        "contracts.ts": ts_output.encode("utf-8"),
        "field-map.json": field_map.encode("utf-8"),
        "boundary.ts": boundary.encode("utf-8"),
        "boundary-fixtures.json": fixtures.encode("utf-8"),
    }


def _render_boundary_typescript(schema_sha256: str, errors_sha256: str, bank_status: dict[str, int]) -> str:
    statuses = json.dumps(bank_status, sort_keys=True, separators=(",", ":"))
    source = r'''// Generated from contracts/v1/schema.json and errors.json.
// schema sha256: __SCHEMA_SHA256__
// errors sha256: __ERRORS_SHA256__
// Regenerate with tools/contracts/generate_types.py.
const BANK_ERROR_STATUS: Readonly<Record<string, number>> = __BANK_ERROR_STATUS__;

export class ContractBoundaryError extends Error {
  readonly code: string;
  readonly http_status?: number;

  constructor(code: string, message: string, httpStatus?: number) {
    super(message);
    this.name = 'ContractBoundaryError';
    this.code = code;
    this.http_status = httpStatus;
  }
}

function fail(code: string, message: string): never {
  throw new ContractBoundaryError(code, message);
}

function toSnakeCase(key: string): string {
  return key.replace(/(?<=[a-z])[A-Z]|(?<!^)[A-Z](?=[a-z])/g, '_$&').toLowerCase();
}

function normalizeKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(normalizeKeys);
  if (value !== null && typeof value === 'object') {
    const output: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value)) {
      if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(key)) {
        fail('SCHEMA_INVALID', 'response object has an invalid member name');
      }
      const canonical = toSnakeCase(key);
      if (!/^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/.test(canonical)) {
        fail('SCHEMA_INVALID', 'response object has a noncanonical member name');
      }
      if (Object.prototype.hasOwnProperty.call(output, canonical)) {
        fail('SCHEMA_INVALID', 'response aliases collide after snake_case normalization');
      }
      output[canonical] = normalizeKeys(item);
    }
    return output;
  }
  return value;
}

function isObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

export function normalizeControl(httpStatus: number, body: unknown): unknown {
  if (typeof httpStatus !== 'number' || !Number.isInteger(httpStatus) || httpStatus < 200 || httpStatus >= 300) {
    fail('CONTROL_API_ERROR', 'control API request failed');
  }
  if (!isObject(body) || Object.keys(body).length !== 3 ||
      !Object.prototype.hasOwnProperty.call(body, 'code') ||
      !Object.prototype.hasOwnProperty.call(body, 'msg') ||
      !Object.prototype.hasOwnProperty.call(body, 'data')) {
    fail('CONTROL_API_ERROR', 'control API response wrapper is invalid');
  }
  if (typeof body.code !== 'string' || body.code !== '0000') {
    fail('CONTROL_API_ERROR', 'control API request failed');
  }
  if (typeof body.msg !== 'string') {
    fail('CONTROL_API_ERROR', 'control API response wrapper is invalid');
  }
  return normalizeKeys(body.data);
}

function bankFailure(httpStatus: number, body: unknown): ContractBoundaryError {
  if (isObject(body) && typeof body.error_code === 'string' &&
      BANK_ERROR_STATUS[body.error_code] === httpStatus) {
    return new ContractBoundaryError(body.error_code, 'bank request failed', httpStatus);
  }
  return new ContractBoundaryError('HTTP_ERROR', 'bank request failed', httpStatus);
}

function assertSnakeDto(value: unknown): void {
  if (Array.isArray(value)) {
    for (const item of value) assertSnakeDto(item);
  } else if (isObject(value)) {
    for (const [key, item] of Object.entries(value)) {
      if (!/^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/.test(key)) {
        fail('SCHEMA_INVALID', 'bank response must use canonical snake_case keys');
      }
      assertSnakeDto(item);
    }
  }
}

export function normalizeBank(httpStatus: number, body: unknown): Record<string, unknown> {
  if (typeof httpStatus !== 'number' || !Number.isInteger(httpStatus)) {
    fail('HTTP_ERROR', 'bank HTTP status is invalid');
  }
  if (httpStatus !== 200) throw bankFailure(httpStatus, body);
  if (!isObject(body) || Object.keys(body).length === 0) {
    fail('SCHEMA_INVALID', 'bank response must be a nonempty raw object DTO');
  }
  if (Object.prototype.hasOwnProperty.call(body, 'code')) {
    fail('CONTROL_API_ERROR', 'bank endpoint returned a framework wrapper');
  }
  assertSnakeDto(body);
  return body;
}
'''
    return (source.replace("__SCHEMA_SHA256__", schema_sha256)
            .replace("__ERRORS_SHA256__", errors_sha256)
            .replace("__BANK_ERROR_STATUS__", statuses) + "\n")


def _boundary_fixtures(document: dict[str, Any], schema_sha256: str, errors_sha256: str) -> str:
    pattern_examples = {
        "controlled_ref": "p01-build-report",
        "algorithm_id": "ml-dsa",
        "uuid": "11111111-1111-4111-8111-111111111111",
        "sha256": "a" * 64,
    }
    regex_checks: dict[str, Any] = {}
    definitions = document.get("$defs")
    if not isinstance(definitions, dict):
        raise ValueError("schema $defs is required for cross-language pattern fixtures")
    for name, valid in pattern_examples.items():
        schema = definitions.get(name)
        pattern = schema.get("pattern") if isinstance(schema, dict) else None
        if not isinstance(pattern, str):
            raise ValueError("required shared pattern is missing: " + name)
        regex_checks[name] = {"pattern": pattern, "valid": valid,
                              "invalid_suffixes": ["\n", "\r\n"]}
    fixtures = {
        "schema_source_sha256": schema_sha256,
        "errors_source_sha256": errors_sha256,
        "regex_pattern_checks": regex_checks,
        "control_success": {
            "http_status": 200,
            "body": {"code": "0000", "msg": "OK", "data": {"runId": "fixture-1", "nestedItems": [{"payloadDigest": "abc"}]}},
            "expected": {"run_id": "fixture-1", "nested_items": [{"payload_digest": "abc"}]},
        },
        "control_collision": {
            "http_status": 200,
            "body": {"code": "0000", "msg": "OK", "data": {"runId": "camel", "run_id": "snake"}},
            "expected_error": "SCHEMA_INVALID",
        },
        "control_wrapper_error": {
            "http_status": 200,
            "body": {"code": "4400", "msg": "fixture failure", "data": None},
            "expected_error": "CONTROL_API_ERROR",
        },
        "control_http_error": {
            "http_status": 503,
            "body": {"code": "0000", "msg": "OK", "data": {}},
            "expected_error": "CONTROL_API_ERROR",
        },
        "control_invalid_member": {
            "http_status": 200,
            "body": {"code": "0000", "msg": "OK", "data": {"bad__name": "x"}},
            "expected_error": "SCHEMA_INVALID",
        },
        "bank_success": {
            "http_status": 200,
            "body": {"payment_id": "fixture-1", "valid": False, "reason_code": "SIGNATURE_INVALID", "details": {"code": "ITEM_REJECTED"}},
            "expected": {"payment_id": "fixture-1", "valid": False, "reason_code": "SIGNATURE_INVALID", "details": {"code": "ITEM_REJECTED"}},
        },
        "bank_framework_error": {
            "http_status": 200,
            "body": {"code": "4400", "msg": "fixture failure", "data": {"accepted": True}},
            "expected_error": "CONTROL_API_ERROR",
        },
        "bank_http_errors": [
            {"http_status": 403, "body": {"error_code": "UNAUTHORIZED"}, "expected_error": "UNAUTHORIZED", "expected_http_status": 403},
            {"http_status": 409, "body": {"error_code": "UNRECOGNIZED"}, "expected_error": "HTTP_ERROR", "expected_http_status": 409},
            {"http_status": 413, "body": {"error_code": "LIMIT_EXCEEDED"}, "expected_error": "LIMIT_EXCEEDED", "expected_http_status": 413},
            {"http_status": 422, "body": {"error_code": "PACKET_SYNTAX_INVALID"}, "expected_error": "PACKET_SYNTAX_INVALID", "expected_http_status": 422}
        ],
        "bank_known_error_status_mismatch": {
            "http_status": 409, "body": {"error_code": "UNAUTHORIZED"},
            "expected_error": "HTTP_ERROR", "expected_http_status": 409,
        },
        "bank_camel_case": {
            "http_status": 200, "body": {"paymentId": "fixture-1"}, "expected_error": "SCHEMA_INVALID"
        },
        "bank_invalid_member": {
            "http_status": 200, "body": {"payment__id": "fixture-1"}, "expected_error": "SCHEMA_INVALID"
        },
    }
    return json.dumps(fixtures, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare generated files without writing")
    args = parser.parse_args()
    document, source_sha256 = _load_schema()
    expected = render(document, source_sha256)
    mirror = ROOT / "web/src/service/pqc/generated"
    mirrors = {mirror / name: expected[name] for name in ("contracts.ts", "boundary.ts")}
    mirrors.update({mirror / name: (ROOT / "contracts/v1" / name).read_bytes() for name in ("defs.json", "errors.json")})
    if args.check:
        failures = []
        for name, content in expected.items():
            path = OUTPUT_DIR / name
            if not path.is_file() or path.read_bytes() != content:
                failures.append(name)
        for path, content in mirrors.items():
            if not path.is_file() or path.read_bytes() != content:
                failures.append(path.relative_to(ROOT).as_posix())
        if failures:
            print("generated contract types are missing or stale: " + ", ".join(failures), file=sys.stderr)
            return 1
        print(json.dumps({"status": "PASS", "files_checked": sorted(expected), "source_sha256": source_sha256}))
        return 0

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in expected.items():
        path = OUTPUT_DIR / name
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(content)
        temporary.replace(path)
    mirror.mkdir(parents=True, exist_ok=True)
    for path, content in mirrors.items():
        path.write_bytes(content)
    print(json.dumps({"status": "GENERATED", "files": sorted(expected), "source_sha256": source_sha256}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
