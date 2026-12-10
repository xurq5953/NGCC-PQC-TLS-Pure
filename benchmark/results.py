"""Statistics derived only from persisted repeat observations."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from .crypto_cpu import ALL_FIELDS as CPU_FIELDS
from .crypto_cpu import verified_value
from .stage_trace import OPERATIONS, complete_operations
from .types import TLS_METHODS

METRICS = ("tcp_connect_observed_ms", "tls_phase_observed_ms", "post_tls_exchange_ms", "request_total_ms")


def valid_ms(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def stage_breakdown(samples: list[dict], tls: bool) -> dict:
    """Select by total duration first. Every part of a column comes from that same repeat."""

    def total(sample: dict) -> Any:
        return (sample.get("curl") or {}).get("request_total_ms") if tls else sample.get("online_elapsed_ms")

    ordered = sorted((s for s in samples if s["status"] == "success" and valid_ms(total(s)) and total(s) > 0), key=total)
    result = {}
    for rank in (50, 95):
        if not ordered:
            result[f"p{rank}"] = None
            continue
        sample = ordered[(len(ordered) * rank + 99) // 100 - 1]
        curl = sample.get("curl") or {}
        raw = curl.get("operations_ns") if tls else {op: sample.get(op + "_compute_ns") for op in ("sign", "verify")}
        operations = {op: int(value) / 1e6 for op, value in (raw or {}).items() if op in OPERATIONS and type(value) is str and re.fullmatch(r"[0-9]{1,24}", value)}
        elapsed = total(sample)
        transport = {key: curl[key] for key in METRICS[:3] if valid_ms(curl.get(key))}
        complete = complete_operations(operations) if tls else {"sign", "verify"} <= operations.keys()
        remainder = elapsed - sum(operations.values())
        result[f"p{rank}"] = {
            "case_id": sample.get("case_id"),
            "repeat_index": sample.get("repeat_index"),
            "total_ms": elapsed,
            "operations_ms": operations,
            "transport_ms": transport,
            "other_ms": remainder if complete and remainder >= 0 else None,
        }
    return result


def distribution(values: list[Any], *, unit: str = "ms", scope: str = "available_measurements") -> dict:
    valid = (
        [value for value in values if (type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]*)", value))]
        if unit == "ns"
        else [value for value in values if type(value) in (int, float) and math.isfinite(value) and value >= 0]
    )
    ordered = sorted(valid, key=int) if unit == "ns" else sorted(valid)
    count = len(ordered)
    return {
        "count": count,
        "p50": ordered[(count * 50 + 99) // 100 - 1] if count else None,
        "p95": ordered[(count * 95 + 99) // 100 - 1] if count else None,
        "unit": unit,
        "scope": scope,
        "small_sample": count < 20,
        "reason": None if count else "NO_VALID_SAMPLES",
    }


def summarize(config: dict, samples: list[dict]) -> dict[str, Any]:
    policy = config.get("draft", {}).get("sampling_policy")
    if policy == "planned_cycles":
        return summarize_fixed(config, samples)
    result = _summarize_repeats(config, samples)
    if policy == "successful_repeats":
        from .workloads import PROTOCOL_WORKLOAD

        planned = config["planned_repeats"]
        observed = sum(row["status"] != "cancelled" for row in samples)
        complete = sum(row.get("completed_requests") or 0 for row in samples)
        planned_items = PROTOCOL_WORKLOAD.item_count * planned
        successful = [row for row in samples if row["status"] == "success"]
        result.update(
            workload_profile=PROTOCOL_WORKLOAD.snapshot(),
            sampling_policy=policy,
            planned_count=planned_items,
            planned_requests=planned,
            completed_requests=complete,
            attempt_success_rate=result["success"] / observed if observed else None,
            confirmation_rate=result["confirmed_count"] / planned_items if planned_items else None,
            raw_payload_bytes=sum(row.get("raw_payload_bytes", 0) for row in successful),
        )
        for field in ("http_request_body_bytes", "http_response_body_bytes"):
            measured = [row[field] for row in successful if row.get(field) is not None]
            result[field] = sum(measured) if measured else None
    return result


def _summarize_repeats(config: dict, samples: list[dict]) -> dict[str, Any]:
    counts = {state: sum(sample["status"] == state for sample in samples) for state in ("success", "failed", "timeout", "cancelled")}
    executed = counts["success"] + counts["failed"] + counts["timeout"]
    success_only = config.get("method") in TLS_METHODS
    included = [sample for sample in samples if sample["status"] == "success"] if success_only else [sample for sample in samples if sample["status"] != "cancelled"]
    measured = included if success_only else samples
    denominator = len(included) if success_only else executed
    confirmed = sum(sample.get("confirmed_count", 0) for sample in included)
    durations = [
        sample["online_elapsed_ms"] for sample in included if type(sample.get("online_elapsed_ms")) in (int, float) and math.isfinite(sample["online_elapsed_ms"]) and sample["online_elapsed_ms"] >= 0
    ]
    total_ms = sum(durations)
    metrics = {"online_elapsed_ms": distribution([sample.get("online_elapsed_ms") for sample in samples if sample["status"] == "success"], scope="successful_repeats")}
    for name in METRICS:
        metrics[name] = distribution([(sample.get("curl") or {}).get(name) for sample in measured], scope="successful_repeats" if success_only else "available_measurements")
    metrics["dns_observed_ms"] = distribution(
        [raw["time_namelookup"] * 1000 if type(raw.get("time_namelookup")) in (int, float) else None for sample in measured for raw in [(sample.get("curl") or {}).get("raw") or {}]],
        scope="successful_repeats" if success_only else "available_measurements",
    )
    for name in () if success_only else ("sign_compute_ns", "verify_compute_ns"):
        metrics[name] = distribution([sample.get(name) for sample in samples], unit="ns")
    cpu_reasons = {}
    for name in CPU_FIELDS:
        metrics[name] = distribution([verified_value(sample, name) for sample in samples], unit="ns", scope="verified_successful_tls_handshakes")
        if not metrics[name]["count"]:
            reasons = [(sample.get("tls_crypto_cpu") or {}).get("missing_reasons", {}).get(name) for sample in samples if sample["status"] == "success"]
            cpu_reasons[name] = next(
                (reason for reason in reasons if reason), "historical_not_collected" if samples and not any(sample.get("tls_crypto_cpu") for sample in samples) else "no_verified_successful_samples"
            )
            metrics[name]["reason"] = cpu_reasons[name]
    errors = Counter((sample.get("error") or {}).get("error_code", "UNKNOWN") for sample in samples if sample["status"] in {"failed", "timeout"})
    return {
        "group_id": config["group_id"],
        "method": config["method"],
        "planned_repeats": config["planned_repeats"],
        "started_repeats": len(samples),
        "not_run": max(0, config["planned_repeats"] - (counts["success"] if success_only else len(samples))),
        "statistical_repeats": counts["success"],
        "excluded_attempts": len(samples) - counts["success"],
        "statistics_scope": "successful_repeats" if success_only else "legacy_executed_repeats",
        **counts,
        "executed_repeats": executed,
        "success_rate": counts["success"] / executed if executed else None,
        "success_rate_denominator": executed,
        "success_rate_reason": None if executed else "NO_EXECUTED_NON_CANCELLED_REPEATS",
        "confirmed_count": confirmed,
        "confirmed_throughput": confirmed * 1000 / total_ms if total_ms > 0 and len(durations) == denominator else None,
        "throughput_reason": None if total_ms > 0 and len(durations) == denominator else "MISSING_SUCCESSFUL_DURATION" if success_only else "MISSING_EXECUTED_DURATION",
        "throughput_elapsed_ms": total_ms if len(durations) == denominator else None,
        "metrics": metrics,
        "tls_crypto_cpu": {
            "source": "instrumented_tls_handshake",
            "clock": "CLOCK_THREAD_CPUTIME_ID",
            "scope": "eal_operation_boundary" if config.get("draft", {}).get("tls_backend_id") == "openhitls" or config.get("method") == "tls-openhitls-v1" else "evp_operation_boundary",
            "kem_scope": "hybrid_combined"
            if config.get("draft", {}).get("tls_mode") == "hybrid" or any((sample.get("tls_crypto_cpu") or {}).get("kem_scope") == "hybrid_combined" for sample in samples)
            else "pure_pqc",
            "trace_status": "verified" if any(metrics[name]["count"] for name in CPU_FIELDS) else "not_instrumented",
            "missing_reasons": cpu_reasons,
        },
        "stage_breakdown": stage_breakdown(samples, success_only),
        "errors": [{"error_code": code, "count": count} for code, count in sorted(errors.items())],
        "statistics_method": "nearest-rank",
    }


def summarize_fixed(config: dict, samples: list[dict]) -> dict:
    """Partial confirmations contribute to transfer success; unstarted work never does."""
    from .workloads import from_snapshot

    profile = from_snapshot(config["workload_profile"])
    base = _summarize_repeats(config, samples)
    planned = config["planned_repeats"]
    confirmed = sum(row.get("confirmed_count", 0) for row in samples)
    unknown_requests = any(row.get("request_counts_reason") for row in samples)
    completed = sum(row.get("completed_requests") or 0 for row in samples)
    durations = [row["online_elapsed_ms"] for row in samples if valid_ms(row.get("online_elapsed_ms"))]
    elapsed = sum(durations) if len(durations) == len(samples) else None
    base.update(
        workload_profile=profile.snapshot(),
        sampling_policy="planned_cycles",
        statistics_scope="complete_transfer_cycle_observations",
        not_run=max(0, planned - len(samples)),
        partial=sum(row["status"] == "partial" for row in samples),
        executed_repeats=sum(row["status"] != "cancelled" for row in samples),
        planned_count=profile.item_count * planned,
        unknown_count=max(0, profile.item_count * planned - confirmed),
        planned_requests=profile.request_count * planned,
        confirmed_count=confirmed,
        completed_requests=None if unknown_requests else completed,
        sent_requests=None if unknown_requests else sum(row.get("sent_requests") or 0 for row in samples),
        skipped_requests=sum(row.get("skipped_requests", 0) for row in samples),
        failed_requests=sum(row.get("failed_requests", 0) for row in samples),
        timeout_requests=sum(row.get("timeout_requests", 0) for row in samples),
        not_started_requests=None if unknown_requests else sum(row.get("not_started_requests") or 0 for row in samples) + max(0, planned - len(samples)) * profile.request_count,
        request_counts_reason="INTERRUPTED_CLIENT_STATE_UNKNOWN" if unknown_requests else None,
        success_rate=confirmed / (profile.item_count * planned) if planned else None,
        confirmation_rate=confirmed / (profile.item_count * planned) if planned else None,
        success_rate_denominator=profile.item_count * planned,
        cycle_success_rate=base["success"] / planned if planned else None,
        confirmed_throughput=confirmed * 1000 / elapsed if elapsed else None,
        effective_request_rate=completed * 1000 / elapsed if elapsed else None,
        throughput_elapsed_ms=elapsed,
        throughput_reason=None if elapsed else "NO_OBSERVED_CYCLE_DURATION",
        raw_payload_bytes=sum(row.get("raw_payload_bytes", 0) for row in samples),
        http_request_body_bytes=sum(row.get("http_request_body_bytes", 0) for row in samples) if not unknown_requests else None,
        http_response_body_bytes=sum(row.get("http_response_body_bytes", 0) for row in samples) if not unknown_requests else None,
        stage_breakdown={"p50": None, "p95": None},
        phase_data_reason="TRANSFER_CYCLE_PHASES_NOT_MEASURED",
    )
    successful_durations = [row["online_elapsed_ms"] for row in samples if row["status"] == "success" and valid_ms(row.get("online_elapsed_ms"))]
    base["single_cycle_elapsed_ms"] = successful_durations[0] if len(successful_durations) == 1 else samples[0].get("online_elapsed_ms") if len(samples) == 1 else None
    if base["metrics"]["online_elapsed_ms"]["count"] < 2:
        base["metrics"]["online_elapsed_ms"].update(p50=None, p95=None, reason="MULTIPLE_COMPLETE_CYCLES_REQUIRED")
    for field in (*METRICS, "dns_observed_ms"):
        base["metrics"][field] = {**distribution([]), "reason": "TRANSFER_CYCLE_PHASES_NOT_MEASURED"}
    for field in CPU_FIELDS:
        if not base["metrics"][field]["count"]:
            base["metrics"][field]["reason"] = "FIXED_CLIENT_NOT_INSTRUMENTED"
            base["tls_crypto_cpu"]["missing_reasons"][field] = "FIXED_CLIENT_NOT_INSTRUMENTED"
    return base


def relative_p50(case: dict, baseline: dict | None) -> tuple[float | None, str | None]:
    if baseline is None:
        return None, "BASELINE_NOT_SELECTED"
    dimensions = ("dataset_digest", "method", "topology", "sampling_policy")
    if case.get("sampling_policy") == "planned_cycles":
        dimensions += ("workload_profile_id", "execution_version", "network_profile_id", "repetitions")
    if any(case.get(key) != baseline.get(key) for key in dimensions):
        return None, "INCOMPARABLE_METHOD_DATA_OR_TOPOLOGY"
    current = case["summary"]["metrics"]["online_elapsed_ms"]["p50"]
    reference = baseline["summary"]["metrics"]["online_elapsed_ms"]["p50"]
    if current is None or reference is None or reference <= 0:
        return None, "BASELINE_OR_CURRENT_UNMEASURED"
    return current / reference, None
