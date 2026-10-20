"""Deterministically assemble the main-reviewed contract fragments."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .canonical_encoding import load_json
from .schema_validation import validate_schema_bundle

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "contracts/v1"
FORMAL = ["algorithm_manifest", "effective_capabilities", "crypto_task", "crypto_result", "dataset", "run_config",
          "run_event", "run_result", "payment_packet", "acceptance_result", "tls_profile", "run_context"]
CORE_FORMAL = tuple(FORMAL)
from .define_experiments import FORMAL as CONTROL_FORMAL
FORMAL = [*CORE_FORMAL, *CONTROL_FORMAL]
SOURCES = ["defs.json", "capability-fragments.json", "crypto-fragments.json", "business-fragments.json", "experiment-fragments.json"]


def serialize(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _absolute_pattern_ends(node):
    """Make anchored tokens reject final LF in both Python and ECMAScript.

    JSON Schema's ordinary dollar anchor can match before a trailing newline.
    The zero-width lookahead requires the actual end without changing general
    unanchored pattern semantics or using Python-only backslash-Z syntax.
    """
    if isinstance(node, dict):
        pattern = node.get("pattern")
        if isinstance(pattern, str) and pattern.startswith("^") and pattern.endswith("$"):
            node["pattern"] = pattern + r"(?![\s\S])"
        for value in node.values():
            _absolute_pattern_ends(value)
    elif isinstance(node, list):
        for value in node:
            _absolute_pattern_ends(value)


def assemble():
    definitions, examples = {}, {}
    for name in SOURCES:
        source = load_json((CONTRACTS / name).read_bytes())
        if source.get("schema_version", "1.0.0") != "1.0.0":
            raise ValueError("fragment version differs: " + name)
        nodes = source.get("$defs", source.get("schemas"))
        if not isinstance(nodes, dict):
            raise ValueError("fragment lacks definitions: " + name)
        for key, value in nodes.items():
            if key in definitions:
                raise ValueError("duplicate shared definition: " + key)
            definitions[key] = value
        for key, value in source.get("examples", {}).items():
            if key in examples:
                raise ValueError("duplicate example: " + key)
            examples[key] = value
    _absolute_pattern_ends(definitions)
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:pqfin:contract:1.0.0",
              "schema_version": "1.0.0", "description": "Frozen protocol shapes; runtime semantic validation is mandatory.",
              "x-formal-objects": FORMAL, "$defs": definitions}
    validate_schema_bundle(schema)
    if set(FORMAL) - set(examples):
        raise ValueError("missing formal examples: " + repr(set(FORMAL) - set(examples)))
    from .validate import validate
    for name, value in examples.items():
        validate(name, value, bundle=schema)
    return schema, examples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    schema, examples = assemble()
    outputs = {CONTRACTS / "schema.json": serialize(schema)}
    outputs.update({CONTRACTS / "examples" / (name + ".json"): serialize(value) for name, value in examples.items()})
    for path, content in outputs.items():
        if args.check:
            if not path.is_file() or path.read_bytes() != content:
                raise ValueError("generated contract differs: " + path.relative_to(ROOT).as_posix())
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    print("contract assembly verified" if args.check else "contract schema and examples generated")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
