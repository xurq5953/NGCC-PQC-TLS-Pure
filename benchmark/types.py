"""Small strict bench-1 execution contract; no user-controlled process inputs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from tools.contracts.errors import ContractError

TRIPLE = ("algorithm_id", "parameter_set_id", "implementation_id")
KEY_ESTABLISHMENTS = ("ke-x25519", "ke-x25519-mlkem768")
AUTHENTICATIONS = ("auth-ecdsa-p256", "auth-mldsa65")
NETWORKS = ("local", "delay20", "limited")
TLS_METHODS = frozenset({"tls-curl-v1", "tls-openhitls-v1", "tls-business-cycle-v1"})
TERMINAL = frozenset({"completed", "completed_with_failures", "failed", "cancelled", "interrupted"})
FIXED_POLICY = {
    "item_count": 100,
    "packet_size": 100,
    "connection_policy": "fresh_per_packet",
    "concurrency": 1,
    "connect_timeout_s": 10,
    "request_timeout_s": 120,
    "repeat_timeout_s": 150,
    "method": "fullchain-curl-v1",
}


def tls_choices() -> tuple[tuple[str, ...], tuple[str, ...]]:
    from .menu import bindings, options

    rows = bindings()
    menu = options()
    return (
        tuple(dict.fromkeys((*KEY_ESTABLISHMENTS, *(row["key_establishment_id"] for row in rows), *(row["id"] for row in menu["key_establishments"])))),
        tuple(dict.fromkeys((*AUTHENTICATIONS, *(row["tls_authentication_id"] for row in rows), *(row["id"] for row in menu["signatures"])))),
    )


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
        raise ContractError("UNKNOWN_FIELD", "Object fields do not match bench-1", field)
    return value


def choices(value: Any, allowed: tuple[str, ...], field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(type(item) is not str or item not in allowed for item in value):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Select registered values", field)
    if len(value) != len(set(value)):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Duplicate selections are forbidden", field)
    return tuple(item for item in allowed if item in value)


@dataclass(frozen=True)
class Signature:
    algorithm_id: str
    parameter_set_id: str
    implementation_id: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class Draft:
    dataset_source: str
    dataset_id: str | None
    signatures: tuple[Signature, ...]
    key_establishment_ids: tuple[str, ...]
    tls_authentication_ids: tuple[str, ...]
    network_profile_ids: tuple[str, ...]
    repetitions: int
    spec_version: str = "bench-1"
    tls_mode: str = "hybrid"
    tls_backend_id: str = "oqs-reference"
    security_level: int = 0
    classical_group: str | None = "x25519"
    workload_profile_id: str | None = None

    @property
    def method(self) -> str:
        if self.spec_version == "bench-4":
            return "tls-business-cycle-v1"
        if self.spec_version == "bench-1":
            return "fullchain-curl-v1"
        return "tls-openhitls-v1" if self.tls_backend_id == "openhitls" else "tls-curl-v1"

    def to_dict(self) -> dict:
        return {
            "spec_version": self.spec_version,
            "dataset": {"source": self.dataset_source, "dataset_id": self.dataset_id},
            **({"message_signatures": [item.to_dict() for item in self.signatures]} if self.spec_version == "bench-1" else {}),
            "key_establishment_ids": list(self.key_establishment_ids),
            "tls_authentication_ids": list(self.tls_authentication_ids),
            "network_profile_ids": list(self.network_profile_ids),
            "repetitions": self.repetitions,
            **(
                {"tls_mode": self.tls_mode, "tls_backend_id": self.tls_backend_id, "security_level": self.security_level, "classical_group": self.classical_group}
                if self.spec_version in {"bench-3", "bench-4"}
                else {}
            ),
            **({"workload_profile_id": self.workload_profile_id} if self.spec_version == "bench-4" else {}),
        }


def parse_draft(value: Any) -> Draft:
    fixed = isinstance(value, dict) and value.get("spec_version") == "bench-4"
    reference = isinstance(value, dict) and value.get("spec_version") in {"bench-3", "bench-4"}
    tls_only = isinstance(value, dict) and value.get("spec_version") in {"bench-2", "bench-3", "bench-4"}
    fields = {"spec_version", "dataset", "key_establishment_ids", "tls_authentication_ids", "network_profile_ids", "repetitions"}
    if reference:
        fields |= {"tls_mode", "tls_backend_id", "security_level", "classical_group"}
    if fixed:
        fields.add("workload_profile_id")
    value = exact(value, fields if tls_only else fields | {"message_signatures"})
    if value["spec_version"] not in {"bench-1", "bench-2", "bench-3", "bench-4"}:
        raise ContractError("SCHEMA_INVALID", "Unsupported benchmark specification", "spec_version")
    data = exact(value["dataset"], {"source", "dataset_id"}, "dataset")
    if data["source"] not in ("auto", "existing"):
        raise ContractError("SCHEMA_INVALID", "Data source must be auto or existing", "dataset.source")
    if data["source"] == "auto":
        if data["dataset_id"] is not None:
            raise ContractError("SCHEMA_INVALID", "Automatic data cannot specify an existing ID", "dataset.dataset_id")
    else:
        uuid_text(data["dataset_id"])
    if fixed:
        from .workloads import get_profile

        get_profile(value["workload_profile_id"])
        if data["source"] != "existing":
            raise ContractError("SCHEMA_INVALID", "Fixed workloads require one frozen dataset", "dataset")
    signatures = [] if tls_only else value["message_signatures"]
    if not tls_only and (not isinstance(signatures, list) or not 1 <= len(signatures) <= 200):
        raise ContractError("EMPTY_SELECTION", "Select at least one exact message signature", "message_signatures")
    leaves = []
    for item in signatures:
        item = exact(item, set(TRIPLE), "message_signatures")
        if any(type(item[key]) is not str or not 1 <= len(item[key]) <= 128 for key in TRIPLE):
            raise ContractError("SCHEMA_INVALID", "Invalid signature identity", "message_signatures")
        leaves.append(Signature(**item))
    if len(leaves) != len(set(leaves)):
        raise ContractError("INVALID_EXPERIMENT_SELECTION", "Duplicate signature selections are forbidden", "message_signatures")
    repetitions = value["repetitions"]
    if type(repetitions) is not int or not 1 <= repetitions <= 100:
        raise ContractError("LIMIT_EXCEEDED", "Repetitions must be an integer from 1 to 100", "repetitions")
    key_establishments, authentications = tls_choices()
    if reference:
        from profiles.tls.backends import registered

        backends = registered()
        backend_id = value["tls_backend_id"]
        if not isinstance(backend_id, str) or backend_id not in backends:
            raise ContractError("INVALID_EXPERIMENT_SELECTION", "Unknown TLS backend", "tls_backend_id")
        if value["tls_mode"] not in backends[backend_id].backend()["modes"]:
            raise ContractError("INVALID_EXPERIMENT_SELECTION", "Unsupported mode for this TLS backend", "tls_mode")
        if type(value["security_level"]) is not int or value["security_level"] not in range(6):
            raise ContractError("INVALID_EXPERIMENT_SELECTION", "NIST minimum security category must be 0 through 5", "security_level")
        if value["classical_group"] not in ({None} if value["tls_mode"] == "pure_pqc" else {"x25519", "p256", "p384"}):
            raise ContractError("INVALID_EXPERIMENT_SELECTION", "Classical key exchange must match TLS mode", "classical_group")
    draft = Draft(
        data["source"],
        data["dataset_id"],
        tuple(sorted(leaves, key=lambda item: tuple(item.to_dict()[key] for key in TRIPLE))),
        choices(value["key_establishment_ids"], key_establishments, "key_establishment_ids"),
        choices(value["tls_authentication_ids"], authentications, "tls_authentication_ids"),
        choices(value["network_profile_ids"], NETWORKS, "network_profile_ids"),
        repetitions,
        value["spec_version"],
        value.get("tls_mode", "hybrid"),
        value.get("tls_backend_id", "oqs-reference"),
        value.get("security_level", 0),
        value.get("classical_group", "x25519"),
        value.get("workload_profile_id"),
    )
    case_count = (1 if tls_only else len(draft.signatures)) * len(draft.key_establishment_ids) * len(draft.tls_authentication_ids) * len(draft.network_profile_ids)
    if case_count > 200 or case_count * repetitions > 1000:
        raise ContractError("EXPERIMENT_LIMIT_EXCEEDED", "At most 200 cases and 1000 full-chain repeats are allowed", "draft")
    if fixed:
        from .workloads import workload_plan

        workload_plan(draft.workload_profile_id, repetitions, case_count)
    return draft
