"""One sequential full-chain executor for all payload applications."""

from __future__ import annotations

import hashlib
import subprocess
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from native.platform_support import IS_MACOS
from profiles.tls.inspection import inspection
from tools.contracts.errors import ContractError

from . import results
from .cycle_protocol import close_cycle, make_packet, open_cycle, validate_ack
from .store import Store, now
from .types import BENCHMARK_VERSION, FIXED_POLICY, TERMINAL, Draft, digest, parse_draft
from .workloads import PROTOCOL_WORKLOAD

if TYPE_CHECKING:
    from .workloads import Workload

ORDINARY_TRANSPORT_ERRORS = frozenset({"TLS_TRANSPORT_ERROR", "TLS_HANDSHAKE_FAILED", "TLS_CERTIFICATE_ERROR", "HTTP_ERROR", "NETWORK_TIMEOUT"})
MAX_CONSECUTIVE_FAILURES = 10


def _trial_network(draft: Draft, case: dict, network: dict) -> bool:
    from profiles.tls.backends import reference

    if case["network_profile_id"] == "local" and not any(preset != "local" for preset in draft.network_profile_ids):
        return False
    reason = None
    if not IS_MACOS and draft.tls_backend_id != reference.BACKEND_ID:
        reason = "当前 Linux 隔离网络助手仅登记了 OpenSSL + OQS 的客户端和网关"
    elif not IS_MACOS and draft.workload is not None:
        reason = "当前 Linux 隔离网络助手没有持久传输客户端入口"
    elif not network.get("available") or network.get("helper_version") not in {"network-lab-3", "macos-dummynet-1"}:
        reason = "当前系统的隔离网络助手不可用或版本不匹配"
        if network.get("reason"):
            reason += f"（{network['reason']}）"
    elif not IS_MACOS and reference.prefix().parent.name == "tls-reference-native" and not network.get("tls_reference_native"):
        reason = "已安装的隔离网络助手尚未登记 OpenSSL 原生 NIST 运行时"
    if reason:
        if case["network_profile_id"] != "local":
            raise ContractError("PROFILE_UNVERIFIED", reason, "network_profile_ids")
        return False
    return True


def execute_group(group_id: str, stop_requested: Callable[[], bool], *, store: Store | None = None, process_observer: Callable | None = None, managed_gateway: bool = False) -> dict:
    """Called only by the single managed worker; never by a control HTTP request."""
    from profiles.tls.benchmark_gateway import resolve_profile
    from profiles.tls.reference_bindings import TRIAL_PROFILE

    from .transport import send_packet

    store = Store() if store is None else store
    root = store.group_path(group_id)
    config = store.read_json(root / "config.json")
    sampling_policy = config["draft"].get("sampling_policy")
    fixed = sampling_policy == "planned_cycles"
    status = store.read_json(root / "status.json")
    if status["status"] in TERMINAL:
        return results.summarize(config, store.samples(group_id))
    if status["status"] != "queued":
        raise ContractError("INVALID_STATE_TRANSITION", "Only queued groups may start; interrupted work is never replayed")
    store.update_status(group_id, status="running")
    samples = store.samples(group_id)

    def progress(phase: str, percent: int | None = None) -> None:
        completed = len(samples) if fixed else sum(sample["status"] == "success" for sample in samples)
        if percent is None:
            percent = min(99, 20 + int(80 * completed / config["planned_repeats"]))
        store.update_status(
            group_id,
            progress={
                "phase": phase,
                "percent": percent,
                "completed_repeats": completed,
                "total_repeats": config["planned_repeats"],
                "attempted_repeats": len(samples),
                "failed_attempts": sum(sample["status"] in {"failed", "timeout"} for sample in samples),
            },
        )

    def cancelled() -> bool:
        return stop_requested() or bool(store.read_json(root / "status.json")["cancel_requested"])

    final_status = "completed"
    fatal_error = None
    network_lease = None
    experiment_gateway = None

    def close_gateway() -> None:
        nonlocal experiment_gateway, network_lease
        lease = experiment_gateway or network_lease
        experiment_gateway = network_lease = None
        if lease is not None:
            try:
                lease.close()
            except Exception as error:
                with store.lock():
                    store.write_json(store.path("admission.json"), {"accepting": False})
                raise ContractError("RECOVERY_REQUIRED", "Network ownership cleanup requires inspection; admission closed") from error

    try:
        if config["draft"].get("spec_version") != BENCHMARK_VERSION or sampling_policy not in ("successful_repeats", "planned_cycles"):
            raise ContractError("SCHEMA_INVALID", "This benchmark specification is no longer executable")
        trial = any(TRIAL_PROFILE.fullmatch(case["tls_profile_id"]) for case in config["cases"])
        if fixed:
            from .workloads import parse

            if config.get("workload_profile") != parse(config["draft"]["workload"]).snapshot():
                raise ContractError("PROFILE_MISMATCH", "Frozen workload execution version changed; create a new experiment")
        if cancelled():
            raise ContractError("CANCELLED", "Experiment cancelled before preparation")
        target = config["draft"]["repetitions"]
        max_attempts = target + max(10, target)
        config["environment"]["retry_policy"] = {"target": "successful_tls_repeats", "max_consecutive_failures": MAX_CONSECUTIVE_FAILURES, "maximum_attempts_per_case": max_attempts}
        if fixed:
            config["environment"]["retry_policy"] = {"target": "planned_independent_transfer_cycles", "automatic_retry": False}
        store.write_json(root / "config.json", config)
        if trial:
            from profiles.tls import benchmark_gateway, reference_bindings
            from profiles.tls.backends import reference

            from .network import capability, create_lease, presets

            draft = parse_draft(config["draft"])
            can_shape = IS_MACOS or (not fixed and draft.tls_backend_id == reference.BACKEND_ID)
            trial_network = capability(restore_runtime=True) if can_shape and any(preset != "local" for preset in draft.network_profile_ids) else {}
            network_presets = {row["id"]: row for row in presets()}
        elif managed_gateway or config["environment"].get("validation") == "pending":
            from . import catalog

            def preparation(phase: str) -> None:
                if cancelled():
                    raise ContractError("CANCELLED", "Experiment preparation cancelled")
                progress(phase, {"algorithms": 3, "tls": 10, "network": 15}[phase])

            draft = parse_draft(config["draft"])
            if managed_gateway:
                from profiles.tls import benchmark_gateway
                from profiles.tls.backends import reference

                from .network import capability, create_lease

                tls_started = time.monotonic_ns()
                preparation("tls")
                backend_id = config["draft"].get("tls_backend_id")
                # The installed privileged helper pins its own allowed binaries.
                network = capability(restore_runtime=True) if IS_MACOS or backend_id in (None, reference.BACKEND_ID) else {"available": False}
                native_prefix = backend_id in (None, reference.BACKEND_ID) and reference.prefix().parent.name == "tls-reference-native"
                outdated_prefix = native_prefix and network["available"] and not network.get("tls_reference_native")
                namespaced = not fixed and network["available"] and network.get("helper_version") in {"network-lab-3", "macos-dummynet-1"} and not outdated_prefix
                if not namespaced and set(draft.network_profile_ids) != {"local"}:
                    if outdated_prefix:
                        raise ContractError("PROFILE_UNVERIFIED", "已安装的隔离网络助手尚未允许原生 NIST 前缀，请更新 network_lab 助手或选择本机网络")
                    reason = "请先更新隔离网络助手至 network-lab-3" if network["available"] else "隔离网络运行环境不可用"
                    raise ContractError("PROFILE_UNVERIFIED", reason)
                selected = {case["tls_profile_id"] for case in config["cases"]}
                rows = [row for row in benchmark_gateway.registry(backend_id) if row["id"] in selected]
                if {row["id"] for row in rows} != selected or not rows:
                    raise ContractError("PROFILE_MISMATCH", "Selected TLS binding changed after submission")
                for auth in sorted({row["tls_authentication_id"] for row in rows if row.get("reference")}):
                    preparation("tls")
                    benchmark_gateway.prepare_selected_authentication(auth, draft.tls_backend_id)
                experiment_gateway = create_lease(group_id, store, namespaced=namespaced, cancelled=cancelled)
                preparation_started = time.monotonic_ns()
                experiment_gateway.start()
                if namespaced:
                    experiment_gateway.apply("local")
                environment = {"topology": experiment_gateway.topology, "network_preparation_ms": (time.monotonic_ns() - preparation_started) / 1e6}
                store.write_json(root / "environment.json", environment)
                current = catalog.options(progress=preparation, draft=draft, profile_ids=selected, experiment_gateway=experiment_gateway)
                environment["tls_preparation_ms"] = (time.monotonic_ns() - tls_started) / 1e6
                config["environment"].update(environment)
                store.write_json(root / "environment.json", environment)
            else:
                current = catalog.options(progress=preparation, draft=draft, profile_ids={case["tls_profile_id"] for case in config["cases"]})
            config["environment"]["tls_preparation_failures"] = current.get("tls_preparation_failures", [])
            store.write_json(root / "config.json", config)
            resolved = catalog.expand(draft, current)
            if len(resolved) != len(config["cases"]):
                raise ContractError("PROFILE_MISMATCH", "Prepared cases differ from submitted selection")
            cases = []
            for planned, ready in zip(config["cases"], resolved):
                if any(planned[key] != ready[key] for key in ("key_establishment_id", "tls_authentication_id", "network_profile_id", "tls_profile_id")):
                    raise ContractError("PROFILE_MISMATCH", "Prepared algorithm selection changed")
                cases.append({**ready, "case_id": planned["case_id"], "ordinal": planned["ordinal"]})
            config["cases"] = cases
            config["environment"] = {
                **config["environment"],
                "validation": "verified",
                "topologies": sorted({case["network_profile"]["topology"] for case in cases}),
                "runtime_ids": sorted({case["tls_profile"]["runtime_id"] for case in cases}),
            }
            store.write_json(root / "config.json", config)
        progress("data", 18)
        payloads = store.dataset_items(config["owner_id"], config["dataset"]["dataset_id"], historical=True)
        from .workloads import from_snapshot

        workload = from_snapshot(config["workload_profile"]) if fixed else None
        if dataset_checksum(payloads, workload) != config["dataset"]["dataset_digest"]:
            raise ContractError("CONTENT_CONFLICT", "Immutable group dataset changed")
        topologies = {case["network_profile"]["topology"] for case in config["cases"]}
        if not trial and (len(topologies) != 1 or not topologies <= {"loopback-v1", "namespaces-v1", "dummynet-loopback-v1"}):
            raise ContractError("PROFILE_MISMATCH", "One registered topology is required for the complete group")
        if experiment_gateway is not None:
            network_lease = experiment_gateway if experiment_gateway.shaped else None
        elif topologies == {"namespaces-v1"}:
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
            progress("connection")
            setup_started = time.monotonic_ns()
            if trial:
                close_gateway()
                setup_started = time.monotonic_ns()
                stage = "tls_binding"
                try:
                    with inspection():
                        row = reference_bindings.trial_binding(case["tls_profile_id"])
                        for field in ("key_establishment_id", "tls_authentication_id"):
                            if row[field] != case[field]:
                                raise ContractError("PROFILE_MISMATCH", "当前算法目录与提交时的组合不一致", field)
                        stage = "network"
                        shaped = _trial_network(draft, case, trial_network)
                        stage = "certificate"
                        benchmark_gateway.prepare_selected_authentication(case["tls_authentication_id"], draft.tls_backend_id)
                        stage = "gateway"
                        experiment_gateway = create_lease(group_id, store, namespaced=shaped, cancelled=cancelled)
                        experiment_gateway.start(case["tls_profile_id"])
                        if shaped:
                            experiment_gateway.apply("local")
                            network_lease = experiment_gateway
                        stage = "handshake"
                        experiment_gateway.verify_profile(case["tls_profile_id"])
                        profile = resolve_profile(case["tls_profile_id"], group_id=group_id)
                        stage = "network"
                        network_observation = network_lease.apply(case["network_profile_id"]) if network_lease is not None else {"topology": experiment_gateway.topology}
                except (ContractError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    if cancelled():
                        raise ContractError("CANCELLED", "Experiment cancelled during preparation") from error
                    if isinstance(error, ContractError) and error.code in {"CANCELLED", "RECOVERY_REQUIRED"}:
                        raise
                    failure = error if isinstance(error, ContractError) else ContractError("PROFILE_UNVERIFIED", str(error))
                    case["error"] = {**failure.as_dict(), "stage": stage}
                    store.write_json(root / "config.json", config)
                    continue
                case["network_profile"] = {**network_presets[case["network_profile_id"]], "topology": experiment_gateway.topology}
                if fixed:
                    profile = {**profile, "connection_policy": config["workload_profile"]["connection_policy"]}
                case["tls_profile"] = profile
                store.write_json(root / "config.json", config)
            else:
                network_observation = network_lease.apply(case["network_profile_id"]) if network_lease is not None else {"topology": "loopback-v1"}
                profile = resolve_profile(case["tls_profile_id"], group_id=group_id) if managed_gateway else resolve_profile(case["tls_profile_id"])
            if fixed:
                profile = {**profile, "connection_policy": config["workload_profile"]["connection_policy"]}
            if profile != case["tls_profile"]:
                raise ContractError("PROFILE_MISMATCH", "TLS binding changed after admission")
            case_configuration = {
                "dataset_digest": config["dataset"]["dataset_digest"],
                "tls_profile": profile,
                "network_profile": case["network_profile"],
                "fixed_policy": {**FIXED_POLICY, "method": config["method"]},
            }
            if fixed:
                case_configuration["fixed_policy"] = config["workload_profile"]
                case_configuration["repetitions"] = target
            case_configuration["sampling_policy"] = sampling_policy
            context = {
                "group_id": group_id,
                "case_id": case["case_id"],
                "owner_id": config["owner_id"],
                "method": config["method"],
                "sampling_policy": sampling_policy,
                "dataset_digest": config["dataset"]["dataset_digest"],
                "config_digest": digest(case_configuration),
                "payload_digests": [hashlib.sha256(raw).hexdigest() for raw in payloads],
                "tls_profile_id": case["tls_profile_id"],
                "repetitions": config["draft"]["repetitions"],
                "repeat_index": 0,
                "request_id": None,
            }
            store.write_json(case_path / "context.json", context)
            if fixed:
                from .cycles import run_case

                def cycle_completed(sample: dict) -> None:
                    samples.append(sample)
                    progress("running")

                try:
                    run_case(store, config, case, context, payloads, experiment_gateway, cancelled, on_sample=cycle_completed)
                except (ContractError, OSError, subprocess.SubprocessError) as error:
                    if not trial or isinstance(error, ContractError) and error.code == "RECOVERY_REQUIRED":
                        raise
                    failure = error if isinstance(error, ContractError) else ContractError("TLS_TRANSPORT_ERROR", str(error))
                    case["error"] = {**failure.as_dict(), "stage": "transport"}
                    store.write_json(root / "config.json", config)
                progress("running")
                if cancelled():
                    final_status = "cancelled"
                    break
                continue
            setup_ms = (time.monotonic_ns() - setup_started) / 1e6
            store.write_json(case_path / "setup.json", {"case_id": case["case_id"], "case_setup_ms": setup_ms, "network": network_observation})
            successful = attempts = consecutive_failures = 0
            while successful < target:
                if cancelled():
                    final_status = "cancelled"
                    break
                attempts += 1
                repeat = attempts
                cycle_root, cycle = open_cycle(store, context, repeat, PROTOCOL_WORKLOAD)
                packet = make_packet(cycle, payloads, 1)
                request_id = packet["request_id"]
                sample = {
                    "group_id": group_id,
                    "case_id": case["case_id"],
                    "repeat_index": repeat,
                    "target_repeat_index": successful + 1,
                    "retry_index": consecutive_failures,
                    "request_id": request_id,
                    "dataset_digest": context["dataset_digest"],
                    "key_establishment_id": case["key_establishment_id"],
                    "tls_authentication_id": case["tls_authentication_id"],
                    "tls_profile_id": case["tls_profile_id"],
                    "network_profile_id": case["network_profile_id"],
                    "topology": case["network_profile"]["topology"],
                    "network_observation": network_observation,
                    "method": config["method"],
                    "sampling_policy": sampling_policy,
                    "planned_count": len(payloads),
                    "workload_profile": cycle["workload_profile"],
                    "workload_profile_id": PROTOCOL_WORKLOAD.id,
                    "planned_requests": 1,
                    "completed_requests": 0,
                    "not_started_requests": 1,
                    "sent_requests": 0,
                    "case_setup_ms": setup_ms,
                    "status": "failed",
                    "error": None,
                    "confirmed_count": 0,
                    "unknown_count": 100,
                    "online_elapsed_ms": None,
                    "online_elapsed_reason": "NOT_MEASURED",
                    "curl": None,
                    "tls_evidence": None,
                    "started_at": now(),
                }
                store.write_json(root / "current-sample.json", sample)
                started = time.monotonic_ns()
                store.update_status(
                    group_id, current={"case_id": case["case_id"], "repeat_index": repeat, "request_id": request_id, "started_monotonic_ns": str(started)}, started_repeats=len(samples) + 1
                )

                def round_cancelled() -> bool:
                    return cancelled() or time.monotonic_ns() - started >= 150_000_000_000

                try:
                    progress("transport")
                    kwargs = {"experiment_gateway": experiment_gateway} if experiment_gateway is not None else {}
                    sample.update(sent_requests=1, not_started_requests=0)
                    observation = send_packet(packet, profile, cancellation_check=round_cancelled, process_observer=process_observer, network_lease=network_lease, **kwargs)
                    sample.update(curl=observation["curl"], tls_evidence=observation["tls_evidence"], tls_crypto_cpu=observation.get("tls_crypto_cpu"))
                    transport_stats = (sample["curl"] or {}).get("raw") or {}
                    sample.update(http_request_body_bytes=transport_stats.get("size_upload"), http_response_body_bytes=transport_stats.get("size_download"))
                    if observation["error"]:
                        error = observation["error"]
                        raise ContractError(error["error_code"], error["message"])
                    confirmation = validate_ack(packet, observation["response"])
                    sample.update(confirmed_count=confirmation["confirmed_count"], unknown_count=0, completed_requests=1, raw_payload_bytes=sum(map(len, payloads)))
                    if round_cancelled():
                        raise ContractError("CANCELLED", "Repeat was cancelled or exceeded its deadline")
                    sample["status"] = "success"
                except ContractError as error:
                    sample["error"] = error.as_dict()
                    if error.code == "CANCELLED" and cancelled():
                        sample["status"], final_status = "cancelled", "cancelled"
                    elif error.code == "NETWORK_TIMEOUT" or error.code == "CANCELLED" and round_cancelled():
                        sample["status"] = "timeout"
                        sample["error"] = ContractError("NETWORK_TIMEOUT", "本次 TLS 调用超时，将使用新连接重试").as_dict()
                    elif error.code not in ORDINARY_TRANSPORT_ERRORS:
                        if trial and error.code != "RECOVERY_REQUIRED":
                            case["error"] = {**error.as_dict(), "stage": "transport"}
                        else:
                            fatal_error, final_status = error.as_dict(), "failed"
                except Exception:
                    fatal_error = {"error_code": "INTERNAL_ERROR", "message": "Unexpected benchmark execution failure", "field": None}
                    sample["error"], final_status = fatal_error, "failed"
                finally:
                    close_cycle(store, cycle_root, cycle)
                    sample["online_elapsed_ms"] = (time.monotonic_ns() - started) / 1e6
                    sample["online_elapsed_reason"] = None
                    store.append_sample(group_id, sample)
                    samples.append(sample)
                    if sample["status"] == "success":
                        successful += 1
                        consecutive_failures = 0
                    else:
                        consecutive_failures += 1
                    progress("running")
                    store.update_status(group_id, current=None, started_repeats=len(samples))
                if final_status in {"failed", "cancelled"}:
                    break
                if case.get("error"):
                    break
                if successful < target and (consecutive_failures >= MAX_CONSECUTIVE_FAILURES or attempts >= max_attempts):
                    failure = ContractError("TLS_RETRY_LIMIT", f"TLS 重试已停止：本组合成功 {successful}/{target} 次，实际尝试 {attempts} 次；失败尝试已保留在详细数据中").as_dict()
                    if trial:
                        case["error"] = {**failure, "stage": "transport"}
                    else:
                        fatal_error, final_status = failure, "failed"
                    break
                if sample["status"] != "success":
                    progress("retrying")
                    time.sleep(0.2)
            if final_status in {"failed", "cancelled"}:
                break
            if case.get("error"):
                store.write_json(root / "config.json", config)
        case_errors = [case["error"] for case in config["cases"] if case.get("error")]
        if trial:
            ready = [case for case in config["cases"] if "probe" in case["tls_profile"]]
            config["environment"].update(
                validation="verified" if len(ready) == len(config["cases"]) else "partial" if ready else "failed",
                topologies=sorted({case["network_profile"]["topology"] for case in ready}),
                runtime_ids=sorted({case["tls_profile"]["runtime_id"] for case in ready}),
            )
            store.write_json(root / "config.json", config)
        if final_status == "completed":
            if case_errors and len(case_errors) == len(config["cases"]) and not samples:
                final_status, fatal_error = "failed", {key: value for key, value in case_errors[0].items() if key != "stage"}
            elif case_errors or any(sample["status"] != "success" for sample in samples):
                final_status = "completed_with_failures"
    except ContractError as error:
        final_status = "cancelled" if error.code == "CANCELLED" and cancelled() else "failed"
        fatal_error = error.as_dict()
    except Exception:
        final_status = "failed"
        fatal_error = {"error_code": "INTERNAL_ERROR", "message": "Benchmark case preparation failed", "field": None}
    finally:
        try:
            close_gateway()
        except ContractError as error:
            store.update_status(group_id, status="failed", error=error.as_dict())
            raise
    summary = results.summarize(config, samples)
    store.write_json(root / "summary.json", summary)
    final_percent = 100 if final_status in {"completed", "completed_with_failures"} else store.read_json(root / "status.json").get("progress", {}).get("percent", 0)
    store.update_status(
        group_id,
        status=final_status,
        error=fatal_error,
        current=None,
        progress={
            "phase": final_status,
            "percent": final_percent,
            "completed_repeats": len(samples) if fixed else sum(sample["status"] == "success" for sample in samples),
            "total_repeats": config["planned_repeats"],
            "attempted_repeats": len(samples),
            "failed_attempts": sum(sample["status"] in {"failed", "timeout"} for sample in samples),
        },
    )
    return summary


def dataset_checksum(payloads: tuple[bytes, ...], workload: Workload | None = None) -> str:
    from .dataset import content_digest

    return content_digest(payloads, workload)
