"""Admission budgets for complete TLS transfer cycles."""

from types import MappingProxyType

from tools.contracts.errors import ContractError

from .workloads import Workload

WORKLOAD_LIMITS = MappingProxyType({"requests": 2_000_000, "deadline_seconds": 120_000})


def workload_plan(profile: Workload, repetitions: int, cases: int) -> dict:
    cycles = repetitions * cases
    requests = profile.request_count * cycles
    deadline = profile.cycle_timeout_s * cycles
    if requests > WORKLOAD_LIMITS["requests"] or deadline > WORKLOAD_LIMITS["deadline_seconds"]:
        raise ContractError("EXPERIMENT_LIMIT_EXCEEDED", "Transfer exceeds the local HTTP request or cycle deadline budget")
    return {
        "workload_profile": profile.snapshot(),
        "planned_messages": profile.item_count * cycles,
        "planned_requests": requests,
        "planned_initial_connections": profile.pool_size * cycles,
        "deadline_budget_s": deadline,
    }
