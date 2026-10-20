"""Pure canonical B × S × K × F selection and matrix expansion."""

from __future__ import annotations

import hashlib
import itertools
import json
from uuid import UUID

from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

TRIPLE = ("algorithm_id", "parameter_set_id", "implementation_id")
SCENARIOS = ("normal", "first-amount-plus-one")
FIXED_POLICY = dict(packet_size=100, concurrency=1, threads=1, connection_policy="fresh_per_packet", connect_timeout_s=10, packet_timeout_s=120, run_timeout_s=600, timing_policy="batch-monotonic-v1")
LIMITS = dict(datasets=20, cases=200, item_executions=100000)


def canonical_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def triple_key(value: dict) -> tuple:
    return tuple(value[key] for key in TRIPLE)


def normalize(selection: dict) -> dict:
    validate("experiment_selection", selection)
    return dict(
        control_contract_version="1.1.0",
        dataset_ids=sorted({str(UUID(uid)) for uid in selection["dataset_ids"]}),
        signatures=[dict(zip(TRIPLE, key)) for key in sorted({triple_key(value) for value in selection["signatures"]})],
        key_establishment_ids=sorted(set(selection["key_establishment_ids"])),
        scenarios=[key for key in SCENARIOS if key in selection["scenarios"]],
    )


def expand(selection: dict, datasets: dict, options: dict) -> dict:
    selected = normalize(selection)
    errors = []
    for key in ("dataset_ids", "signatures", "key_establishment_ids", "scenarios"):
        if not selected[key]:
            errors.append(ContractError("EMPTY_SELECTION", "Select at least one option", key).as_dict())
    signatures = {triple_key(value["selection"]): value for value in options["signatures"]}
    bindings = {value["key_establishment_id"]: value for value in options["key_establishments"]}
    scenes = {value["id"]: value for value in options["scenarios"]}
    for uid in selected["dataset_ids"]:
        if uid not in datasets:
            errors.append(ContractError("NOT_DECLARED", "Batch is unavailable to this actor", "dataset_ids").as_dict())
        elif datasets[uid]["deleted_at"] is not None:
            errors.append(ContractError("DATASET_DELETED", "Batch has been removed", "dataset_ids").as_dict())
    for selection_value in selected["signatures"]:
        item = signatures.get(triple_key(selection_value))
        if item is None:
            errors.append(ContractError("UNKNOWN_IMPLEMENTATION", "Select an exact registered signature triple", "signatures").as_dict())
        elif not item["capability"]["available"]:
            errors.append(ContractError(item["capability"]["reason_code"] or "NATIVE_UNAVAILABLE", "Signature is unavailable", "signatures").as_dict())
    for key in selected["key_establishment_ids"]:
        item = bindings.get(key)
        if item is None or not item["available"]:
            errors.append(ContractError("PROFILE_UNVERIFIED" if item else "INVALID_EXPERIMENT_SELECTION", "TLS key-establishment binding is unavailable", "key_establishment_ids").as_dict())
    for key in selected["scenarios"]:
        if not scenes.get(key, {}).get("available"):
            errors.append(ContractError("UNAUTHORIZED", "Fixed fault scenario requires DEMO_MODE", "scenarios").as_dict())
    factor = len(selected["signatures"]) * len(selected["key_establishment_ids"]) * len(selected["scenarios"])
    count = len(selected["dataset_ids"]) * factor
    work = sum(datasets[uid]["item_count"] for uid in selected["dataset_ids"] if uid in datasets) * factor
    if len(selected["dataset_ids"]) > LIMITS["datasets"] or count > LIMITS["cases"] or work > LIMITS["item_executions"]:
        errors.append(ContractError("EXPERIMENT_LIMIT_EXCEEDED", f"Selection has {count} cases and {work} item executions; limits: 20 batches, 200 cases, 100000 items", "selection").as_dict())
    cases = []
    if not errors:
        for ordinal, (uid, sig, key, scene) in enumerate(itertools.product(selected["dataset_ids"], selected["signatures"], selected["key_establishment_ids"], selected["scenarios"]), 1):
            cases.append(
                dict(
                    ordinal=ordinal,
                    dataset=datasets[uid],
                    signature=signatures[triple_key(sig)],
                    key_establishment=bindings[key],
                    scenario=scene,
                    combination_hash=digest(dict(dataset_id=uid, signature=sig, key_establishment_id=key, scenario=scene, fixed_policy=FIXED_POLICY)),
                )
            )
    return dict(
        control_contract_version="1.1.0",
        normalized_selection=selected,
        catalog_revision=options["catalog_revision"],
        case_count=count,
        planned_item_executions=work,
        invalid_selections=errors,
        can_execute=not errors,
        cases=cases,
        preview_hash=None,
        fixed_policy=FIXED_POLICY,
    )


def preview_digest(preview: dict) -> str:
    # Management counters/timestamps are mutable, and are not workload inputs.
    cases = [
        {
            **{key: case[key] for key in ("ordinal", "combination_hash", "scenario")},
            "dataset": {key: case["dataset"][key] for key in ("dataset_id", "dataset_digest", "generator_version", "item_count")},
            "signature": case["signature"]["selection"],
            "key_establishment": case["key_establishment"],
        }
        for case in preview["cases"]
    ]
    return digest(dict(selection=preview["normalized_selection"], catalog_revision=preview["catalog_revision"], cases=cases, fixed_policy=FIXED_POLICY))
