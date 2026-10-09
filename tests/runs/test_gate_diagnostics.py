"""Diagnostics must expose setup identity without disclosing exception payloads."""

from tests.runs.fixtures import GateSetupError
from tests.runs.gates import _safe_failure


def test_fixed_setup_code_is_visible_without_a_traceback():
    assert _safe_failure(GateSetupError("CONTROL_API_REJECTED")) == "GateSetupError:CONTROL_API_REJECTED"


def test_arbitrary_exception_text_is_not_visible():
    secret = "Bearer private-jwt-123"
    try:
        raise AttributeError(secret)
    except AttributeError as error:
        diagnostic = _safe_failure(error)
    assert secret not in diagnostic
    assert diagnostic.startswith("AttributeError at tests/runs/test_gate_diagnostics.py:")


def test_untrusted_setup_text_is_not_visible():
    assert _safe_failure(GateSetupError("Bearer private-jwt-123")) == "GateSetupError"
