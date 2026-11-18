"""Read-only group export; every CSV row is a real started repeat."""

from __future__ import annotations

import csv
import io

from tools.contracts.errors import ContractError

from .crypto_cpu import ALL_FIELDS as CPU_FIELDS
from .crypto_cpu import verified_value
from .results import summarize
from .stage_trace import OPERATIONS
from .types import TLS_METHODS, canonical

COLUMNS = (
    "group_id",
    "case_id",
    "repeat_index",
    "target_repeat_index",
    "retry_index",
    "request_id",
    "dataset_digest",
    "algorithm_id",
    "parameter_set_id",
    "implementation_id",
    "key_establishment_id",
    "tls_authentication_id",
    "tls_profile_id",
    "network_profile_id",
    "topology",
    "method",
    "status",
    "error_code",
    "verified_count",
    "confirmed_count",
    "unknown_count",
    "online_elapsed_ms",
    "online_elapsed_reason",
    "sign_compute_ns",
    "sign_compute_reason",
    "verify_compute_ns",
    "verify_compute_reason",
    "tcp_connect_observed_ms",
    "tcp_connect_observed_ms_reason",
    "tls_phase_observed_ms",
    "tls_phase_observed_ms_reason",
    "post_tls_exchange_ms",
    "post_tls_exchange_ms_reason",
    "request_total_ms",
    "request_total_ms_reason",
    "time_namelookup_s",
    "time_connect_s",
    "time_appconnect_s",
    "time_starttransfer_s",
    "time_total_s",
    "http_request_body_bytes",
    "http_response_body_bytes",
    "curl_num_connects",
    "curl_exit_code",
    "actual_tls_group",
    "tls_protocol",
    "tls_cipher",
    "peer_certificate_verified",
    "peer_hostname_verified",
    "observed_certificate_verify_scheme",
    "observed_certificate_verify_reason",
    "configured_authentication_id",
    "leaf_public_key_algorithm",
    "ca_public_key_algorithm",
    "issuer_signature_algorithm",
    "leaf_certificate_der_sha256",
    "leaf_certificate_der_bytes",
    "sent_chain_der_bytes",
    "sent_chain_certificates",
    "probe_certificate_verify_scheme",
    "signature_lengths_bytes",
)


def export(config: dict, samples: list[dict], representation: str) -> dict:
    filename = "benchmark-" + config["group_id"]
    if representation == "json":
        return {"filename": filename + ".json", "content_type": "application/json", "content": canonical({"config": config, "summary": summarize(config, samples), "samples": samples}).decode("utf-8")}
    if representation != "csv":
        raise ContractError("UNKNOWN_FIELD", "Unsupported read-only export representation")
    if config.get("draft", {}).get("spec_version") == "bench-5":
        target = io.StringIO(newline="")
        columns = (
            "group_id",
            "case_id",
            "repeat_index",
            "dataset_digest",
            "workload_profile_id",
            "key_establishment_id",
            "tls_authentication_id",
            "tls_profile_id",
            "network_profile_id",
            "status",
            "planned_count",
            "confirmed_count",
            "unknown_count",
            "planned_requests",
            "sent_requests",
            "completed_requests",
            "failed_requests",
            "timeout_requests",
            "skipped_requests",
            "not_started_requests",
            "initial_connections",
            "reconnections",
            "raw_payload_bytes",
            "http_request_body_bytes",
            "http_response_body_bytes",
            "item_bytes",
            "items_per_request",
            "request_count",
            "connection_policy",
            "pool_size",
            "dataset_seed",
            "online_elapsed_ms",
            "actual_request_rate",
            "effective_request_rate",
            "error_code",
            *CPU_FIELDS,
        )
        writer = csv.DictWriter(target, fieldnames=columns, extrasaction="ignore", lineterminator="\r\n")
        writer.writeheader()
        for sample in samples:
            row = {
                **config["workload_profile"],
                **sample,
                "dataset_seed": config["dataset"].get("seed"),
                "error_code": (sample.get("error") or {}).get("error_code"),
            }
            row.update({field: verified_value(sample, field) for field in CPU_FIELDS})
            writer.writerow(row)
        return {"filename": filename + ".csv", "content_type": "text/csv;charset=utf-8", "content": target.getvalue()}
    target = io.StringIO(newline="")
    legacy_fields = {
        "algorithm_id",
        "parameter_set_id",
        "implementation_id",
        "verified_count",
        "sign_compute_ns",
        "sign_compute_reason",
        "verify_compute_ns",
        "verify_compute_reason",
        "signature_lengths_bytes",
    }
    columns = [name for name in COLUMNS if config.get("method") not in TLS_METHODS or name not in legacy_fields]
    if config.get("method") in TLS_METHODS:
        columns.extend(f"tls_{op}_ns" for op in OPERATIONS)
        columns.extend(["tls_cpu_source", "tls_cpu_clock", "tls_cpu_scope", "tls_cpu_kem_scope", "tls_cpu_trace_status", "tls_cpu_handshake_trace_id"])
        for field in CPU_FIELDS:
            columns.extend([field, field + "_reason"])
    client_columns = {"curl_num_connects": "http_num_connects", "curl_exit_code": "http_exit_code"} if config.get("method") == "tls-openhitls-v1" else {}
    columns = [client_columns.get(name, name) for name in columns]
    writer = csv.DictWriter(target, fieldnames=columns, extrasaction="ignore", lineterminator="\r\n")
    writer.writeheader()
    for sample in samples:
        curl = sample.get("curl") or {}
        raw = curl.get("raw") or {}
        tls = sample.get("tls_evidence") or {}
        case = next((case for case in config.get("cases", []) if case["case_id"] == sample["case_id"]), {})
        profile = case.get("tls_profile", {})
        certificate = profile.get("certificate", {})
        row = {**sample, **sample.get("signature", {}), "error_code": (sample.get("error") or {}).get("error_code")}
        cpu = sample.get("tls_crypto_cpu") or {}
        for field in ("source", "clock", "scope", "kem_scope", "trace_status", "handshake_trace_id"):
            row["tls_cpu_" + field] = cpu.get(field)
        for field in CPU_FIELDS:
            row[field] = verified_value(sample, field)
            row[field + "_reason"] = None if row[field] is not None else cpu.get("missing_reasons", {}).get(field, "historical_not_collected" if not cpu else "no_verified_successful_samples")
        for op, value in (curl.get("operations_ns") or {}).items():
            row[f"tls_{op}_ns"] = value
        for name in ("tcp_connect_observed_ms", "tls_phase_observed_ms", "post_tls_exchange_ms", "request_total_ms"):
            row[name] = curl.get(name)
            row[name + "_reason"] = curl.get("timing_reasons", {}).get(name, "NOT_MEASURED")
        for name in ("time_namelookup", "time_connect", "time_appconnect", "time_starttransfer", "time_total"):
            row[name + "_s"] = raw.get(name)
        row.update(
            http_request_body_bytes=raw.get("size_upload"),
            http_response_body_bytes=raw.get("size_download"),
            curl_num_connects=raw.get("num_connects"),
            curl_exit_code=curl.get("exit_code"),
            actual_tls_group=tls.get("actual_group"),
            tls_protocol=tls.get("protocol"),
            tls_cipher=tls.get("cipher"),
            peer_certificate_verified=tls.get("client_peer_verified"),
            peer_hostname_verified=tls.get("client_hostname_verified"),
            observed_certificate_verify_scheme=tls.get("observed_certificate_verify_scheme"),
            observed_certificate_verify_reason=tls.get("observed_certificate_verify_reason", "not_exposed_by_transport"),
            configured_authentication_id=profile.get("configured_authentication_id", sample.get("tls_authentication_id")),
            leaf_public_key_algorithm=certificate.get("public_key_type"),
            ca_public_key_algorithm=certificate.get("ca_public_key_type"),
            issuer_signature_algorithm=certificate.get("issuer_signature_algorithm"),
            leaf_certificate_der_sha256=certificate.get("server_certificate_der_sha256"),
            leaf_certificate_der_bytes=certificate.get("leaf_der_bytes"),
            sent_chain_der_bytes=certificate.get("sent_chain_der_bytes"),
            sent_chain_certificates=certificate.get("sent_chain_certificates"),
            probe_certificate_verify_scheme=profile.get("probe", {}).get("probe_certificate_verify_scheme"),
            signature_lengths_bytes=";".join(str(value) for value in sample.get("signature_lengths", [])),
        )
        for original, public_name in client_columns.items():
            row[public_name] = row.pop(original)
        writer.writerow(row)
    return {"filename": filename + ".csv", "content_type": "text/csv;charset=utf-8", "content": target.getvalue()}
