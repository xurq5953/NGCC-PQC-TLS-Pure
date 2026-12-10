"""Immutable byte-transfer workloads for the TLS cycle runner."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from tools.contracts.errors import ContractError

from .types import digest, exact

MAX_ITEMS = 2000
MAX_ITEMS_PER_REQUEST = 100
MAX_ITEM_BYTES = 3072
PARAMETERS = {"item_bytes", "request_count", "items_per_request", "connection_policy", "pool_size"}


@dataclass(frozen=True)
class Workload:
    item_bytes: int
    request_count: int
    items_per_request: int
    connection_policy: str
    pool_size: int

    @property
    def item_count(self) -> int:
        return self.request_count * self.items_per_request

    @property
    def cycle_timeout_s(self) -> int:
        return 120 if self.connection_policy == "fixed_keepalive_pool" else 60

    @property
    def id(self) -> str:
        return "transfer-" + digest(self.parameters())[:32]

    def parameters(self) -> dict:
        return asdict(self)

    def snapshot(self) -> dict:
        return {
            **self.parameters(),
            "id": self.id,
            "item_count": self.item_count,
            "cycle_timeout_s": self.cycle_timeout_s,
            "profile_version": "tls-transfer-1",
            "execution_version": "tls-transfer-cycle-1",
        }

    def indices(self, request_index: int) -> range:
        if type(request_index) is not int or not 1 <= request_index <= self.request_count:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Request index is outside the transfer cycle")
        start = (request_index - 1) * self.items_per_request + 1
        return range(start, start + self.items_per_request)


PROTOCOL_WORKLOAD = Workload(256, 1, 100, "fresh", 1)


PRESETS = {
    "single-request": Workload(1024, 1, 100, "fresh", 1),
    "single-connection": Workload(2048, 10, 100, "single_keepalive", 1),
    "connection-pool": Workload(512, 2000, 1, "fixed_keepalive_pool", 8),
}


def parse(value: Any) -> Workload:
    value = exact(value, PARAMETERS, "workload")
    for field, limit in (("item_bytes", MAX_ITEM_BYTES), ("request_count", MAX_ITEMS), ("items_per_request", MAX_ITEMS_PER_REQUEST), ("pool_size", 8)):
        if type(value[field]) is not int or not 1 <= value[field] <= limit:
            raise ContractError("LIMIT_EXCEEDED", f"Expected an integer from 1 to {limit}", f"workload.{field}")
    profile = Workload(**value)
    policy = profile.connection_policy
    if policy not in ("fresh", "single_keepalive", "fixed_keepalive_pool"):
        raise ContractError("SCHEMA_INVALID", "Unknown connection policy", "workload.connection_policy")
    if (policy == "fresh" and profile.request_count != 1) or (policy != "fixed_keepalive_pool" and profile.pool_size != 1) or profile.pool_size > profile.request_count:
        raise ContractError("SCHEMA_INVALID", "Request count and connection pool do not match the connection policy", "workload")
    if profile.item_count > MAX_ITEMS:
        raise ContractError("LIMIT_EXCEEDED", f"At most {MAX_ITEMS} messages per cycle", "workload")
    return profile


def from_snapshot(value: dict) -> Workload:
    profile = parse({key: value.get(key) for key in PARAMETERS})
    if value != profile.snapshot():
        raise ContractError("PROFILE_MISMATCH", "Frozen transfer workload differs from its declared parameters")
    return profile


def validate_payloads(items: tuple[bytes, ...], profile: Workload) -> None:
    if len(items) != profile.item_count or any(type(item) is not bytes or len(item) != profile.item_bytes for item in items):
        raise ContractError("CONTENT_CONFLICT", "Dataset does not match the declared message count and byte size")
