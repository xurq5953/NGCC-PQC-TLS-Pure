"""P02 RunResult assembly and closed public artifact access for P07."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from types import MappingProxyType
from typing import Any

from tools.contracts.business_validation import validate_run_result
from tools.contracts.errors import ContractError

PUBLIC_ARTIFACT_IDS = MappingProxyType({
    "config": "config.json",
    "result": "result.json",
    "experiment": "experiment.json",
    "context": "context.json",
    "keygen": "keygen.json",
    "sign": "sign.json",
    "observations": "observations.json",
})
PUBLIC_ARTIFACT_NAMES = tuple(PUBLIC_ARTIFACT_IDS.values())
_ITEM_STATES = ("ACCEPTED", "REJECTED", "NOT_SENT", "UNKNOWN", "PENDING")
_TIMING_NAMES = (
    "sign_compute_ns",
    "verify_compute_ns",
    "native_wall_ms",
    "batch_elapsed_ms",
    "tls_phase_observed_ms",
)


def assemble_result(
    snapshot: dict[str, Any],
    state: str,
    *,
    timings: dict[str, Any],
    curve: list[dict[str, Any]] | None,
    environment_digest: str,
    build_ids: list[str],
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate the frozen P02 result from repository observations.

    ``snapshot.items`` is the persisted per-payment partition and
    ``snapshot.attempts`` is the persisted HTTP-attempt journal.  The frozen
    Dataset is used only to ensure that every workload item has an observation;
    it never supplies an execution decision or count.
    """
    if not isinstance(snapshot, dict):
        raise ContractError("RESULT_INCOMPLETE", "Run snapshot must be an object")
    config = snapshot.get("config")
    observed_items = snapshot.get("items")
    attempts = snapshot.get("attempts")
    if not isinstance(config, dict) or not isinstance(observed_items, list) or not isinstance(attempts, list):
        raise ContractError("RESULT_INCOMPLETE", "Run snapshot is missing config, items, or attempts")
    if not isinstance(timings, dict):
        raise ContractError("RESULT_INCOMPLETE", "Measured timings must be an object")
    if not isinstance(environment_digest, str) or not isinstance(build_ids, list):
        raise ContractError("RESULT_INCOMPLETE", "Environment digest and build IDs must be supplied")

    items = deepcopy(observed_items)
    counts = {name.lower(): 0 for name in _ITEM_STATES}
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or item.get("state") not in _ITEM_STATES:
            raise ContractError("RESULT_INCOMPLETE", "Snapshot contains an unrecognized item partition")
        payment_id = item.get("payment_id")
        if not isinstance(payment_id, str) or payment_id in seen:
            raise ContractError("CONTENT_CONFLICT", "Snapshot item payment IDs must be unique")
        seen.add(payment_id)
        counts[item["state"].lower()] += 1

    dataset = snapshot.get("dataset")
    if isinstance(dataset, dict) and isinstance(dataset.get("items"), list):
        dataset_ids = [entry.get("payment_id") for entry in dataset["items"] if isinstance(entry, dict)]
        if len(dataset_ids) != len(dataset["items"]) or set(dataset_ids) != seen or len(dataset_ids) != len(seen):
            raise ContractError("RESULT_INCOMPLETE", "Persisted item partitions do not cover the frozen Dataset")

    duplicate_attempts = 0
    for attempt in attempts:
        if not isinstance(attempt, dict):
            raise ContractError("RESULT_INCOMPLETE", "Snapshot contains a malformed Attempt")
        duplicate_attempts += int(attempt.get("duplicate") is True)
    counts["total"] = len(items)
    counts["duplicate_attempts"] = duplicate_attempts

    supplied_reasons = timings.get("reason_codes")
    if not isinstance(supplied_reasons, dict):
        supplied_reasons = {}
    normalized_times: dict[str, Any] = {}
    normalized_reasons: dict[str, str | None] = {}
    for name in _TIMING_NAMES:
        value = timings.get(name)
        reason = supplied_reasons.get(name)
        if type(value) in (int, float) and value == 0:
            value, reason = None, "NOT_MEASURED"
        normalized_times[name] = value
        if value is None:
            normalized_reasons[name] = reason or "NOT_MEASURED"
        else:
            normalized_reasons[name] = reason
    normalized_times["reason_codes"] = normalized_reasons

    elapsed_ms = normalized_times["batch_elapsed_ms"]
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or elapsed_ms <= 0:
        throughput = None
        throughput_reason = "NOT_MEASURED"
    else:
        throughput = counts["accepted"] / (elapsed_ms / 1000)
        throughput_reason = None

    result = {
        "schema_version": "1.0.0",
        "run_id": config.get("run_id"),
        "state": state,
        "mode": "realtime",
        "config": deepcopy(config),
        "counts": counts,
        "items": items,
        "attempts": deepcopy(attempts),
        "timings": normalized_times,
        "accepted_throughput": throughput,
        "throughput_reason_code": throughput_reason,
        # The worker supplies observed buckets.  Missing observations stay empty;
        # terminal accepted Runs are rejected by the P02 validator if closure is absent.
        "acceptance_curve": deepcopy(curve) if curve is not None else [],
        "environment_digest": environment_digest,
        "build_ids": deepcopy(build_ids),
        "combined_change": False,
        "error": deepcopy(error),
    }
    validate_run_result(result)
    return result


def publish_result(run_id: str, result: dict[str, Any]) -> dict[str, Any]:
    """Atomically publish a validated, public RunResult under its owned Run."""
    from tools.contracts.canonical_encoding import load_json

    from . import runtime_files as files

    files.canonical_run_id(run_id)
    if not isinstance(result, dict) or result.get("run_id") != run_id:
        raise ContractError("RUN_CONTEXT_MISMATCH", "RunResult identity differs from its storage Run")
    validate_run_result(result)
    path = files.run_directory(run_id) / "result.json"
    files.publish_json(path, result)
    published = load_json(files.read(path))
    validate_run_result(published)
    if published != result:
        raise ContractError("CONTENT_CONFLICT", "Published RunResult differs from the validated result")
    return published


def list_public_artifacts(run_id: str, *, committed_result: bytes | None, inputs_confirmed: bool = True) -> list[dict[str, Any]]:
    """List fixed resources, using only already verified committed result bytes."""
    from . import runtime_files as files

    root = files.run_directory(run_id)
    values = []
    for artifact_id, name in PUBLIC_ARTIFACT_IDS.items():
        if not inputs_confirmed and artifact_id != "result":
            continue
        if artifact_id == "result":
            if committed_result is None:
                continue
            raw = committed_result
        else:
            try:
                raw = files.read(root / name)
            except FileNotFoundError:
                continue
        values.append({"artifact_id": artifact_id, "name": name, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    return values


def public_artifact_name(artifact_id: str) -> str:
    """Resolve an exact public resource identifier without constructing a path."""
    if type(artifact_id) is not str or artifact_id not in PUBLIC_ARTIFACT_IDS:
        raise ContractError("SCHEMA_INVALID", "Artifact identifier is not publicly downloadable", "artifact_id")
    return PUBLIC_ARTIFACT_IDS[artifact_id]


def read_public_artifact(run_id: str, name: str) -> Any:
    """Read a JSON artifact by allowlisted basename, never by caller path."""
    from tools.contracts.canonical_encoding import load_json

    return load_json(read_public_artifact_bytes(run_id, name))


def read_public_artifact_bytes(run_id: str, name: str) -> bytes:
    """Preserve exact artifact bytes across the camelCase control envelope."""
    from . import runtime_files as files

    if name not in PUBLIC_ARTIFACT_NAMES:
        raise ContractError("SCHEMA_INVALID", "Artifact name is not publicly downloadable", "name")
    root = files.run_directory(run_id)
    try:
        return files.read(root / name)
    except FileNotFoundError as exc:
        raise ContractError("RUN_NOT_FOUND", "Public artifact is unavailable", "name") from exc
