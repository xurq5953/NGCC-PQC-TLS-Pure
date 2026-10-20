"""One authoritative, mutually exclusive Case/Run projection."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.business.pqc.domain.service import _timestamp
from tools.contracts.errors import ContractError

TERMINAL_GROUPS = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "PARTIAL_FAILED", "CANCELLED", "PARTIAL_CANCELLED"}
ACTIVE_RUNS = {"PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"}
TERMINAL_RUNS = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}
COUNTS = ("pending_count", "active_count", "completed_count", "rejected_run_count", "failed_count", "cancelled_count", "recovery_required_count")


def partition(phase: str, run_state: str | None) -> str:
    if phase == "CANCELLED":
        if run_state not in {None, "CANCELLED"}:
            raise ContractError("RESULT_INCOMPLETE", "Cancelled Case has an unclosed Run")
        return "cancelled_count"
    if run_state == "RECOVERY_REQUIRED" or phase == "BLOCKED":
        return "recovery_required_count"
    if run_state in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED"}:
        return {"COMPLETED": "completed_count", "COMPLETED_WITH_REJECTIONS": "rejected_run_count", "FAILED": "failed_count", "CANCELLED": "cancelled_count"}[run_state]
    if phase == "READY" and run_state in ACTIVE_RUNS:
        return "active_count"
    if (phase == "PLANNED" and run_state is None) or (phase in {"MATERIALIZED", "READY"} and run_state == "QUEUED"):
        return "pending_count"
    raise ContractError("RESULT_INCOMPLETE", "Invalid Case/Run phase combination")


def status(counts: dict, *, cancel_requested: bool, started: bool) -> str:
    if cancel_requested:
        return "CANCELLING" if counts["pending_count"] or counts["active_count"] else "CANCELLED"
    if counts["recovery_required_count"]:
        return "RECOVERY_REQUIRED"
    if counts["pending_count"] or counts["active_count"]:
        return "RUNNING" if started else "QUEUED"
    total = sum(counts.values())
    if counts["failed_count"] == total:
        return "FAILED"
    if counts["cancelled_count"] == total:
        return "CANCELLED"
    if counts["failed_count"]:
        return "PARTIAL_FAILED"
    if counts["cancelled_count"]:
        return "PARTIAL_CANCELLED"
    return "COMPLETED_WITH_REJECTIONS" if counts["rejected_run_count"] else "COMPLETED"


def group_projection(group, cases: list) -> dict:
    counts: dict[str, int] = dict.fromkeys(COUNTS, 0)
    started = False
    for case in cases:
        run = case.run if case.run_id else None
        if run and run.run_id != case.planned_run_id:
            raise ContractError("CONTENT_CONFLICT", "Case Run identity differs from reserved UUID")
        run_state = run.state if run else None
        counts[partition(case.phase, run_state)] += 1
        started |= run_state not in {None, "QUEUED"}
    group_state = status(counts, cancel_requested=group.cancel_requested_at is not None, started=started)
    if group.cancel_requested_at and any(case.run_id and case.run.state in ACTIVE_RUNS | {"QUEUED"} for case in cases):
        group_state = "CANCELLING"
    return dict(
        control_contract_version="1.1.0",
        experiment_id=str(group.experiment_id),
        created_at=_timestamp(group.created_at),
        status=group_state,
        selection_snapshot=deepcopy(group.selection_snapshot),
        case_count=len(cases),
        planned_item_executions=group.catalog_snapshot["planned_item_executions"],
        **counts,
        cancel_requested_at=_timestamp(group.cancel_requested_at) if group.cancel_requested_at else None,
    )


def case_projection(case, *, counts: dict | None, include_result: bool = False) -> dict:
    metadata = case.execution_metadata_snapshot
    run = case.run if case.run_id else None
    partition(case.phase, run.state if run else None)
    value: dict[str, Any] = dict(
        case_id=str(case.case_id),
        ordinal=case.ordinal,
        planned_run_id=str(case.planned_run_id),
        **{key: deepcopy(metadata[key]) for key in ("dataset", "signature", "key_establishment", "scenario")},
        phase=case.phase,
        run_materialized=run is not None,
        run_state=run.state if run else None,
        counts=counts,
        materialization_error=deepcopy(case.materialization_error),
    )
    if include_result:
        result = deepcopy(run.result_snapshot) if run else None
        value.update(result=result, result_reason_code=None if result else (case.materialization_error or {}).get("error_code", "CANCELLED" if case.phase == "CANCELLED" else "NOT_MEASURED"))
        value.update(observed_groups=None, observations_reason_code="NOT_MEASURED")
    return value
