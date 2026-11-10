"""Publish complete parameter runtime evidence and verify it through curl/Nginx."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from native.ngcc.parameter_runtime import OUTPUT, save
from native.tls_reference import application
from native.tls_reference.build import RUNTIME, digest
from profiles.tls.backends import reference

STATUSES = {"pass", "fail", "blocked", "not_run"}
FAILURE_FIELDS = ("id", "kind", "evp_status", "tls_status", "reason", "tls_blocked_reason", "error_type", "timed_out", "exit_code", "directory")
SUMMARY_FAILURE_FIELDS = tuple(key for key in FAILURE_FIELDS if key != "tls_blocked_reason")


def indexed(rows: list[dict], label: str) -> dict[str, dict]:
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate ids in {label}")
    return result


def complete_ids(values: list[str], expected: set[str], label: str) -> None:
    if len(values) != len(set(values)) or set(values) != expected:
        raise ValueError(f"{label} does not cover the current provider exactly")


def check(report: dict, build: dict) -> dict[str, dict]:
    """Reject partial/stale evidence without executing native code."""
    if report.get("schema") != "ngcc-parameter-runtime-1" or report.get("status") != "complete" or report.get("provider_build_unchanged") is not True:
        raise ValueError("Runtime report is incomplete or its provider changed during verification")
    algorithms = indexed(build["algorithms"], "provider algorithms")
    expected = set(algorithms)
    for values, label in (
        (build["algorithm_ids"], "Provider algorithm_ids"),
        (report["registered_algorithm_ids"], "Runtime registered_algorithm_ids"),
        (report["selected_algorithm_ids"], "Runtime selected_algorithm_ids"),
    ):
        complete_ids(values, expected, label)
    hybrids = {value[0] for value in reference.HYBRID_GROUPS.values()}
    records = indexed(report["parameters"], "runtime parameters")
    complete_ids(list(records), expected | hybrids, "Runtime parameter results")
    baseline = algorithms["mldsa65"]
    for identity, record in records.items():
        if record.get("evp_status") not in STATUSES or record.get("tls_status") not in STATUSES:
            raise ValueError(f"Unknown runtime status: {identity}")
        if identity in algorithms:
            row = algorithms[identity]
            for key in ("kind", "tls_name"):
                if record.get(key) != row.get(key):
                    raise ValueError(f"Runtime {key} differs from the provider: {identity}")
            if (record.get("module_sha256") is not None or record["evp_status"] == "pass") and record.get("module_sha256") != row.get("module_sha256"):
                raise ValueError(f"Runtime module SHA-256 differs from the provider: {identity}")
        elif record.get("kind") != "hybrid" or record.get("tls_name") != identity:
            raise ValueError(f"Unknown hybrid identity: {identity}")
        if record["tls_status"] != "pass":
            if not (record.get("reason") or record.get("tls_blocked_reason")):
                raise ValueError(f"Missing failed/blocked runtime reason: {identity}")
            continue
        proof = record["proof"]
        signature = algorithms[identity] if record["kind"] == "signature" else baseline
        group = "mlkem768" if record["kind"] == "signature" else record["tls_name"]
        if proof.get("status") != "pass" or proof.get("group") != group or proof.get("signature_id") != signature["id"] or proof.get("signature_scheme") != signature["tls_name"]:
            raise ValueError(f"TLS proof has a different parameter identity: {identity}")
        if any(proof.get(key) is not True for key in ("ca_hostname_verified", "pqc_leaf", "pqc_ca", "application_data")) or proof.get("session_reuse") is not False:
            raise ValueError(f"TLS proof is missing certificate, hostname or fresh-connection evidence: {identity}")
        if record.get("timed_out") or record.get("attempts") != 1 or record.get("attempted_handshakes") != 1 or proof.get("attempted_handshakes") != 1:
            raise ValueError(f"TLS pass conflicts with runtime attempt evidence: {identity}")
        if record["kind"] != "hybrid" and record["evp_status"] != "pass":
            raise ValueError(f"TLS pass is missing successful EVP evidence: {identity}")
        if record["kind"] == "kem" and proof.get("kem_id") != identity:
            raise ValueError(f"TLS KEM proof has a different parameter: {identity}")
        if record["kind"] == "hybrid" and proof.get("standard") != "RFC 10024":
            raise ValueError(f"TLS hybrid proof is missing its group identity: {identity}")
    results = [row["proof"] for row in report["parameters"] if row["tls_status"] == "pass"]
    failures = [{key: row.get(key) for key in SUMMARY_FAILURE_FIELDS} for row in report["parameters"] if row["tls_status"] != "pass"]
    recorded_failures = [{key: row.get(key) for key in SUMMARY_FAILURE_FIELDS} for row in report["failures"]]
    available = sorted(row["id"] for row in report["parameters"] if row["kind"] != "hybrid" and row["evp_status"] == row["tls_status"] == "pass")
    if report["results"] != results or recorded_failures != failures or report["tls_available_ids"] != available:
        raise ValueError("Runtime summary differs from its individual parameter evidence")
    for failure in report["failures"]:
        if "tls_blocked_reason" in failure and failure["tls_blocked_reason"] != records[failure["id"]].get("tls_blocked_reason"):
            raise ValueError(f"Runtime blocked reason differs from its individual evidence: {failure['id']}")
    return records


def publish(report_path: Path = OUTPUT / "report.json") -> dict:
    """Bind compatible provider/handshake reports to the actual runtime results."""
    report_hash = digest(report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    build_path, handshake_path = RUNTIME / "provider-build-report.json", RUNTIME / "handshake-report.json"
    build_hash = digest(build_path)
    build = json.loads(build_path.read_text(encoding="utf-8"))
    if report["provider_build_sha256"] != build_hash:
        # A publish-only review followed by the default command must work without
        # rerunning native checks. Accept only these exact previously published bytes.
        previous = json.loads(handshake_path.read_text(encoding="utf-8")) if handshake_path.is_file() else {}
        if (
            previous.get("provider_build_sha256") != build_hash
            or previous.get("runtime_report_sha256") != report_hash
            or previous.get("source_provider_build_sha256") != report["provider_build_sha256"]
        ):
            raise ValueError("Provider build SHA-256 differs from the runtime report; rerun runtime verification")
    records = check(report, build)
    failures = [{**failure, **({"tls_blocked_reason": records[failure["id"]]["tls_blocked_reason"]} if "tls_blocked_reason" in records[failure["id"]] else {})} for failure in report["failures"]]
    source = {"report": str(report_path), "sha256": report_hash, "provider_build_sha256": report["provider_build_sha256"]}
    for row in build["algorithms"]:
        record = records[row["id"]]
        row.update(evp_status=record["evp_status"], tls_status=record["tls_status"])
        row["runtime_evidence"] = {key: record[key] for key in (*FAILURE_FIELDS, "module_sha256", "evp_checks", "proof", "attempts", "attempted_handshakes") if key in record}
    build.update(tls_available_ids=report["tls_available_ids"], tls_failures=failures, parameter_runtime=source)
    # Refuse to publish if another build/probe replaced either input while reading.
    if digest(build_path) != build_hash or digest(report_path) != report_hash:
        raise RuntimeError("Provider or runtime evidence changed during publication")
    save(build_path, build)
    handshakes = {
        "schema": "tls-reference-handshake-1",
        "provider_build_sha256": digest(build_path),
        "source_provider_build_sha256": report["provider_build_sha256"],
        "runtime_report": str(report_path),
        "runtime_report_sha256": report_hash,
        "probe_directory": report["probe_directory"],
        "certificate_fixture_source": None,
        "results": report["results"],
        "failures": failures,
        "retry_failures": report.get("retry_failures", []),
    }
    save(handshake_path, handshakes)
    return handshakes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=OUTPUT / "report.json")
    parser.add_argument("--publish-only", action="store_true", help="Publish checked runtime evidence without running curl/Nginx")
    args = parser.parse_args()
    if not args.publish_only and sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Run actual curl/Nginx application verification in WSL/Linux")
    handshakes = publish(args.report)
    summary = {"handshake_report": str(RUNTIME / "handshake-report.json"), "passed_tls": len(handshakes["results"]), "runtime_failures": len(handshakes["failures"])}
    if not args.publish_only:
        result = application.probe()
        summary.update(
            application_report=str(RUNTIME / "application-report.json"),
            validation_report=str(RUNTIME / "validation-report.json"),
            passed_application=len(result["results"]),
            application_failures=len(result["failures"]),
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
