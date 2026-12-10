"""Execution contracts for the TLS protocol and transfer-cycle experiments."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from math import prod
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from tools.contracts.errors import ContractError

if TYPE_CHECKING:
    from .workloads import Workload

BENCHMARK_VERSION = "tls-benchmark-v1"
ExperimentVersion = Literal["tls-benchmark-v1"]
SamplingPolicy = Literal["successful_repeats", "planned_cycles"]
NETWORKS = ("local", "delay20", "limited")
TLS_METHODS = frozenset({BENCHMARK_VERSION, "tls-curl-v1", "tls-openhitls-v1", "tls-transfer-cycle-v1"})
TERMINAL = frozenset({"completed", "completed_with_failures", "failed", "cancelled", "interrupted"})
FIXED_POLICY = {
    "item_count": 100,
    "packet_size": 100,
    "connection_policy": "fresh_per_packet",
    "concurrency": 1,
    "connect_timeout_s": 10,
    "request_timeout_s": 120,
    "repeat_timeout_s": 150,
}


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def uuid_text(value: Any) -> str:
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError) as error:
        raise ContractError("INVALID_ID", "A canonical UUID is required") from error
    return value


def exact(value: Any, fields: set[str], field: str = "draft") -> dict:
    if not isinstance(value, dict):
        raise ContractError("SCHEMA_INVALID", "An object is required", field)
    if set(value) != fields:
        raise ContractError("UNKNOWN_FIELD", "Unexpected or missing object fields", field)
    return value


def choices(value: Any, allowed: tuple[str, ...], field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(type(item) is not str or item not in allowed for item in value):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Select registered values", field)
    if len(value) != len(set(value)):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Duplicate selections are forbidden", field)
    return tuple(item for item in allowed if item in value)


@dataclass(frozen=True)
class Draft:
    dataset_source: str
    dataset_id: str | None
    key_establishment_ids: tuple[str, ...]
    tls_authentication_ids: tuple[str, ...]
    network_profile_ids: tuple[str, ...]
    repetitions: int
    sampling_policy: SamplingPolicy
    tls_mode: str
    tls_backend_id: str
    security_level: int
    classical_group: str | None
    workload: Workload | None = None

    @property
    def method(self) -> str:
        return BENCHMARK_VERSION

    @property
    def case_count(self) -> int:
        return prod(map(len, (self.key_establishment_ids, self.tls_authentication_ids, self.network_profile_ids)))

    def to_dict(self) -> dict:
        return {
            "spec_version": BENCHMARK_VERSION,
            "sampling_policy": self.sampling_policy,
            "dataset": {"source": self.dataset_source, "dataset_id": self.dataset_id},
            "key_establishment_ids": list(self.key_establishment_ids),
            "tls_authentication_ids": list(self.tls_authentication_ids),
            "network_profile_ids": list(self.network_profile_ids),
            "repetitions": self.repetitions,
            "tls_mode": self.tls_mode,
            "tls_backend_id": self.tls_backend_id,
            "security_level": self.security_level,
            "classical_group": self.classical_group,
            **({"workload": self.workload.parameters()} if self.workload is not None else {}),
        }


def parse_draft(value: Any) -> Draft:
    if not isinstance(value, dict):
        raise ContractError("SCHEMA_INVALID", "An object is required", "draft")
    version = value.get("spec_version")
    if version != BENCHMARK_VERSION:
        raise ContractError("SCHEMA_INVALID", "Unsupported benchmark specification", "spec_version")
    policy = value.get("sampling_policy")
    if policy not in ("successful_repeats", "planned_cycles"):
        raise ContractError("SCHEMA_INVALID", "Unsupported sampling policy", "sampling_policy")
    fields = {
        "spec_version",
        "sampling_policy",
        "dataset",
        "key_establishment_ids",
        "tls_authentication_ids",
        "network_profile_ids",
        "repetitions",
        "tls_mode",
        "tls_backend_id",
        "security_level",
        "classical_group",
    }
    if policy == "planned_cycles":
        fields.add("workload")
    value = exact(value, fields)
    data = exact(value["dataset"], {"source", "dataset_id"}, "dataset")
    if data["source"] not in ("auto", "existing"):
        raise ContractError("SCHEMA_INVALID", "Data source must be auto or existing", "dataset.source")
    if data["source"] == "auto":
        if data["dataset_id"] is not None:
            raise ContractError("SCHEMA_INVALID", "Automatic data cannot specify an existing ID", "dataset.dataset_id")
    else:
        uuid_text(data["dataset_id"])
    workload = None
    if policy == "planned_cycles":
        from .workloads import parse

        workload = parse(value["workload"])
    repetitions = value["repetitions"]
    if type(repetitions) is not int or not 1 <= repetitions <= 100:
        raise ContractError("LIMIT_EXCEEDED", "Repetitions must be an integer from 1 to 100", "repetitions")
    from profiles.tls.backends import registered
    from profiles.tls.reference_bindings import trial_inventory

    backend_id = value["tls_backend_id"]
    if not isinstance(backend_id, str) or backend_id not in registered():
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Unknown TLS backend", "tls_backend_id")
    mode = value["tls_mode"]
    if mode not in ("pure_pqc", "hybrid"):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Unknown TLS mode", "tls_mode")
    security_level = value["security_level"]
    if type(security_level) is not int or security_level not in range(6):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "NIST minimum security category must be 0 through 5", "security_level")
    classical_group = value["classical_group"]
    if classical_group not in ((None,) if mode == "pure_pqc" else ("x25519", "p256", "p384")):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Classical key exchange must match TLS mode", "classical_group")
    sigs, kems = trial_inventory(backend_id)
    key_establishments = tuple(row["id"] for row in kems)
    authentications = tuple(row["id"] for row in sigs)
    draft = Draft(
        data["source"],
        data["dataset_id"],
        choices(value["key_establishment_ids"], key_establishments, "key_establishment_ids"),
        choices(value["tls_authentication_ids"], authentications, "tls_authentication_ids"),
        choices(value["network_profile_ids"], NETWORKS, "network_profile_ids"),
        repetitions,
        policy,
        mode,
        backend_id,
        security_level,
        classical_group,
        workload,
    )
    if draft.case_count * repetitions > 1000:
        raise ContractError("EXPERIMENT_LIMIT_EXCEEDED", "At most 1000 experiment repeats are allowed", "draft")
    if workload is not None:
        from .planning import workload_plan

        workload_plan(workload, repetitions, draft.case_count)
    return draft
