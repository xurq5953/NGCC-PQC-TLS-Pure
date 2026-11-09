"""Separate, source/runtime-bound qualification for every TLS binding and workload."""

from __future__ import annotations

import hashlib
from pathlib import Path

from profiles.tls.backends import registered
from profiles.tls.inspection import once_per_inspection
from tools.contracts.errors import ContractError
from tools.runtime_sources import source_file

from .store import Store, now
from .types import digest
from .workloads import get_profile

ROOT = Path(__file__).resolve().parents[1]


@once_per_inspection
def _basis(backend_id: str) -> dict:
    backend = registered()[backend_id]
    prefix = backend.prefix()
    sources = (
        "benchmark/cycles.py",
        "benchmark/cycle_protocol.py",
        "benchmark/persistent_transport.py",
        "benchmark/workloads.py",
        "native/tls_reference/persistent_client.c",
        "native/tls_hitls/transport.py",
        "profiles/tls/benchmark_gateway.py",
    )
    reports = ("build-report.json", "transport-build-report.json", "validation-report.json")
    return {
        "backend_id": backend_id,
        "prefix": str(prefix),
        "sources": {name: hashlib.sha256(source_file(ROOT, name).read_bytes()).hexdigest() for name in sources},
        "runtime": {name: hashlib.sha256((prefix.parent / name).read_bytes()).hexdigest() if (prefix.parent / name).is_file() else None for name in reports},
    }


def identity(backend_id: str, tls_profile_id: str, workload_id: str) -> dict:
    return {**_basis(backend_id), "tls_profile_id": tls_profile_id, "workload": get_profile(workload_id).snapshot()}


@once_per_inspection
def statuses(backend_id: str, workload_id: str, store: Store | None = None) -> dict:
    """Read the evidence index once, without probing every possible TLS pairing."""
    store = store or Store()
    root = store.path("workload-qualifications")
    result = {}
    if not root.exists():
        return result
    basis = _basis(backend_id)
    for index, path in enumerate(root.iterdir()):
        if index >= 4096:
            raise ContractError("LIMIT_EXCEEDED", "Workload qualification index exceeds its bound")
        record = store.read_json(path)
        binding = record.get("identity", {})
        if binding.get("backend_id") != backend_id or binding.get("workload", {}).get("id") != workload_id:
            continue
        if binding != {**basis, "tls_profile_id": binding.get("tls_profile_id"), "workload": get_profile(workload_id).snapshot()}:
            continue
        if record.get("status") == "PASS":
            result[binding["tls_profile_id"]] = {"status": "PASS", "available": True, "reason": None, "run_id": record["run_id"]}
        elif record.get("status") == "FAIL":
            result[binding["tls_profile_id"]] = {"status": "FAIL", "available": False, "reason": record["reason"]}
    return result


def status(backend_id: str, tls_profile_id: str, workload_id: str, store: Store | None = None) -> dict:
    records = statuses(backend_id, workload_id, store)
    if tls_profile_id in records:
        return records[tls_profile_id]
    return {"status": "NOT_RUN", "available": False, "reason": "该 TLS 组合尚未通过此固定场景的真实连接验收"}


def record_failure(store: Store, backend_id: str, tls_profile_id: str, workload_id: str, reason: str) -> None:
    binding = identity(backend_id, tls_profile_id, workload_id)
    store.write_json(store.path("workload-qualifications", digest(binding) + ".json"), {"identity": binding, "status": "FAIL", "reason": reason, "verified_at": now()})


def record_pass(store: Store, backend_id: str, tls_profile_id: str, sample: dict) -> dict:
    profile = get_profile(sample["workload_profile_id"])
    connections = sample["connection_evidence"]
    if (
        sample["status"] != "success"
        or sample["confirmed_count"] != profile.item_count
        or sample["completed_requests"] != profile.request_count
        or sample["initial_connections"] != profile.pool_size
        or sample["reconnections"]
        or len(connections) != profile.pool_size
        or len({row["connection_id"] for row in connections}) != profile.pool_size
        or any(not row["connection_id"] or row["request_count"] < 1 for row in connections)
        or sum(row["request_count"] for row in connections) != profile.request_count
    ):
        raise ContractError("PROFILE_UNVERIFIED", "Real cycle did not prove the fixed connection/request/ACK counts")
    path = store.group_path(sample["group_id"]) / "cases" / sample["case_id"] / "cycles" / str(sample["repeat_index"]) / "requests.jsonl"
    from tools.contracts.canonical_encoding import load_json

    events = [load_json(line) for line in store.lines(path, 4 * 1024 * 1024)]
    if len(events) != profile.request_count or any(row["state"] != "confirmed" for row in events) or len({row["request_id"] for row in events}) != profile.request_count:
        raise ContractError("PROFILE_UNVERIFIED", "Qualification requires every real request and confirmation")
    binding = identity(backend_id, tls_profile_id, profile.id)
    value = {
        "identity": binding,
        "status": "PASS",
        "run_id": sample["group_id"],
        "dataset_digest": sample["dataset_digest"],
        "connection_evidence": connections,
        "request_log_sha256": hashlib.sha256(store.read(path, 4 * 1024 * 1024)).hexdigest(),
        "verified_at": now(),
    }
    store.write_json(store.path("workload-qualifications", digest(binding) + ".json"), value)
    return value
