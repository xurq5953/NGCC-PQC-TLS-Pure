from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tools.contracts import business_validation, canonical_encoding, schema_validation
from tools.contracts.errors import ContractError

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts/v1/schema.json"
EXAMPLES = ROOT / "contracts/v1/examples"


def _load_schema() -> dict[str, Any]:
    value = canonical_encoding.load_json(SCHEMA_PATH.read_bytes())
    assert isinstance(value, dict)
    return value


def _load_run_context() -> dict[str, Any]:
    value = canonical_encoding.load_json((EXAMPLES / "run_context.json").read_bytes())
    assert isinstance(value, dict)
    return value


def test_compiled_definition_keeps_instance_validation_equivalent() -> None:
    bundle = _load_schema()
    compiled = schema_validation.CompiledSchemaBundle(bundle)
    schema = bundle["$defs"]["uuid"]

    valid = "11111111-1111-4111-8111-111111111111"
    assert compiled.validate_definition("uuid", valid) == valid
    assert schema_validation.validate_instance(valid, schema, bundle) == valid

    for invalid in ("not-a-uuid", valid + "\n"):
        with pytest.raises(ContractError) as compiled_error:
            compiled.validate_definition("uuid", invalid)
        with pytest.raises(ContractError) as mutable_error:
            schema_validation.validate_instance(invalid, schema, bundle)
        assert compiled_error.value.code == mutable_error.value.code == "SCHEMA_INVALID"


@pytest.mark.parametrize(
    "mutation",
    (
        "unknown_bundle_member",
        "unknown_keyword_in_unused_definition",
        "unresolved_reference",
        "invalid_regex",
        "duplicate_types",
        "invalid_bounds",
        "unsupported_format",
    ),
)
def test_compiler_rejects_malformed_bundle_metadata(mutation: str) -> None:
    bundle = _load_schema()
    if mutation == "unknown_bundle_member":
        bundle["unexpected"] = True
    elif mutation == "unknown_keyword_in_unused_definition":
        bundle["$defs"]["unused_bad_definition"] = {"type": "object", "x-unrecognized": True}
    elif mutation == "unresolved_reference":
        bundle["$defs"]["uuid"] = {"$ref": "https://invalid.example/schema"}
    elif mutation == "invalid_regex":
        bundle["$defs"]["uuid"]["pattern"] = "["
    elif mutation == "duplicate_types":
        bundle["$defs"]["uuid"]["type"] = ["string", "string"]
    elif mutation == "invalid_bounds":
        bundle["$defs"]["uuid"].update(minLength=4, maxLength=3)
    else:
        bundle["$defs"]["uuid"]["format"] = "uri"

    with pytest.raises(ContractError) as error:
        schema_validation.CompiledSchemaBundle(bundle)
    assert error.value.code == "SCHEMA_INVALID"


def test_compiled_snapshot_is_deeply_immutable_and_independent() -> None:
    source = _load_schema()
    compiled = schema_validation.CompiledSchemaBundle(source)
    valid = "11111111-1111-4111-8111-111111111111"

    source["$defs"]["uuid"]["pattern"] = "^never-matches$"
    assert compiled.validate_definition("uuid", valid) == valid
    with pytest.raises(TypeError):
        compiled._bundle["$defs"]["uuid"]["pattern"] = "^also-never$"  # type: ignore[index]

    changed = schema_validation.CompiledSchemaBundle(source)
    with pytest.raises(ContractError) as error:
        changed.validate_definition("uuid", valid)
    assert error.value.code == "SCHEMA_INVALID"


def test_run_context_reuses_one_schema_compilation_for_all_allowed_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _load_run_context()
    context["allowed_records"] = [{"payment_id": f"payment-{index:06d}", "record_digest": "a" * 64} for index in range(1, 1001)]
    count = 0
    original = schema_validation.validate_schema_bundle

    def counted(bundle: dict[str, Any]) -> None:
        nonlocal count
        count += 1
        original(bundle)

    monkeypatch.setattr(schema_validation, "validate_schema_bundle", counted)
    assert business_validation.validate_run_context(context) == context
    assert count == 1
    assert business_validation._ACTIVE_SCHEMA.get() is None


def test_run_context_still_checks_every_allowed_record_and_restores_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _load_run_context()
    context["allowed_records"] = [{"payment_id": f"payment-{index:06d}", "record_digest": "a" * 64} for index in range(1, 1001)]
    context["allowed_records"][-1]["record_digest"] = "invalid"

    with pytest.raises(ContractError) as error:
        business_validation.validate_run_context(context)
    assert error.value.code == "SCHEMA_INVALID"
    assert business_validation._ACTIVE_SCHEMA.get() is None
    assert business_validation._ACTIVE_BUNDLE.get() is None


def test_run_context_recompiles_a_changed_caller_bundle() -> None:
    context = _load_run_context()
    bundle = _load_schema()
    bundle["$defs"]["uuid"]["pattern"] = "^never-matches$"

    with pytest.raises(ContractError) as error:
        business_validation.validate_run_context(context, bundle=bundle)
    assert error.value.code == "SCHEMA_INVALID"


def test_run_context_rejects_invalid_caller_bundle_envelope() -> None:
    context = _load_run_context()
    bundle = _load_schema()
    bundle["unexpected"] = True

    with pytest.raises(ContractError) as error:
        business_validation.validate_run_context(context, bundle=bundle)
    assert error.value.code == "SCHEMA_INVALID"
