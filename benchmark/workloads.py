"""Versioned, server-owned financial workloads. These are experiment specifications."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any

from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError


@dataclass(frozen=True)
class Workload:
    id: str
    scene: str
    item_count: int
    item_bytes: int
    request_count: int
    items_per_request: int
    connection_policy: str
    pool_size: int
    target_qps: int | None = None
    profile_version: str = "financial-fixed-1"
    request_timeout_s: int = 10
    cycle_timeout_s: int = 60
    scheduling_policy: str = "sequential"
    execution_version: str = "financial-execution-1"

    def snapshot(self) -> dict:
        return asdict(self)

    def indices(self, request_index: int) -> range:
        if type(request_index) is not int or not 1 <= request_index <= self.request_count:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Request index is outside the fixed workload")
        start = (request_index - 1) * self.items_per_request + 1
        return range(start, start + self.items_per_request)


WORKLOAD_PROFILES = MappingProxyType({
    "payment-batch-v1": Workload("payment-batch-v1", "payment", 100, 1024, 1, 100, "fresh", 1),
    "clearing-exchange-v1": Workload("clearing-exchange-v1", "clearing", 1000, 2048, 10, 100, "single_keepalive", 1),
    "risk-query-v1": Workload(
        "risk-query-v1", "risk", 2000, 512, 2000, 1, "fixed_keepalive_pool", 8, cycle_timeout_s=120, scheduling_policy="fixed_concurrency", execution_version="financial-execution-3"
    ),
})


def get_profile(identity: Any) -> Workload:
    if type(identity) is not str or identity not in WORKLOAD_PROFILES:
        raise ContractError("SCHEMA_INVALID", "Select a registered fixed workload", "workload_profile_id")
    return WORKLOAD_PROFILES[identity]


def from_snapshot(value: dict) -> Workload:
    """Historical statistics use their frozen execution policy, never today's one."""
    snapshot = dict(value)
    if snapshot.get("target_qps") is not None and "scheduling_policy" not in snapshot:
        snapshot["scheduling_policy"] = "legacy_fixed_rate"
    return Workload(**snapshot)


def validate_payloads(items: tuple[bytes, ...], identity: str) -> tuple[dict, ...]:
    profile = get_profile(identity)
    if len(items) != profile.item_count:
        raise ContractError("CONTENT_CONFLICT", "Dataset count differs from the fixed workload")
    parsed, identities, business_ids = [], set(), set()
    for index, raw in enumerate(items, 1):
        if len(raw) != profile.item_bytes:
            raise ContractError("CONTENT_CONFLICT", f"Item {index} must be exactly {profile.item_bytes} UTF-8 bytes")
        value = load_json(raw)
        if (
            not isinstance(value, dict)
            or value.get("schema") != "financial-workload-2"
            or value.get("scene") != profile.scene
            or value.get("workload_profile_id") != identity
            or value.get("synthetic") is not True
        ):
            raise ContractError("CONTENT_CONFLICT", "Item content does not identify the fixed synthetic workload")
        message_id = value.get("message_id")
        if not isinstance(message_id, str) or not message_id or message_id in identities:
            raise ContractError("CONTENT_CONFLICT", "Business message IDs must be unique")
        identities.add(message_id)
        if profile.scene == "risk":
            business_id = value.get("query_id")
            if not isinstance(value.get("features"), dict):
                raise ContractError("CONTENT_CONFLICT", "Risk query features are required")
        else:
            entries = value.get("instructions" if profile.scene == "payment" else "entries")
            if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
                raise ContractError("CONTENT_CONFLICT", "Each fixed item must contain exactly one business entry")
            entry = entries[0]
            business_id = entry.get("instruction_id" if profile.scene == "payment" else "entry_id")
            amounts = ("amount_minor",) if profile.scene == "payment" else ("debit_minor", "credit_minor")
            if any(type(entry.get(field)) is not int or not 0 <= entry[field] <= 10**12 for field in amounts):
                raise ContractError("CONTENT_CONFLICT", "Synthetic minor-unit amounts must be bounded integers")
        if not isinstance(business_id, str) or not business_id or business_id in business_ids:
            raise ContractError("CONTENT_CONFLICT", "Business entry IDs must be unique throughout the cycle")
        business_ids.add(business_id)
        parsed.append(value)
    return tuple(parsed)


def workload_plan(identity: str, repetitions: int, cases: int) -> dict:
    profile = get_profile(identity)
    requests = profile.request_count * repetitions * cases
    seconds = repetitions * cases * profile.cycle_timeout_s
    if requests > 40000 or seconds > 3600:
        raise ContractError("EXPERIMENT_LIMIT_EXCEEDED", "Fixed workload budget is at most 40,000 HTTP requests and 3,600 deadline seconds")
    return {
        "workload_profile": profile.snapshot(),
        "planned_messages": profile.item_count * repetitions * cases,
        "planned_requests": requests,
        "planned_initial_connections": profile.pool_size * repetitions * cases,
        "deadline_budget_s": seconds,
    }
