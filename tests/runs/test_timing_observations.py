"""Pure P07 timing normalization checks; no C process or TLS request is started."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.business.pqc.orchestration import observations

RUN_ID = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("sign_compute_ns", 0, (None, "NOT_MEASURED")),
        ("verify_compute_ns", 0, (None, "NOT_MEASURED")),
        ("sign_compute_ns", None, (None, "NOT_MEASURED")),
        ("verify_compute_ns", None, (None, "NOT_MEASURED")),
        ("sign_compute_ns", 17, (17, None)),
        ("verify_compute_ns", 23, (23, None)),
    ],
)
def test_native_item_compute_timing_requires_a_positive_measurement(name: str, value: int | None, expected: tuple[int | None, str | None]) -> None:
    native_result = {
        "items": [
            {
                name: value,
                "timing_reasons": {"sign_compute_ns": None, "verify_compute_ns": None},
            }
        ]
    }

    assert observations._sum_native_item_timing(native_result, name) == expected


def test_sign_summary_normalizes_zero_and_preserves_positive_native_timings() -> None:
    zero = observations.compute_sign_timings({
        "status": "PROCESSED",
        "items": [{"sign_compute_ns": 0, "timing_reasons": {"sign_compute_ns": None}}],
        "native_wall_ms": 0.0,
        "native_wall_reason_code": None,
    })
    assert zero == {
        "sign_compute_ns": None,
        "native_wall_ms": None,
        "reason_codes": {
            "sign_compute_ns": "NOT_MEASURED",
            "native_wall_ms": "NOT_MEASURED",
        },
    }

    positive = observations.compute_sign_timings({
        "status": "PROCESSED",
        "items": [
            {"sign_compute_ns": 17, "timing_reasons": {"sign_compute_ns": None}},
            {"sign_compute_ns": 23, "timing_reasons": {"sign_compute_ns": None}},
        ],
        "native_wall_ms": 1.25,
        "native_wall_reason_code": None,
    })
    assert positive == {
        "sign_compute_ns": 40,
        "native_wall_ms": 1.25,
        "reason_codes": {"sign_compute_ns": None, "native_wall_ms": None},
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, (None, "NOT_MEASURED")), (0.0, (None, "NOT_MEASURED")), (1.25, (1.25, None))],
)
def test_native_wall_summary_requires_positive_measurement(value: int | float, expected: tuple[float | None, str | None]) -> None:
    assert observations._native_wall({"native_wall_ms": value, "native_wall_reason_code": None}) == expected


@pytest.mark.parametrize(("value", "expected"), [(0, False), (0.0, False), (0.001, True), (True, False)])
def test_tls_phase_measurement_helper_rejects_zero_without_inventing_a_phase(value: int | float | bool, expected: bool) -> None:
    assert observations._finite_positive(value) is expected


def test_packet_without_persistent_transport_evidence_keeps_tls_phase_unmeasured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(observations, "_append_observation", lambda _run_id, _value: None)
    packet_call = SimpleNamespace(evidence_refs=(), outcome="CONFIRMED", http_status=200)

    result = observations.observe_packet(RUN_ID, packet_call)

    assert result["tls_phase_observed_ms"] is None
    assert result["reason_codes"]["tls_phase_observed_ms"] == "NOT_MEASURED"
