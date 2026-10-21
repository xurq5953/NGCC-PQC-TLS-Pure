"""One sequential full-chain executor for all payload applications."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Callable
from uuid import uuid4

from tools.contracts.errors import ContractError

from . import encoding, results
from .native import NativeAdapter
from .receiver import validate_ack
from .store import Store, now
from .types import FIXED_POLICY, TERMINAL, digest

ORDINARY_TRANSPORT_ERRORS = frozenset({"TLS_TRANSPORT_ERROR", "HTTP_ERROR", "NETWORK_TIMEOUT"})


def execute_group(group_id: str, stop_requested: Callable[[], bool], *, store: Store | None = None, process_observer: Callable | None = None) -> dict:
    """Called only by the single managed worker; never by a control HTTP request."""
    from profiles.tls.benchmark_gateway import resolve_profile

    from .transport import send_packet

    store = Store() if store is None else store
    root = store.group_path(group_id)
    config = store.read_json(root / "config.json")
    status = store.read_json(root / "status.json")
    if status["status"] in TERMINAL:
        return results.summarize(config, store.samples(group_id))
    if status["status"] != "queued":
        raise ContractError("INVALID_STATE_TRANSITION", "Only queued groups may start; interrupted work is never replayed")
    store.update_status(group_id, status="running")
    samples = store.samples(group_id)

    def cancelled() -> bool:
        return stop_requested() or bool(store.read_json(root / "status.json")["cancel_requested"])

    final_status = "completed"
    fatal_error = None
    network_lease = None
    try:
        payloads = store.dataset_items(config["owner_id"], config["dataset"]["dataset_id"], historical=True)
        if dataset_checksum(payloads) != config["dataset"]["dataset_digest"]:
            raise ContractError("CONTENT_CONFLICT", "Immutable group dataset changed")
        topologies = {case["network_profile"]["topology"] for case in config["cases"]}
        if len(topologies) != 1 or not topologies <= {"loopback-v1", "namespaces-v1"}:
            raise ContractError("PROFILE_MISMATCH", "One registered topology is required for the complete group")
        if topologies == {"namespaces-v1"}:
            from .network import NamespaceLease

            preparation_started = time.monotonic_ns()
            network_lease = NamespaceLease(group_id, store)
            network_lease.start()
            store.write_json(root / "environment.json", {"topology": "namespaces-v1", "network_preparation_ms": (time.monotonic_ns() - preparation_started) / 1e6})
        for case in config["cases"]:
            if cancelled():
                final_status = "cancelled"
                break
            case_path = root / "cases" / case["case_id"]
            network_observation = network_lease.apply(case["network_profile_id"]) if network_lease is not None else {"topology": "loopback-v1"}
            setup_started = time.monotonic_ns()
            profile = resolve_profile(case["tls_profile_id"])
            if profile != case["tls_profile"]:
                raise ContractError("PROFILE_MISMATCH", "TLS binding changed after admission")
            adapter = NativeAdapter(case["signature"], store, case_path, cancellation_check=cancelled, process_observer=process_observer)
            expected_capability = case["capability"]
            if any(adapter.capability.get(key) != expected_capability.get(key) for key in ("binary_sha256", "build_id", "actual_implementation")):
                raise ContractError("SOURCE_UNVERIFIED", "Native implementation changed after admission")
            adapter.keygen()
            case_configuration = {
                "dataset_digest": config["dataset"]["dataset_digest"],
                "signature": case["signature"],
                "tls_profile": profile,
                "network_profile": case["network_profile"],
                "fixed_policy": FIXED_POLICY,
            }
            context = {
                "group_id": group_id,
                "case_id": case["case_id"],
                "owner_id": config["owner_id"],
                "dataset_digest": config["dataset"]["dataset_digest"],
                "config_digest": digest(case_configuration),
                "signature": case["signature"],
                "public_key_ref": "public-key",
                "public_key_format": adapter.manifest["key_format"]["public_key"],
                "payload_digests": [hashlib.sha256(raw).hexdigest() for raw in payloads],
                "tls_profile_id": case["tls_profile_id"],
                "repetitions": config["draft"]["repetitions"],
                "repeat_index": 0,
                "request_id": None,
            }
            store.write_json(case_path / "context.json", context)
            setup_ms = (time.monotonic_ns() - setup_started) / 1e6
            store.write_json(case_path / "setup.json", {"case_id": case["case_id"], "case_setup_ms": setup_ms, "capability": adapter.capability, "network": network_observation})
            for repeat in range(1, config["draft"]["repetitions"] + 1):
                if cancelled():
                    final_status = "cancelled"
                    break
                request_id = str(uuid4())
                envelopes = [encoding.encode(group_id, case["case_id"], repeat, index, context["dataset_digest"], context["config_digest"], raw) for index, raw in enumerate(payloads, 1)]
                context.update(repeat_index=repeat, request_id=request_id)
                store.write_json(case_path / "context.json", context)
                sample = {
                    "group_id": group_id,
                    "case_id": case["case_id"],
                    "repeat_index": repeat,
                    "request_id": request_id,
                    "dataset_digest": context["dataset_digest"],
                    "signature": case["signature"],
                    "key_establishment_id": case["key_establishment_id"],
                    "tls_authentication_id": case["tls_authentication_id"],
                    "tls_profile_id": case["tls_profile_id"],
                    "network_profile_id": case["network_profile_id"],
                    "topology": case["network_profile"]["topology"],
                    "network_observation": network_observation,
                    "method": "fullchain-curl-v1",
                    "case_setup_ms": setup_ms,
                    "status": "failed",
                    "error": None,
                    "verified_count": 0,
                    "confirmed_count": 0,
                    "unknown_count": 100,
                    "online_elapsed_ms": None,
                    "online_elapsed_reason": "NOT_MEASURED",
                    "sign_compute_ns": None,
                    "sign_compute_reason": "NOT_MEASURED",
                    "verify_compute_ns": None,
                    "verify_compute_reason": "NOT_MEASURED",
                    "curl": None,
                    "tls_evidence": None,
                    "signature_lengths": [],
                    "started_at": now(),
                }
                store.write_json(root / "current-sample.json", sample)
                started = time.monotonic_ns()
                store.update_status(
                    group_id, current={"case_id": case["case_id"], "repeat_index": repeat, "request_id": request_id, "started_monotonic_ns": str(started)}, started_repeats=len(samples) + 1
                )

                def round_cancelled() -> bool:
                    return cancelled() or time.monotonic_ns() - started >= 150_000_000_000

                adapter.cancellation_check = round_cancelled
                try:
                    signatures, timing, reason = adapter.sign(envelopes)
                    sample.update(sign_compute_ns=timing, sign_compute_reason=reason, signature_lengths=[len(value) for value in signatures])
                    packet = {
                        "group_id": group_id,
                        "case_id": case["case_id"],
                        "repeat_index": repeat,
                        "request_id": request_id,
                        "records": [
                            {"item_index": index, "payload_b64": base64.b64encode(payload).decode("ascii"), "signature_b64": base64.b64encode(signature).decode("ascii")}
                            for index, (payload, signature) in enumerate(zip(envelopes, signatures), 1)
                        ],
                    }
                    observation = send_packet(packet, profile, cancellation_check=round_cancelled, process_observer=process_observer, network_lease=network_lease)
                    sample.update(curl=observation["curl"], tls_evidence=observation["tls_evidence"])
                    if observation["error"]:
                        error = observation["error"]
                        raise ContractError(error["error_code"], error["message"])
                    confirmation = validate_ack(packet, observation["response"])
                    sample.update({key: value for key, value in confirmation.items() if key != "success"})
                    if not confirmation["success"]:
                        raise ContractError("SIGNATURE_INVALID", "Receiver did not confirm all 100 verified messages")
                    if round_cancelled():
                        raise ContractError("CANCELLED", "Repeat was cancelled or exceeded its deadline")
                    sample["status"] = "success"
                except ContractError as error:
                    sample["error"] = error.as_dict()
                    if error.code == "CANCELLED" and cancelled():
                        sample["status"], final_status = "cancelled", "cancelled"
                    elif error.code == "NETWORK_TIMEOUT" or error.code == "CANCELLED" and round_cancelled():
                        sample["status"] = "timeout"
                    elif error.code not in ORDINARY_TRANSPORT_ERRORS:
                        fatal_error, final_status = error.as_dict(), "failed"
                except Exception:
                    fatal_error = {"error_code": "INTERNAL_ERROR", "message": "Unexpected benchmark execution failure", "field": None}
                    sample["error"], final_status = fatal_error, "failed"
                finally:
                    sample["online_elapsed_ms"] = (time.monotonic_ns() - started) / 1e6
                    sample["online_elapsed_reason"] = None
                    store.append_sample(group_id, sample)
                    samples.append(sample)
                    store.update_status(group_id, current=None, started_repeats=len(samples))
                if final_status in {"failed", "cancelled"}:
                    break
            if final_status in {"failed", "cancelled"}:
                break
        if final_status == "completed" and any(sample["status"] != "success" for sample in samples):
            final_status = "completed_with_failures"
    except ContractError as error:
        final_status = "cancelled" if error.code == "CANCELLED" and cancelled() else "failed"
        fatal_error = error.as_dict()
    except Exception:
        final_status = "failed"
        fatal_error = {"error_code": "INTERNAL_ERROR", "message": "Benchmark case preparation failed", "field": None}
    finally:
        if network_lease is not None:
            try:
                network_lease.close()
            except Exception:
                with store.lock():
                    store.write_json(store.path("admission.json"), {"accepting": False})
                store.update_status(group_id, status="failed", error={"error_code": "RECOVERY_REQUIRED", "message": "Network ownership cleanup requires inspection; admission closed", "field": None})
                raise
    summary = results.summarize(config, samples)
    store.write_json(root / "summary.json", summary)
    store.update_status(group_id, status=final_status, error=fatal_error, current=None)
    return summary


def dataset_checksum(payloads: tuple[bytes, ...]) -> str:
    from .dataset import content_digest

    return content_digest(payloads)
