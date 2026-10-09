"""Pure P02 result assembly tests; no application or database initialization."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.business.pqc.orchestration.artifacts import assemble_result
from tools.contracts.errors import ContractError

ROOT = Path(__file__).resolve().parents[2]


def _fixture(name: str) -> dict:
    return json.loads((ROOT / "contracts" / "v1" / "examples" / name).read_text(encoding="utf-8"))


def _pending(payment_id: str) -> dict:
    return {
        "payment_id": payment_id,
        "state": "PENDING",
        "valid": None,
        "duplicate": False,
        "reason_code": None,
        "payload_digest": None,
    }


def _accepted(payment_id: str) -> dict:
    return {
        "payment_id": payment_id,
        "state": "ACCEPTED",
        "valid": True,
        "duplicate": False,
        "reason_code": None,
        "payload_digest": "a" * 64,
    }


def _snapshot(items: list[dict]) -> dict:
    config = _fixture("run_config.json")
    dataset = _fixture("dataset.json")
    return {
        "config": config,
        "state": "RUNNING",
        "dataset": dataset,
        "items": items,
        "attempts": [],
    }


def test_result_counts_use_actual_item_partitions_and_measured_throughput() -> None:
    snapshot = _snapshot([_accepted("pay-0001"), _pending("pay-0002")])
    result = assemble_result(
        snapshot,
        "RUNNING",
        timings={"batch_elapsed_ms": 100.0},
        curve=[{"elapsed_ms": 100.0, "unique_accepted": 1}],
        environment_digest="0" * 64,
        build_ids=[],
    )

    assert result["counts"] == {
        "accepted": 1,
        "rejected": 0,
        "not_sent": 0,
        "unknown": 0,
        "pending": 1,
        "total": 2,
        "duplicate_attempts": 0,
    }
    assert result["accepted_throughput"] == 10.0
    assert result["throughput_reason_code"] is None
    assert result["timings"]["sign_compute_ns"] is None
    assert result["timings"]["reason_codes"]["sign_compute_ns"] == "NOT_MEASURED"


def test_unobserved_elapsed_and_curve_are_not_invented() -> None:
    result = assemble_result(
        _snapshot([_pending("pay-0001"), _pending("pay-0002")]),
        "QUEUED",
        timings={},
        curve=None,
        environment_digest="0" * 64,
        build_ids=[],
    )

    assert result["timings"]["batch_elapsed_ms"] is None
    assert result["timings"]["reason_codes"]["batch_elapsed_ms"] == "NOT_MEASURED"
    assert result["accepted_throughput"] is None
    assert result["throughput_reason_code"] == "NOT_MEASURED"
    assert result["acceptance_curve"] == []


def test_terminal_accepted_result_requires_an_observed_curve_closure() -> None:
    with pytest.raises(ContractError):
        assemble_result(
            _snapshot([_accepted("pay-0001"), _pending("pay-0002")]),
            "CANCELLED",
            timings={"batch_elapsed_ms": 100.0},
            curve=None,
            environment_digest="0" * 64,
            build_ids=[],
        )


def test_snapshot_dataset_coverage_must_match_persisted_outcomes() -> None:
    with pytest.raises(ContractError):
        assemble_result(
            _snapshot([_pending("pay-0001")]),
            "RUNNING",
            timings={},
            curve=None,
            environment_digest="0" * 64,
            build_ids=[],
        )
