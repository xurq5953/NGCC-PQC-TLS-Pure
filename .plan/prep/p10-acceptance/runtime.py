"""Six-gate report guard and frozen P10 execution contract.

This is a preparation module, not a gate implementation or CLI.  The formal
commands remain ``tools/planctl.py verify P10`` and its per-case form.  The
root-owned gate bodies must collect observations from the real release before
they can produce a report accepted by the helper below.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


GATE_IDS = tuple(f"P10-G{number:02d}" for number in range(1, 7))

# Fixed review contract only; it does not establish that any gate was run.
GATE_CONTRACTS: dict[str, dict[str, Any]] = {
    "P10-G01": {
        "required_observation": "current source snapshot, lock/provenance, and current P01-P09 evidence with no stale dependency",
        "recurse_full_predecessor_queue": False,
    },
    "P10-G02": {
        "required_observation": "owned start, both real TLS profiles, real C/Run closure, active-Run authenticated cancel, stop/restart, and same-Run history",
        "preserve_unrelated_services": True,
    },
    "P10-G03": {
        "required_observation": "a distinct loopback-only network namespace, successful local browser/TLS/C/acceptance demo, failed direct external TCP/443, and missing-resource refusal",
        "host_network_mutation": False,
    },
    "P10-G04": {
        "required_observation": "the exact G03 synthetic 100/1000 Run and UI/DB/Result/Attempt/config reconciliation, tamper, and read-only repeat query",
        "reuse_same_demo_observation": True,
        "rerun_payment_matrix": False,
    },
    "P10-G05": {
        "required_observation": "positive owned-data reset plus empty/root/symlink/foreign-database/active-worker refusal and retained sentinels",
        "require_real_stopped_api_and_worker": True,
        "preserve_manager_lock_marker_and_tls_gateway": True,
    },
    "P10-G06": {
        "required_observation": "offline package bytes/provenance, source and license closure, secret exclusion, and hardware-specific support matrix",
        "claim_unmeasured_hardware": False,
    },
}


class GateAssertionFailure(RuntimeError):
    """A measured requirement failed; report text contains only fixed labels."""


@dataclass
class GateChecks:
    """Tiny assertion counter for actual gate bodies; no mock/skip success path."""

    gate_id: str
    assertions: int = 0
    failures: list[str] = field(default_factory=list)
    skipped: int = 0

    def __post_init__(self) -> None:
        if self.gate_id not in GATE_IDS:
            raise ValueError("unknown fixed P10 gate ID")

    def check(self, condition: Any, label: str) -> None:
        if not isinstance(label, str) or not label or len(label) > 240:
            raise ValueError("gate assertion label must be a short fixed string")
        self.assertions += 1
        if not condition:
            self.failures.append(label)

    def require(self, condition: Any, label: str) -> None:
        self.check(condition, label)
        if not condition:
            raise GateAssertionFailure(label)

    def equal(self, actual: Any, expected: Any, label: str) -> None:
        self.require(actual == expected, label)

    def report(self, *, artifacts: list[str] | None = None) -> dict[str, Any]:
        names = [] if artifacts is None else artifacts
        if not isinstance(names, list) or any(
            not isinstance(name, str)
            or not name
            or name.startswith("/")
            or ".." in name.split("/")
            or "\\" in name
            for name in names
        ):
            raise ValueError("gate artifacts must be safe repository-relative paths")
        status = "PASS" if self.assertions > 0 and self.skipped == 0 and not self.failures else "FAIL"
        return {
            "gate_id": self.gate_id,
            "status": status,
            "assertions": self.assertions,
            "skipped": self.skipped,
            "failures": list(self.failures),
            "artifacts": names,
        }


def validate_gate_report(gate_id: str, value: Any) -> dict[str, Any]:
    """Validate an actual gate's final JSON before its caller exits zero."""
    if gate_id not in GATE_IDS or not isinstance(value, dict):
        raise GateAssertionFailure("invalid fixed gate report identity")
    if (
        value.get("gate_id") != gate_id
        or value.get("status") != "PASS"
        or type(value.get("assertions")) is not int
        or value["assertions"] < 1
        or type(value.get("skipped")) is not int
        or value["skipped"] != 0
        or value.get("failures") != []
        or not isinstance(value.get("artifacts"), list)
    ):
        raise GateAssertionFailure("gate report has no positive, complete measured result")
    GateChecks(gate_id).report(artifacts=value["artifacts"])
    return value
