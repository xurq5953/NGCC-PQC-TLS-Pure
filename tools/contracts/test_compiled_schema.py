"""Focused contract checks for immutable compiled schema bundles."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable

from tools.contracts import business_validation, schema_validation
from tools.contracts.errors import ContractError

ROOT = Path(__file__).resolve().parents[2]


def _nested_bundle() -> dict[str, Any]:
    return {
        "$defs": {
            "records": {
                "type": "array",
                "minItems": 1,
                "maxItems": 2,
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string"},
                        "fixed": {"const": {"flags": [True, "signed"], "version": 1}},
                        "selection": {"enum": [{"values": [1, "a"]}, {"values": [2, "b"]}]},
                        "payment_id": {"$ref": "#/$defs/payment_id"},
                        "amount": {"type": "integer"},
                        "meta": {
                            "type": "object",
                            "properties": {"source": {"type": "string"}},
                            "required": ["source"],
                            "additionalProperties": {"type": "string", "maxLength": 4},
                        },
                    },
                    "required": ["kind", "fixed", "selection", "payment_id", "amount", "meta"],
                    "additionalProperties": False,
                    "allOf": [{"properties": {"amount": {"minimum": 1}}}],
                    "anyOf": [
                        {"properties": {"kind": {"const": "payment"}}, "required": ["kind"]},
                        {"properties": {"kind": {"const": "fee"}}, "required": ["kind"]},
                    ],
                    "if": {"properties": {"kind": {"const": "payment"}}, "required": ["kind"]},
                    "then": {"properties": {"amount": {"maximum": 10}}},
                    "else": {"properties": {"amount": {"maximum": 20}}},
                },
            },
            "payment_id": {"type": "string", "pattern": "^pay-[0-9]{4}$"},
        }
    }


def _valid_records() -> list[dict[str, Any]]:
    fixed = {"flags": [True, "signed"], "version": 1}
    return [
        {
            "kind": "payment",
            "fixed": copy.deepcopy(fixed),
            "selection": {"values": [1, "a"]},
            "payment_id": "pay-0001",
            "amount": 5,
            "meta": {"source": "batch", "region": "east"},
        },
        {
            "kind": "fee",
            "fixed": copy.deepcopy(fixed),
            "selection": {"values": [2, "b"]},
            "payment_id": "pay-0002",
            "amount": 12,
            "meta": {"source": "batch"},
        },
    ]


def _outcome(function: Callable[[], Any]) -> tuple[str, str | None]:
    try:
        function()
    except ContractError as error:
        return "error", error.code
    return "ok", None


def _parity_case(
    checks: Any,
    compiled: schema_validation.CompiledSchemaBundle,
    bundle: dict[str, Any],
    schema: dict[str, Any],
    value: Any,
    expected: tuple[str, str | None],
    label: str,
) -> None:
    compiled_result = _outcome(lambda: compiled.validate_definition("records", value))
    reference_result = _outcome(lambda: schema_validation.validate_instance(value, schema, bundle))
    checks.equal(compiled_result, reference_result, f"compiled/reference behavior agrees for {label}")
    checks.equal(compiled_result, expected, f"both validators produce the expected result for {label}")


def _run_nested_schema_checks(checks: Any) -> None:
    bundle = _nested_bundle()
    schema = bundle["$defs"]["records"]
    compiled = schema_validation.CompiledSchemaBundle(bundle)
    _parity_case(checks, compiled, bundle, schema, _valid_records(), ("ok", None), "nested object arrays with refs, enum, const, anyOf, allOf and if/then/else")

    cases: list[tuple[str, Any, tuple[str, str | None]]] = []

    bool_amount = copy.deepcopy(_valid_records())
    bool_amount[0]["amount"] = True
    cases.append(("boolean is not an integer", bool_amount, ("error", "SCHEMA_INVALID")))

    nonfinite_amount = copy.deepcopy(_valid_records())
    nonfinite_amount[0]["amount"] = float("inf")
    cases.append(("non-finite nested number", nonfinite_amount, ("error", "SCHEMA_INVALID")))

    cyclic_value = copy.deepcopy(_valid_records())
    cyclic_value[0]["meta"]["self"] = cyclic_value[0]["meta"]
    cases.append(("cyclic Python value", cyclic_value, ("error", "SCHEMA_INVALID")))

    unknown_field = copy.deepcopy(_valid_records())
    unknown_field[0]["unexpected"] = "field"
    cases.append(("nested additionalProperties false", unknown_field, ("error", "UNKNOWN_FIELD")))

    invalid_additional = copy.deepcopy(_valid_records())
    invalid_additional[0]["meta"]["region"] = 7
    cases.append(("typed nested additionalProperties", invalid_additional, ("error", "SCHEMA_INVALID")))

    overlong_value = copy.deepcopy(_valid_records())
    overlong_value[0]["meta"]["region"] = "longer"
    cases.append(("nested maximum string length", overlong_value, ("error", "LIMIT_EXCEEDED")))

    too_many_records = _valid_records() + [copy.deepcopy(_valid_records()[0])]
    cases.append(("maximum array length", too_many_records, ("error", "LIMIT_EXCEEDED")))

    bad_any_of = copy.deepcopy(_valid_records())
    bad_any_of[0]["kind"] = "other"
    cases.append(("anyOf rejects unmatched branch", bad_any_of, ("error", "SCHEMA_INVALID")))

    bad_all_of = copy.deepcopy(_valid_records())
    bad_all_of[0]["amount"] = 0
    cases.append(("allOf minimum", bad_all_of, ("error", "LIMIT_EXCEEDED")))

    bad_then = copy.deepcopy(_valid_records())
    bad_then[0]["amount"] = 11
    cases.append(("if/then conditional maximum", bad_then, ("error", "LIMIT_EXCEEDED")))

    bad_else = copy.deepcopy(_valid_records())
    bad_else[1]["amount"] = 21
    cases.append(("if/else conditional maximum", bad_else, ("error", "LIMIT_EXCEEDED")))

    bad_enum = copy.deepcopy(_valid_records())
    bad_enum[0]["selection"] = {"values": [1, "outside"]}
    cases.append(("enum containing object and array values", bad_enum, ("error", "SCHEMA_INVALID")))

    bad_const = copy.deepcopy(_valid_records())
    bad_const[0]["fixed"]["version"] = 2
    cases.append(("const object containing an array", bad_const, ("error", "SCHEMA_INVALID")))

    bool_const = copy.deepcopy(_valid_records())
    bool_const[0]["fixed"]["flags"][0] = 1
    cases.append(("const distinguishes boolean from integer", bool_const, ("error", "SCHEMA_INVALID")))

    for label, value, expected in cases:
        _parity_case(checks, compiled, bundle, schema, value, expected, label)


def _run_invalid_schema_checks(checks: Any) -> None:
    malformed = (
        ("unknown schema keyword", {"$defs": {"value": {"type": "string", "x-execute": True}}}),
        ("external reference", {"$defs": {"value": {"$ref": "https://example.invalid/schema"}}}),
        ("dangling internal reference", {"$defs": {"value": {"$ref": "#/$defs/missing"}}}),
    )
    for label, bundle in malformed:
        checks.error(lambda bundle=bundle: schema_validation.CompiledSchemaBundle(bundle), "SCHEMA_INVALID", f"compiled bundle rejects {label}")
        checks.error(lambda bundle=bundle: schema_validation.validate_instance(None, {}, bundle), "SCHEMA_INVALID", f"ordinary validation rejects {label} during full bundle validation")


def _run_plain_snapshot_checks(checks: Any) -> None:
    hook_calls: list[str] = []

    class HookedDict(dict):
        def __deepcopy__(self, memo: dict[int, Any]) -> Any:
            hook_calls.append("dict.__deepcopy__")
            raise AssertionError("caller-defined dict deepcopy hook ran")

        def items(self):
            hook_calls.append("dict.items")
            raise AssertionError("caller-defined dict items hook ran")

    class HookedList(list):
        def __deepcopy__(self, memo: dict[int, Any]) -> Any:
            hook_calls.append("list.__deepcopy__")
            raise AssertionError("caller-defined list deepcopy hook ran")

        def __iter__(self):
            hook_calls.append("list.__iter__")
            raise AssertionError("caller-defined list iteration hook ran")

    dict_bundle = {"$defs": {"value": HookedDict({"type": "string"})}}
    checks.error(lambda: schema_validation.CompiledSchemaBundle(dict_bundle), "SCHEMA_INVALID", "compiled snapshot rejects a dict subclass")
    checks.equal(hook_calls, [], "snapshot rejects custom dict without invoking deepcopy or items hooks")

    list_bundle = {"$defs": {"value": {"enum": HookedList(["safe"])}}}
    checks.error(lambda: schema_validation.CompiledSchemaBundle(list_bundle), "SCHEMA_INVALID", "compiled snapshot rejects a list subclass")
    checks.equal(hook_calls, [], "snapshot rejects custom list without invoking deepcopy or iteration hooks")


def _run_strict_business_schema_load_checks(checks: Any) -> None:
    schema_cases = (
        (b'{"$defs":{},"$defs":{}}', "DUPLICATE_JSON_KEY", "duplicate $defs members"),
        (b'{"$defs":{"entity_id":{"type":"string"},"entity_id":{"const":"pay"}}}', "DUPLICATE_JSON_KEY", "duplicate entity_id definition"),
        (b'{"$defs":{},"numeric":NaN}', "INVALID_JSON", "non-finite JSON constant"),
        (b'{"$defs":{}}\xff', "INVALID_JSON", "invalid UTF-8 schema bytes"),
    )
    original_schema_path = business_validation._SCHEMA_PATH
    cache_was_warm = business_validation._read_formal_defs.cache_info().currsize > 0

    class SyntheticSchemaPath:
        def __init__(self, raw: bytes):
            self.raw = raw

        def read_bytes(self) -> bytes:
            return self.raw

        def __str__(self) -> str:
            return "<synthetic contract schema bytes>"

    try:
        for schema_bytes, code, label in schema_cases:
            business_validation._SCHEMA_PATH = SyntheticSchemaPath(schema_bytes)
            business_validation._read_formal_defs.cache_clear()
            checks.error(
                lambda: business_validation.validate_transition("QUEUED", "PREFLIGHT"),
                code,
                f"standalone business entry rejects {label}",
            )
    finally:
        business_validation._SCHEMA_PATH = original_schema_path
        business_validation._read_formal_defs.cache_clear()
        if cache_was_warm:
            business_validation._read_formal_defs()


def _run_freeze_and_mutation_checks(checks: Any) -> None:
    source = _nested_bundle()
    compiled = schema_validation.CompiledSchemaBundle(source)
    frozen = compiled._bundle
    definition = frozen["$defs"]["records"]
    fixed_const = definition["items"]["properties"]["fixed"]["const"]
    selection_enum = definition["items"]["properties"]["selection"]["enum"]
    checks.check(isinstance(frozen, MappingProxyType), "compiled root mapping is read-only")
    checks.check(isinstance(frozen["$defs"], MappingProxyType), "compiled definitions mapping is read-only")
    checks.check(isinstance(definition, MappingProxyType), "nested schema mappings are read-only")
    checks.check(isinstance(selection_enum, tuple), "schema arrays compile to immutable tuples")
    checks.check(isinstance(fixed_const, MappingProxyType), "nested const object is read-only")
    checks.check(isinstance(fixed_const["flags"], tuple), "arrays inside const objects are immutable")

    def change_nested_keyword() -> None:
        frozen["$defs"]["records"]["type"] = "object"

    def append_enum_value() -> None:
        selection_enum.append({"values": [9]})

    def change_const_array_value() -> None:
        fixed_const["flags"][0] = False

    checks.raises(change_nested_keyword, TypeError, "compiled mappings reject assignment")
    checks.raises(append_enum_value, AttributeError, "compiled schema tuples reject append")
    checks.raises(change_const_array_value, TypeError, "arrays nested in const values reject assignment")

    mutable_bundle: dict[str, Any] = {"$defs": {"marker": {"type": "string", "const": "stable"}}}
    old_compiled = schema_validation.CompiledSchemaBundle(mutable_bundle)

    def validate_marker(value: Any) -> Any:
        business_validation._check_ref("marker", value)
        return value

    business_marker = business_validation._with_bundle(validate_marker)
    checks.equal(old_compiled.validate_definition("marker", "stable"), "stable", "compiled definition accepts its original snapshot")
    checks.equal(business_marker("stable", bundle=mutable_bundle), "stable", "business validation accepts the initial bundle")

    mutable_bundle["$defs"]["marker"]["x-execute"] = "mutated"
    checks.equal(old_compiled.validate_definition("marker", "stable"), "stable", "old compiled snapshot remains stable after source mutation")
    checks.error(lambda: schema_validation.CompiledSchemaBundle(mutable_bundle), "SCHEMA_INVALID", "new compilation rejects the mutated bundle")
    checks.error(lambda: business_marker("stable", bundle=mutable_bundle), "SCHEMA_INVALID", "next business validation rejects the mutated bundle")


def _run_context_lifecycle_checks(checks: Any) -> None:
    schema_path = ROOT / "contracts" / "v1" / "schema.json"
    bundle = json.loads(schema_path.read_text(encoding="utf-8"))
    context_path = ROOT / "contracts" / "v1" / "examples" / "run_context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["allowed_records"] = [{"payment_id": f"pay-{index:04d}", "record_digest": f"{index:064x}"} for index in range(1000)]
    checks.check(business_validation.validate_run_context(context, bundle=bundle) is context, "a 1000-entry RunContext validates")

    bad_digest = copy.deepcopy(context)
    bad_digest["allowed_records"][-1]["record_digest"] = "z" * 64
    checks.error(lambda: business_validation.validate_run_context(bad_digest, bundle=bundle), "SCHEMA_INVALID", "invalid digest in the final 1000-entry RunContext record is rejected")

    duplicate_id = copy.deepcopy(context)
    duplicate_id["allowed_records"][-1]["payment_id"] = duplicate_id["allowed_records"][0]["payment_id"]
    checks.error(lambda: business_validation.validate_run_context(duplicate_id, bundle=bundle), "CONTENT_CONFLICT", "duplicate ID in the final 1000-entry RunContext record is rejected")

    checks.check(business_validation.validate_run_context(context, bundle=bundle) is context, "valid input passes before the cross-call mutation check")
    context["allowed_records"][-1]["record_digest"] = "z" * 64
    checks.error(lambda: business_validation.validate_run_context(context, bundle=bundle), "SCHEMA_INVALID", "changed input is revalidated and rejected on the next call")


def _run_contextvar_checks(checks: Any) -> None:
    bundle_a = {"$defs": {"marker": {"type": "string", "const": "outer"}}}
    bundle_b = {"$defs": {"marker": {"type": "string", "const": "inner"}}}

    def check_marker(value: Any) -> Any:
        business_validation._check_ref("marker", value)
        return value

    nested = business_validation._with_bundle(check_marker)

    def outer(
        value: Any,
        nested_value: Any,
        *,
        expect_nested_success: bool,
        fail_after: bool = False,
    ) -> Any:
        business_validation._check_ref("marker", value)
        outer_bundle = business_validation._ACTIVE_BUNDLE.get()
        outer_schema = business_validation._ACTIVE_SCHEMA.get()
        try:
            nested(nested_value, bundle=bundle_b)
        except ContractError as error:
            checks.equal(
                ("error", error.code),
                ("error", "SCHEMA_INVALID"),
                "nested validation rejects a value against its distinct bundle",
            )
            checks.check(not expect_nested_success, "nested validation outcome matches the expected failure")
            checks.check(business_validation._ACTIVE_BUNDLE.get() is outer_bundle, "nested validation exception restores the outer bundle")
            checks.check(business_validation._ACTIVE_SCHEMA.get() is outer_schema, "nested validation exception restores the outer compiled schema")
        else:
            checks.check(expect_nested_success, "nested validation outcome matches the expected success")
            checks.check(business_validation._ACTIVE_BUNDLE.get() is outer_bundle, "successful nested validation restores the outer bundle")
            checks.check(business_validation._ACTIVE_SCHEMA.get() is outer_schema, "successful nested validation restores the outer compiled schema")
        business_validation._check_ref("marker", value)
        if fail_after:
            raise ContractError("SCHEMA_INVALID", "intentional outer validation failure")
        return value

    wrapped_outer = business_validation._with_bundle(outer)
    checks.equal(wrapped_outer("outer", "inner", expect_nested_success=True, bundle=bundle_a), "outer", "nested validation compiles and accepts a different bundle")
    checks.equal(wrapped_outer("outer", "wrong", expect_nested_success=False, bundle=bundle_a), "outer", "nested bundle error is recovered while outer validation remains usable")
    checks.error(lambda: wrapped_outer("outer", "inner", expect_nested_success=True, bundle=bundle_a, fail_after=True), "SCHEMA_INVALID", "outer exception propagates after nested context use")
    checks.equal(business_validation._ACTIVE_BUNDLE.get(), None, "bundle ContextVar resets after validation")
    checks.equal(business_validation._ACTIVE_SCHEMA.get(), None, "compiled-schema ContextVar resets after validation")
    checks.equal(wrapped_outer("outer", "inner", expect_nested_success=True, bundle=bundle_a), "outer", "validation succeeds again after exception recovery")


def run_checks(checks: Any) -> None:
    """Run compiled schema regression checks using the shared gate assertions API."""
    _run_invalid_schema_checks(checks)
    _run_plain_snapshot_checks(checks)
    _run_strict_business_schema_load_checks(checks)
    _run_nested_schema_checks(checks)
    _run_freeze_and_mutation_checks(checks)
    _run_contextvar_checks(checks)
    _run_context_lifecycle_checks(checks)
