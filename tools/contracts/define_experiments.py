"""Source for experiment control 1.1.0; never changes signed core objects."""

from __future__ import annotations

import json
from pathlib import Path

from .define_common import nullable, obj, ref

ROOT = Path(__file__).resolve().parents[2]
FORMAL = [
    "dataset_summary",
    "managed_dataset_create_request",
    "managed_dataset_create_result",
    "security_classification",
    "key_establishment_option",
    "experiment_options",
    "experiment_selection",
    "experiment_preview_request",
    "experiment_preview",
    "experiment_create_request",
    "experiment_group_summary",
    "experiment_case_view",
    "experiment_result_entry",
    "dataset_page",
    "experiment_page",
    "experiment_case_page",
    "experiment_result_page",
]


def array(item, maximum=100000, minimum=0):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum}


def definitions():
    text = {"type": "string"}
    integer = {"type": "integer", "minimum": 0}
    boolean = {"type": "boolean"}
    version = {"type": "string", "const": "1.1.0"}
    selection = dict(
        control_contract_version=ref("control_contract_version"),
        dataset_ids=array(ref("uuid")),
        signatures=array(ref("algorithm_selection")),
        key_establishment_ids=array(ref("algorithm_id")),
        scenarios=array({"type": "string", "enum": ["normal", "first-amount-plus-one"]}),
    )
    runtime = dict(
        phase={"type": "string", "enum": ["PLANNED", "MATERIALIZED", "READY", "CANCELLED", "BLOCKED"]},
        run_materialized=boolean,
        run_state=nullable(ref("run_state")),
        counts=nullable(ref("counts")),
        materialization_error=nullable(ref("error")),
    )
    case = dict(
        case_id=ref("uuid"),
        ordinal={"type": "integer", "minimum": 1},
        planned_run_id=ref("uuid"),
        dataset=ref("dataset_summary"),
        signature=ref("signature_option"),
        key_establishment=ref("key_establishment_option"),
        scenario=text,
        **runtime,
    )
    fixed = obj({
        "packet_size": {"const": 100, "type": "integer"},
        "threads": {"const": 1, "type": "integer"},
        "concurrency": {"const": 1, "type": "integer"},
        "connection_policy": {"const": "fresh_per_packet", "type": "string"},
        "connect_timeout_s": {"const": 10, "type": "integer"},
        "packet_timeout_s": {"const": 120, "type": "integer"},
        "run_timeout_s": {"const": 600, "type": "integer"},
        "timing_policy": {"const": "batch-monotonic-v1", "type": "string"},
    })
    result = {
        "control_contract_version": version,
        "security_classification": obj(
            dict(
                classification_id=text,
                scheme={"type": "string", "enum": ["nist_category", "classical_bits", "vendor_claim", "unknown", "not_applicable"]},
                value={"type": ["integer", "string", "null"]},
                label=text,
                source_ref=nullable(ref("controlled_ref")),
            )
        ),
        "signature_option": obj(
            dict(selection=ref("algorithm_selection"), manifest=ref("algorithm_manifest"), capability=ref("effective_capabilities"), security_classification=ref("security_classification"))
        ),
        "dataset_summary": obj(
            dict(
                control_contract_version=version,
                dataset_id=ref("uuid"),
                display_name=text,
                state=ref("dataset_state"),
                item_count={"type": "integer", "minimum": 0, "maximum": 1000},
                seed={"type": "integer", "minimum": 0, "maximum": 4294967295},
                generator_version=text,
                dataset_digest=nullable(ref("sha256")),
                created_at=ref("timestamp"),
                deleted_at=nullable(ref("timestamp")),
                run_count=integer,
                active_reference_count=integer,
                needs_freeze=boolean,
            )
        ),
        "managed_dataset_create_request": obj(
            dict(
                control_contract_version=version, client_request_id=ref("uuid"), counts=array({"type": "integer", "enum": [1, 100, 1000]}, minimum=1), name_prefix={"type": "string", "maxLength": 64}
            ),
            optional=("name_prefix",),
        ),
        "managed_dataset_create_result": obj(dict(control_contract_version=version, datasets=array(ref("dataset_summary"), 3, 1))),
        "key_establishment_option": obj(
            dict(
                key_establishment_id=ref("algorithm_id"),
                label=text,
                classical_component=text,
                kem=nullable(obj(dict(algorithm_id=ref("algorithm_id"), parameter_set_id=ref("algorithm_id")))),
                security_classification=ref("security_classification"),
                tls_profile_id=ref("algorithm_id"),
                expected_group=text,
                tls_profile=nullable(ref("tls_profile")),
                available=boolean,
                reason_code=ref("reason_code"),
            )
        ),
        "fixed_run_policy": fixed,
        "experiment_options": obj(
            dict(
                control_contract_version=version,
                signatures=array(ref("signature_option")),
                key_establishments=array(ref("key_establishment_option")),
                scenarios=array(obj(dict(id=text, available=boolean, reason=nullable(text)))),
                fixed_policy=ref("fixed_run_policy"),
                limits=obj(dict(datasets=integer, cases=integer, item_executions=integer)),
                catalog_revision=ref("sha256"),
            )
        ),
        "experiment_selection": obj(selection),
        "experiment_preview_request": obj(selection),
        "experiment_create_request": obj(dict(**selection, client_request_id=ref("uuid"), preview_hash=ref("sha256"))),
        "experiment_preview_case": obj(
            dict(
                ordinal={"type": "integer", "minimum": 1},
                dataset=ref("dataset_summary"),
                signature=ref("signature_option"),
                key_establishment=ref("key_establishment_option"),
                scenario=text,
                combination_hash=ref("sha256"),
            )
        ),
        "experiment_preview": obj(
            dict(
                control_contract_version=version,
                normalized_selection=ref("experiment_selection"),
                catalog_revision=ref("sha256"),
                case_count=integer,
                planned_item_executions=integer,
                invalid_selections=array(ref("error")),
                can_execute=boolean,
                cases=array(ref("experiment_preview_case"), 200),
                preview_hash=nullable(ref("sha256")),
                fixed_policy=ref("fixed_run_policy"),
            )
        ),
        "experiment_group_summary": obj(
            dict(
                control_contract_version=version,
                experiment_id=ref("uuid"),
                created_at=ref("timestamp"),
                status={
                    "type": "string",
                    "enum": ["QUEUED", "RUNNING", "CANCELLING", "CANCELLED", "RECOVERY_REQUIRED", "FAILED", "PARTIAL_FAILED", "PARTIAL_CANCELLED", "COMPLETED_WITH_REJECTIONS", "COMPLETED"],
                },
                selection_snapshot=ref("experiment_selection"),
                case_count=integer,
                planned_item_executions=integer,
                **{key: integer for key in ("pending_count", "active_count", "completed_count", "rejected_run_count", "failed_count", "cancelled_count", "recovery_required_count")},
                cancel_requested_at=nullable(ref("timestamp")),
            )
        ),
        "experiment_case_view": obj(case),
        "experiment_result_entry": obj(
            dict(
                **case, result=nullable(ref("run_result")), result_reason_code=ref("reason_code"), observed_groups=nullable(array(ref("actual_group"), 2)), observations_reason_code=ref("reason_code")
            )
        ),
    }
    for page, item, maximum in (
        ("dataset_page", "dataset_summary", 100),
        ("experiment_page", "experiment_group_summary", 100),
        ("experiment_case_page", "experiment_case_view", 100),
        ("experiment_result_page", "experiment_result_entry", 50),
    ):
        result[page] = obj(dict(page={"type": "integer", "minimum": 1}, page_size={"type": "integer", "minimum": 1, "maximum": maximum}, total=integer, items=array(ref(item), maximum)))
    return result


def main():
    # Complete deterministic examples, assembled alongside the original core examples.
    core = json.loads((ROOT / "contracts/v1/business-fragments.json").read_text())
    caps = json.loads((ROOT / "contracts/v1/capability-fragments.json").read_text())
    base = core["examples"]
    ds = base["dataset"]
    uid = ds["dataset_id"]
    classification = dict(classification_id="unknown", scheme="unknown", value=None, label="来源未登记", source_ref=None)
    summary = dict(
        control_contract_version="1.1.0",
        dataset_id=uid,
        display_name="模拟批次",
        state="FROZEN",
        item_count=len(ds["items"]),
        seed=ds["seed"],
        generator_version=ds["generator_version"],
        dataset_digest=ds["dataset_digest"],
        created_at=ds["created_at"],
        deleted_at=None,
        run_count=0,
        active_reference_count=0,
        needs_freeze=False,
    )
    signature = dict(
        selection={k: caps["examples"]["algorithm_manifest"][k] for k in ("algorithm_id", "parameter_set_id", "implementation_id")},
        manifest=caps["examples"]["algorithm_manifest"],
        capability=caps["examples"]["effective_capabilities"],
        security_classification=classification,
    )
    ke = dict(
        key_establishment_id="ke-classical-x25519",
        label="经典对照",
        classical_component="X25519",
        kem=None,
        security_classification=classification,
        tls_profile_id="tls-classical-v1",
        expected_group="X25519",
        tls_profile=caps["examples"]["tls_profile"],
        available=True,
        reason_code=None,
    )
    fixed = dict(packet_size=100, threads=1, concurrency=1, connection_policy="fresh_per_packet", connect_timeout_s=10, packet_timeout_s=120, run_timeout_s=600, timing_policy="batch-monotonic-v1")
    selection = dict(control_contract_version="1.1.0", dataset_ids=[uid], signatures=[signature["selection"]], key_establishment_ids=[ke["key_establishment_id"]], scenarios=["normal"])
    case = dict(
        case_id=uid,
        ordinal=1,
        planned_run_id=uid,
        dataset=summary,
        signature=signature,
        key_establishment=ke,
        scenario="normal",
        phase="PLANNED",
        run_materialized=False,
        run_state=None,
        counts=None,
        materialization_error=None,
    )
    examples = dict(
        dataset_summary=summary,
        security_classification=classification,
        key_establishment_option=ke,
        managed_dataset_create_request=dict(control_contract_version="1.1.0", client_request_id=uid, counts=[100]),
        managed_dataset_create_result=dict(control_contract_version="1.1.0", datasets=[summary]),
        experiment_selection=selection,
        experiment_preview_request=selection,
        experiment_create_request=dict(**selection, client_request_id=uid, preview_hash="0" * 64),
        experiment_options=dict(
            control_contract_version="1.1.0",
            signatures=[signature],
            key_establishments=[ke],
            scenarios=[dict(id="normal", available=True, reason=None)],
            fixed_policy=fixed,
            limits=dict(datasets=20, cases=200, item_executions=100000),
            catalog_revision="0" * 64,
        ),
        experiment_preview=dict(
            control_contract_version="1.1.0",
            normalized_selection=selection,
            catalog_revision="0" * 64,
            case_count=1,
            planned_item_executions=len(ds["items"]),
            invalid_selections=[],
            can_execute=True,
            cases=[dict(ordinal=1, dataset=summary, signature=signature, key_establishment=ke, scenario="normal", combination_hash="0" * 64)],
            preview_hash="0" * 64,
            fixed_policy=fixed,
        ),
        experiment_group_summary=dict(
            control_contract_version="1.1.0",
            experiment_id=uid,
            created_at=ds["created_at"],
            status="QUEUED",
            selection_snapshot=selection,
            case_count=1,
            planned_item_executions=len(ds["items"]),
            pending_count=1,
            active_count=0,
            completed_count=0,
            rejected_run_count=0,
            failed_count=0,
            cancelled_count=0,
            recovery_required_count=0,
            cancel_requested_at=None,
        ),
        experiment_case_view=case,
        experiment_result_entry=dict(**case, result=None, result_reason_code="NOT_MEASURED", observed_groups=None, observations_reason_code="NOT_MEASURED"),
    )
    for page, item in (
        ("dataset_page", "dataset_summary"),
        ("experiment_page", "experiment_group_summary"),
        ("experiment_case_page", "experiment_case_view"),
        ("experiment_result_page", "experiment_result_entry"),
    ):
        examples[page] = dict(page=1, page_size=20, total=1, items=[examples[item]])
    (ROOT / "contracts/v1/experiment-fragments.json").write_text(
        json.dumps(dict(schema_version="1.0.0", schemas=definitions(), examples=examples), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
