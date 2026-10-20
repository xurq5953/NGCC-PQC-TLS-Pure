"""Cross-field invariants for the control extension, independent of application IO."""

from __future__ import annotations

from .errors import ContractError


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError("RESULT_INCOMPLETE", message)


def validate_control(name: str, value: dict) -> None:
    if name == "security_classification":
        scheme, item = value["scheme"], value["value"]
        if scheme in {"unknown", "not_applicable"}:
            check(item is None and value["source_ref"] is None, "Unknown/inapplicable classification cannot claim a value or source")
        else:
            check(value["source_ref"] is not None, "Known classification requires a controlled source reference")
            if scheme == "nist_category":
                check(type(item) is int and item in {1, 2, 3, 4, 5}, "NIST category must be 1..5")
            elif scheme == "classical_bits":
                check(type(item) is int and item > 0, "Classical security bits must be positive integer")
            else:
                check(isinstance(item, str) and bool(item), "Vendor claim must retain its explicit classification identifier")
    if name == "experiment_group_summary":
        counts = [value[key] for key in ("pending_count", "active_count", "completed_count", "rejected_run_count", "failed_count", "cancelled_count", "recovery_required_count")]
        check(sum(counts) == value["case_count"], "Group counts must form an exclusive complete partition")
    if name == "experiment_preview":
        check(value["can_execute"] == (not value["invalid_selections"]), "Preview validity differs from reported invalid options")
        check((value["preview_hash"] is not None) == value["can_execute"], "Only executable preview has a digest")
        if value["can_execute"]:
            check(len(value["cases"]) == value["case_count"], "Executable preview must include every Case")
            check([case["ordinal"] for case in value["cases"]] == list(range(1, value["case_count"] + 1)), "Case ordinals must be contiguous")
    if name in {"experiment_case_view", "experiment_result_entry"}:
        materialized = value["run_materialized"]
        check((value["run_state"] is not None) == materialized and (value["counts"] is not None) == materialized, "Materialized Run state and counts must agree")
        if not materialized:
            check(value["phase"] in {"PLANNED", "CANCELLED", "BLOCKED"}, "Unmaterialized Case cannot be READY")
        if name == "experiment_result_entry" and value["result"] is not None:
            result = value["result"]
            check(materialized and result["run_id"] == value["planned_run_id"] and result["state"] == value["run_state"], "Result must refer to this reserved Run")
            check(result["config"]["dataset_digest"] == value["dataset"]["dataset_digest"], "Result workload differs from Case")
            check(result["config"]["dataset_id"] == value["dataset"]["dataset_id"], "Result Dataset identity differs from Case")
            check(result["config"]["algorithm"] == value["signature"]["selection"], "Result signature differs from Case")
            check(result["config"]["tls_profile_id"] == value["key_establishment"]["tls_profile_id"], "Result TLS binding differs from Case")
        if name == "experiment_result_entry" and value["observed_groups"]:
            mismatch = set(value["observed_groups"]) != {value["key_establishment"]["expected_group"]}
            check(not mismatch or value["observations_reason_code"] == "PROFILE_MISMATCH", "Observed handshake mismatch requires an explicit diagnostic")

    if name in {"experiment_case_page", "experiment_result_page"}:
        child_name = "experiment_result_entry" if name == "experiment_result_page" else "experiment_case_view"
        for child in value["items"]:
            validate_control(child_name, child)

    # Validate nested classification values, including inside all public pages.
    def visit(node):
        if isinstance(node, dict):
            for key, child in node.items():
                if key == "security_classification":
                    validate_control("security_classification", child)
                elif isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    if name != "security_classification":
        visit(value)
