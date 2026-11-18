"""Bounded fixed-cycle scheduler. One group worker; at most eight in-flight requests."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from uuid import uuid4

from tools.contracts.errors import ContractError

from .cycle_protocol import make_packet, validate_ack
from .persistent_transport import Session, client_binary
from .store import Store, now
from .types import canonical
from .workloads import from_snapshot, validate_payloads


def run_cycle(
    store: Store,
    config: dict,
    case: dict,
    context: dict,
    payloads: tuple[bytes, ...],
    repeat: int,
    experiment_gateway: object,
    cancelled: Callable[[], bool],
    *,
    session_factory: type = Session,
    binary: Path | None = None,
    material: tuple[Path, Path, Path] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    profile = from_snapshot(config["workload_profile"])
    validate_payloads(payloads, profile)
    cycle = {**context, "workload_profile": profile.snapshot(), "repeat_index": repeat, "cycle_id": str(uuid4())}
    root = store.group_path(config["group_id"]) / "cases" / case["case_id"] / "cycles" / str(repeat)
    store.write_json(root / "context.json", cycle)
    store.write_json(root / "ledger.json", {"closed": False, "accepted": {}, "confirmed_count": 0})
    sample = {
        **{key: case[key] for key in ("case_id", "key_establishment_id", "tls_authentication_id", "tls_profile_id", "network_profile_id")},
        "group_id": config["group_id"],
        "repeat_index": repeat,
        "request_id": cycle["cycle_id"],
        "dataset_digest": context["dataset_digest"],
        "method": config["method"],
        "topology": case["network_profile"]["topology"],
        "workload_profile_id": profile.id,
        "workload_profile": profile.snapshot(),
        "planned_count": profile.item_count,
        "planned_requests": profile.request_count,
        "confirmed_count": 0,
        "unknown_count": profile.item_count,
        "sent_requests": 0,
        "completed_requests": 0,
        "failed_requests": 0,
        "timeout_requests": 0,
        "skipped_requests": 0,
        "late_requests": 0,
        "not_started_requests": profile.request_count,
        "initial_connections": 0,
        "reconnections": 0,
        "connection_evidence": [],
        "dataset_raw_bytes": sum(map(len, payloads)),
        "raw_payload_bytes": 0,
        "http_request_body_bytes": 0,
        "http_response_body_bytes": 0,
        "status": "failed",
        "error": None,
        "curl": None,
        "tls_evidence": None,
        "online_elapsed_ms": None,
        "started_at": now(),
        "phase_data_reason": "TRANSFER_CYCLE_HAS_NO_COMPARABLE_LEGACY_CURL_PHASES",
        "tls_crypto_cpu": None,
    }
    sessions, pending, events, creations, owned = [], {}, [], [], []
    store.write_json(store.group_path(config["group_id"]) / "current-sample.json", sample)
    started = clock()
    deadline = started + profile.cycle_timeout_s
    last_progress = started
    current_identity = {"case_id": case["case_id"], "repeat_index": repeat, "request_id": cycle["cycle_id"], "started_monotonic_ns": str(int(started * 10**9))}
    store.update_status(config["group_id"], current=current_identity)

    def stopped() -> bool:
        return cancelled() or clock() >= deadline

    def observe(future: Future) -> None:
        nonlocal last_progress
        session, packet = pending.pop(future)
        sample["sent_requests"] += 1
        event = {"request_index": packet["request_index"], "request_id": packet["request_id"], "state": "failed"}
        try:
            observation = future.result()
            ack = validate_ack(packet, observation["response"])
            sample["confirmed_count"] += ack["confirmed_count"]
            sample["completed_requests"] += 1
            sample["http_request_body_bytes"] += observation.get("http_request_body_bytes", 0)
            sample["http_response_body_bytes"] += observation.get("http_response_body_bytes", 0)
            sample["tls_evidence"] = observation["tls_evidence"]
            event.update(
                state="confirmed",
                confirmed_count=ack["confirmed_count"],
                connection_id=observation["tls_evidence"]["connection_id"],
                connection_requests=observation["tls_evidence"]["connection_requests"],
            )
        except (ContractError, OSError, ValueError) as error:
            failure = error if isinstance(error, ContractError) else ContractError("TLS_TRANSPORT_ERROR", "Persistent request failed")
            event["error"] = failure.as_dict()
            sample["error"] = failure.as_dict()
            sample["failed_requests"] += 1
            sample["timeout_requests"] += failure.code == "NETWORK_TIMEOUT"
            session.close()
            if session in sessions:
                sessions.remove(session)
        events.append(event)
        sample["not_started_requests"] = profile.request_count - len(events) - len(pending)
        if clock() - last_progress < 0.1 and sample["completed_requests"] != profile.request_count:
            return
        last_progress = clock()
        store.write_json(store.group_path(config["group_id"]) / "current-sample.json", sample)
        store.update_status(
            config["group_id"],
            current={
                **current_identity,
                "case_id": case["case_id"],
                "repeat_index": repeat,
                "confirmed_count": sample["confirmed_count"],
                "completed_requests": sample["completed_requests"],
                "planned_requests": profile.request_count,
                "planned_count": profile.item_count,
            },
        )

    try:
        # Build is preparation, before the first actual TLS connection/cycle observation.
        with ThreadPoolExecutor(max_workers=profile.pool_size) as executor:
            creations = [executor.submit(session_factory, case["tls_profile"], store, experiment_gateway, binary=binary, cancelled=stopped, material=material) for _ in range(profile.pool_size)]
            try:
                for future in creations:
                    session = future.result()
                    sessions.append(session)
                    owned.append(session)
                    sample["initial_connections"] += 1
            except BaseException:
                for future in creations:
                    if future.done() and future.exception() is None and future.result() not in sessions:
                        sessions.append(future.result())
                raise
            index = 1
            while (index <= profile.request_count or pending) and not stopped():
                busy = {id(value[0]) for value in pending.values()}
                # Closed loop: refill each free connection immediately; never pipeline.
                for available in sessions:
                    if index > profile.request_count or stopped():
                        break
                    if id(available) in busy:
                        continue
                    packet = make_packet(cycle, payloads, index)
                    future = executor.submit(available.send, packet)
                    pending[future] = (available, packet)
                    index += 1
                if not pending:
                    break  # Every connection failed; do not reconnect or replay queries.
                done, _ = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
                for future in done:
                    observe(future)
            if stopped():
                for session in sessions:
                    session.close()
            for future in list(pending):
                observe(future)
        if cancelled():
            sample["status"] = "cancelled"
        elif sample["confirmed_count"] == profile.item_count and sample["completed_requests"] == profile.request_count:
            sample["status"] = "success"
            sample["error"] = None
        else:
            sample["status"] = "partial" if sample["confirmed_count"] else "failed"
            sample["error"] = sample["error"] or ContractError("RESULT_INCOMPLETE", "Transfer cycle did not confirm all planned items and requests").as_dict()
    except (ContractError, OSError, ValueError) as error:
        sample["error"] = (error if isinstance(error, ContractError) else ContractError("TLS_TRANSPORT_ERROR", str(error))).as_dict()
        sample["status"] = "cancelled" if cancelled() else "partial" if sample["confirmed_count"] else "failed"
    finally:
        for future in creations:
            if future.done() and future.exception() is None and future.result() not in owned:
                owned.append(future.result())
        for session in owned:
            sample["connection_evidence"].append({"connection_id": session.connection_id, "request_count": session.count})
            session.close()
        sample["initial_connections"] = len(owned)
        with store.lock("cycle-" + cycle["cycle_id"]):
            ledger = store.read_json(root / "ledger.json")
            ledger["closed"] = True
            store.write_json(root / "ledger.json", ledger)
        sample["online_elapsed_ms"] = (clock() - started) * 1000
        sample["online_elapsed_reason"] = None
        sample["unknown_count"] = profile.item_count - sample["confirmed_count"]
        sample["raw_payload_bytes"] = sample["confirmed_count"] * profile.item_bytes
        sample["not_started_requests"] = profile.request_count - sample["sent_requests"] - sample["skipped_requests"]
        sample["actual_request_rate"] = sample["sent_requests"] * 1000 / sample["online_elapsed_ms"] if sample["online_elapsed_ms"] else None
        sample["effective_request_rate"] = sample["completed_requests"] * 1000 / sample["online_elapsed_ms"] if sample["online_elapsed_ms"] else None
        store.write(root / "requests.jsonl", b"".join(canonical(event) + b"\n" for event in events))
        store.write_json(store.group_path(config["group_id"]) / "current-sample.json", sample)
    return sample


def run_case(
    store: Store, config: dict, case: dict, context: dict, payloads: tuple[bytes, ...], experiment_gateway: object, cancelled: Callable[[], bool], *, on_sample: Callable[[dict], None] | None = None
) -> list[dict]:
    from profiles.tls import benchmark_gateway

    binary = None if case["tls_profile"].get("tls_backend_id") == "openhitls" else client_binary(case["tls_profile"], store)
    material = benchmark_gateway.client_material(case["tls_profile_id"])
    from .qualification import record_pass

    samples = []
    qualified = False
    for repeat in range(1, config["draft"]["repetitions"] + 1):
        if cancelled():
            break
        sample = run_cycle(store, config, case, context, payloads, repeat, experiment_gateway, cancelled, binary=binary, material=material)
        if sample["status"] == "success" and not qualified:
            evidence = record_pass(store, config["draft"]["tls_backend_id"], case["tls_profile_id"], sample)
            sample["transfer_qualification"] = {"status": evidence["status"], "verified_at": evidence["verified_at"]}
            qualified = True
        store.append_sample(config["group_id"], sample)
        samples.append(sample)
        store.update_status(config["group_id"], current=None)
        if on_sample is not None:
            on_sample(sample)
        if sample["status"] == "cancelled":
            break
    return samples


def interrupted_cycle(store: Store, group_id: str, sample: dict) -> dict:
    """Recover durable receiver confirmations; never invent lost client/clock facts."""
    root = store.group_path(group_id) / "cases" / sample["case_id"] / "cycles" / str(sample["repeat_index"])
    context = store.read_json(root / "context.json", 256 * 1024)
    if context["cycle_id"] != sample["request_id"]:
        raise ContractError("RECOVERY_REQUIRED", "Interrupted cycle identity differs from its snapshot")
    profile = from_snapshot(context["workload_profile"])
    with store.lock("cycle-" + context["cycle_id"]):
        ledger = store.read_json(root / "ledger.json")
        ledger["closed"] = True
        store.write_json(root / "ledger.json", ledger)
    confirmed = ledger["confirmed_count"]
    if type(confirmed) is not int or not 0 <= confirmed <= profile.item_count:
        raise ContractError("RECOVERY_REQUIRED", "Interrupted confirmation ledger is invalid")
    sample.update(
        status="partial" if confirmed else "failed",
        confirmed_count=confirmed,
        unknown_count=profile.item_count - confirmed,
        completed_requests=None,
        sent_requests=None,
        not_started_requests=None,
        online_elapsed_ms=None,
        online_elapsed_reason="INTERRUPTED",
        request_counts_reason="INTERRUPTED_CLIENT_STATE_UNKNOWN",
        raw_payload_bytes=confirmed * profile.item_bytes,
        http_request_body_bytes=None,
        http_response_body_bytes=None,
        actual_request_rate=None,
        effective_request_rate=None,
        error=ContractError("RECOVERY_REQUIRED", "Worker interrupted; durable receiver confirmations retained; client request completion and elapsed time unknown").as_dict(),
    )
    return sample
