"""Registered fresh curl requests using the existing shared process controls."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Callable
from typing import Any

from native.core.process_control import stop_group, wait_process
from profiles.tls.backends import openhitls
from profiles.tls.inspection import inspection
from tools.contracts.boundary import normalize_control
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError
from tools.transport.curl import (
    _cleanup_call_dir,
    _create_private_output,
    _curl_deadline_clock,
    _new_call_dir,
    _open_private_output,
    _parse_response_headers,
    _read_private_output,
    _TransportParseError,
    parse_curl_stats,
)

from .crypto_cpu import read_cpu, unavailable
from .stage_trace import read_operations
from .store import Store
from .types import canonical

STAT_FIELDS = ("http_code", "http_version", "time_namelookup", "time_connect", "time_appconnect", "time_starttransfer", "time_total", "size_upload", "size_download", "num_connects")
WRITE_OUT = "{" + ",".join(f'"{name}":"%{{{name}}}"' for name in STAT_FIELDS) + "}\n"


def timing_observations(stats: dict | None) -> dict:
    values = {key: None for key in ("tcp_connect_observed_ms", "tls_phase_observed_ms", "post_tls_exchange_ms", "request_total_ms")}
    reasons = {key: "TRANSPORT_TIMING_UNAVAILABLE" for key in values}
    if stats is not None:
        connect, appconnect, total, lookup = (stats[key] for key in ("time_connect", "time_appconnect", "time_total", "time_namelookup"))
        if stats["num_connects"] == 1 and connect > 0 and connect >= lookup:
            values["tcp_connect_observed_ms"] = (connect - lookup) * 1000
        if stats["num_connects"] == 1 and appconnect > 0 and connect > 0 and appconnect >= connect:
            values["tls_phase_observed_ms"] = (appconnect - connect) * 1000
            if total >= appconnect:
                values["post_tls_exchange_ms"] = (total - appconnect) * 1000
        if total > 0:
            values["request_total_ms"] = total * 1000
        reasons = {key: None if value is not None else "PHASE_NOT_COMPLETED_OR_INVALID_ORDER" for key, value in values.items()}
    return {**values, "timing_reasons": reasons}


@inspection()
def send_packet(
    packet: dict, registered_profile: dict, *, cancellation_check: Callable[[], bool] | None = None, process_observer: Callable | None = None, network_lease: Any = None, experiment_gateway: Any = None
) -> dict[str, Any]:
    from profiles.tls import benchmark_gateway as gateway

    profile = gateway.resolve_profile(registered_profile["id"], group_id=packet["group_id"]) if experiment_gateway is not None else gateway.resolve_profile(registered_profile["id"])
    if profile != registered_profile:
        raise ContractError("PROFILE_MISMATCH", "Registered TLS binding changed")
    binary, ca, client_headers = gateway.client_material(profile["id"])
    store = Store()
    store.directory(store.root)
    call_dir = _new_call_dir(store.root)
    process = None
    stats, response, evidence, error = None, None, None, None
    exit_code = None
    operations = None
    crypto_cpu = unavailable(
        packet,
        profile,
        "namespace_boundary_not_instrumented" if network_lease is not None else "backend_not_instrumented" if profile.get("tls_backend_id") == openhitls.BACKEND_ID else "not_instrumented",
    )
    client_kind = "openhitls" if profile.get("tls_backend_id") == openhitls.BACKEND_ID else "curl"
    try:
        raw_packet = canonical(packet)
        _create_private_output(call_dir / "request.snapshot", call_dir, contents=raw_packet)
        for name in ("body.bin", "response.headers", "curl.stats", "curl.stderr"):
            _create_private_output(call_dir / name, call_dir)
        if client_kind == "openhitls":
            if experiment_gateway is None or network_lease is not None:
                raise ContractError("PROFILE_UNVERIFIED", "openHiTLS 需要本机实验网关")
            from native.tls_hitls.transport import request_command

            argv = request_command(
                experiment_gateway.root / gateway.config_name(openhitls.BACKEND_ID),
                profile["id"],
                ca,
                client_headers,
                call_dir / "request.snapshot",
                call_dir / "body.bin",
                call_dir / "response.headers",
            )
        else:
            argv = [
                str(binary),
                "--disable",
                "--silent",
                "--show-error",
                "--proto",
                "=https",
                "--http1.1",
                "--tlsv1.3",
                "--tls-max",
                "1.3",
                "--no-sessionid",
                "--curves",
                profile["expected_group"],
                "--tls13-ciphers",
                profile.get("cipher", "TLS_AES_128_GCM_SHA256"),
                "--resolve",
                f"localhost:{profile['port']}:" + ("10.231.0.6" if network_lease is not None else "127.0.0.1"),
                "--cacert",
                str(ca),
                "--noproxy",
                "*",
                "--proxy",
                "",
                "--max-redirs",
                "0",
                "--connect-timeout",
                "10",
                "--max-time",
                "120",
                "--max-filesize",
                "16777216",
                "--header",
                "Content-Type: application/json",
                "--header",
                "Expect:",
                "--header",
                "@" + str(client_headers),
                "--data-binary",
                "@" + str(call_dir / "request.snapshot"),
                "--output",
                str(call_dir / "body.bin"),
                "--dump-header",
                str(call_dir / "response.headers"),
                "--write-out",
                WRITE_OUT,
                f"https://localhost:{profile['port']}/api/pqc/v1/bench-receiver/packets",
            ]
        if process_observer is not None:
            process_observer({"kind": client_kind, "phase": "prepared", "workspace": str(call_dir), "command_sha256": hashlib.sha256(b"\0".join(os.fsencode(arg) for arg in argv) + b"\0").hexdigest()})
        with _open_private_output(call_dir / "curl.stats", call_dir) as output, _open_private_output(call_dir / "curl.stderr", call_dir) as stderr:
            if network_lease is not None:
                store.write_json(call_dir / "namespace-command.json", {"profile_id": profile["id"], "argv": argv})
            command = network_lease.curl_command(call_dir.name, profile["id"]) if network_lease is not None else argv
            env = gateway.process_environment(profile["id"])
            if experiment_gateway is not None and network_lease is None and (experiment_gateway.root / "stage-timing.so").is_file():
                env["LD_PRELOAD"] = str(experiment_gateway.root / "stage-timing.so")
            process = subprocess.Popen(command, cwd=gateway.ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=stderr, start_new_session=True, umask=0o077)
            try:
                if network_lease is not None:
                    from .network import wait_client_ready

                    wait_client_ready(process, argv)
                exit_code = wait_process(process, 125, kind=client_kind, cancellation_check=cancellation_check, process_observer=process_observer, deadline_clock=_curl_deadline_clock)
            except subprocess.TimeoutExpired:
                exit_code = process.returncode
                error = ContractError("NETWORK_TIMEOUT", "Registered TLS request exceeded its deadline").as_dict()
            except ContractError as failure:
                exit_code = process.returncode
                error = failure.as_dict()
        try:
            stats = parse_curl_stats(_read_private_output(call_dir / "curl.stats", call_dir, 4096), include_lookup=True)
        except _TransportParseError:
            if not error:
                error = ContractError("RESULT_INCOMPLETE", "curl did not return valid bounded timing data").as_dict()
        if exit_code and (not error or error["error_code"] == "RESULT_INCOMPLETE"):
            code = (
                "NETWORK_TIMEOUT"
                if exit_code == 28
                else "TLS_CERTIFICATE_ERROR"
                if exit_code in {51, 58, 60, 77, 82, 83, 90, 91}
                else "TLS_HANDSHAKE_FAILED"
                if exit_code == 35
                else "TLS_TRANSPORT_ERROR"
            )
            error = ContractError(code, "Registered TLS request failed").as_dict()
        if not error:
            status, request_id, _headers = _parse_response_headers(_read_private_output(call_dir / "response.headers", call_dir, 1024 * 1024))
            body = load_json(_read_private_output(call_dir / "body.bin", call_dir, 16 * 1024 * 1024))
            if isinstance(body, dict) and body.get("code") == "4400":
                failure = body.get("data")
                code = failure.get("errorCode") if isinstance(failure, dict) else None
                allowed = {"UNAUTHORIZED", "PROFILE_MISMATCH", "RUN_CONTEXT_MISMATCH", "SIGNATURE_INVALID", "NATIVE_FAILURE", "NATIVE_UNAVAILABLE", "RESULT_INCOMPLETE", "INVALID_STATE_TRANSITION"}
                raise ContractError(code if code in allowed else "RESULT_INCOMPLETE", "Trusted benchmark receiver rejected the packet")
            evidence = gateway.read_access_event(request_id, packet, profile, group_id=packet["group_id"] if network_lease is not None or experiment_gateway is not None else None)
            if stats is None or stats["http_code"] != str(status) or stats["num_connects"] != 1 or stats["http_version"] != "1.1":
                raise ContractError("PROFILE_MISMATCH", "HTTP client connection facts differ from the trusted gateway")
            if status in {401, 403}:
                raise ContractError("UNAUTHORIZED", "Benchmark receiver authentication was refused")
            if 300 <= status < 500:
                raise ContractError("PROFILE_MISMATCH", "Registered receiver returned an unexpected route or redirect")
            if status >= 500:
                raise ContractError("HTTP_ERROR", "Registered receiver did not complete the request")
            response = normalize_control(status, body)
            if experiment_gateway is not None:
                try:
                    operations = read_operations(_read_private_output(call_dir / "curl.stderr", call_dir, 65536), experiment_gateway.root / "error.log")
                    if network_lease is None and profile.get("tls_backend_id") != openhitls.BACKEND_ID:
                        crypto_cpu = read_cpu(_read_private_output(call_dir / "curl.stderr", call_dir, 65536), experiment_gateway.root / "error.log", packet, profile)
                except (OSError, ContractError):
                    # A rotated/oversized diagnostic must not invalidate a confirmed request.
                    operations = None
    except _TransportParseError:
        error = ContractError("RESULT_INCOMPLETE", "TLS response headers are invalid or incomplete").as_dict()
    except ContractError as failure:
        error = failure.as_dict()
    finally:
        if process is not None and process.returncode is None:
            stop_group(process, kind=client_kind, process_observer=process_observer)
        (call_dir / "namespace-command.json").unlink(missing_ok=True)
        _cleanup_call_dir(call_dir, store.root)
    return {
        "response": response,
        "error": error,
        "tls_evidence": evidence,
        "tls_crypto_cpu": crypto_cpu,
        "curl": {"client": client_kind, "raw": stats, "exit_code": exit_code, "operations_ns": operations, **timing_observations(stats)},
    }
