"""Statistics derived only from persisted repeat observations."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from .types import TLS_METHODS

METRICS = ("tcp_connect_observed_ms", "tls_phase_observed_ms", "post_tls_exchange_ms", "request_total_ms")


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
        "errors": [{"error_code": code, "count": count} for code, count in sorted(errors.items())],
        "statistics_method": "nearest-rank",
    }


def relative_p50(case: dict, baseline: dict | None) -> tuple[float | None, str | None]:
    if baseline is None:
        return None, "BASELINE_NOT_SELECTED"
    dimensions = ("dataset_digest", "method", "topology")
    if any(case.get(key) != baseline.get(key) for key in dimensions):
        return None, "INCOMPARABLE_METHOD_DATA_OR_TOPOLOGY"
    current = case["summary"]["metrics"]["online_elapsed_ms"]["p50"]
    reference = baseline["summary"]["metrics"]["online_elapsed_ms"]["p50"]
    if current is None or reference is None or reference <= 0:
        return None, "BASELINE_OR_CURRENT_UNMEASURED"
    return current / reference, None
