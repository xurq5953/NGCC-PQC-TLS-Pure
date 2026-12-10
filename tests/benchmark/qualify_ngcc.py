"""Explicit managed NGCC qualification; retain only aggregate evidence here."""

from __future__ import annotations

import argparse
import json

from benchmark import catalog
from benchmark.registration import qualify
from benchmark.store import now
from profiles.tls import benchmark_gateway
from profiles.tls.backends import reference

REPORT = benchmark_gateway.ROOT / "ngcc-pilot/reports/tls-benchmark-fullchain-results.json"


def baseline_profiles() -> set[str]:
    return {
        row["id"]
        for row in benchmark_gateway.registry(reference.BACKEND_ID)
        if row["key_establishment_id"] == "ke-nist-mlkem768"
        and row["classical_group"] == "x25519"
        and row["tls_authentication_id"] in {"auth-classic-ecdsa-p256", "auth-nist-mldsa65"}
    }


def qualification_counts(profiles: list[str]) -> list[dict]:
    store = benchmark_gateway._store()
    rows = []
    for profile_id in profiles:
        proof = store.read_json(benchmark_gateway.RUNTIME / "bindings" / (profile_id + "-fullchain.json"))
        rows.append({key: proof[key] for key in ("profile_id", "group_id", "status", "confirmed_count", "profile_fingerprint", "sample_sha256")})
    return rows


def restore_baseline(owner_group: str) -> None:
    report = json.loads(REPORT.read_text())
    if report.get("status") != "pass" or report.get("owner_group") != owner_group or report.get("runtime_facts") != reference.runtime_facts():
        raise RuntimeError("Current NGCC qualification report is required")
    baseline = baseline_profiles()
    if not baseline or baseline != set(report["preserved_baseline_profiles"]):
        raise RuntimeError("The registered baseline changed")
    before = catalog.options(profile_ids=baseline)["bindings"]
    stale = []
    for row in before:
        try:
            proof = qualification_counts([row["id"]])[0]
        except FileNotFoundError:
            proof = {}
        if not row["available"] or proof.get("status") != "success" or proof.get("confirmed_count") != 100:
            stale.append(row["id"])
    restored = qualify(owner_group, stale) if stale else {"qualification_group_ids": [], "qualified_profiles": [], "confirmed_count": 0}
    after = catalog.options(profile_ids=baseline)["bindings"]
    if {row["id"] for row in after if row["available"]} != baseline:
        raise RuntimeError("Baseline availability was not restored")
    report["baseline_restoration"] = {
        "before": [{"id": row["id"], "available": row["available"], "reason": row["reason"]} for row in before],
        **restored,
        "available_profiles": [row["id"] for row in after],
        "verified_at": now(),
        "profile_results": qualification_counts([row["id"] for row in after]),
    }
    report["ngcc_profile_results"] = qualification_counts(report["qualified_profiles"])
    report["total_confirmed_count"] = report["confirmed_count"] + restored["confirmed_count"]
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"baseline_restoration": restored, "total_confirmed_count": report["total_confirmed_count"]}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner_group")
    parser.add_argument("--restore-baseline", action="store_true")
    args = parser.parse_args()
    if args.restore_baseline:
        restore_baseline(args.owner_group)
        return
    profiles = [row["id"] for row in benchmark_gateway.registry(reference.BACKEND_ID) if row["ngcc"]]
    if not profiles:
        raise RuntimeError("No current verified NGCC TLS combinations")
    baseline = sorted(baseline_profiles())
    if not baseline:
        raise RuntimeError("No current registered baseline profiles")
    facts = reference.runtime_facts()
    result = qualify(args.owner_group, profiles)
    report = {
        "schema_version": 1,
        "verified_at": now(),
        "owner_group": args.owner_group,
        "dataset_source": "auto",
        "status": "pass",
        **result,
        "ngcc_profile_results": qualification_counts(profiles),
        "available_ngcc_profiles": profiles,
        "preserved_baseline_profiles": baseline,
        "runtime_facts": facts,
        "message_contents_in_report": False,
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": REPORT.relative_to(benchmark_gateway.ROOT).as_posix(), **result}))


if __name__ == "__main__":
    main()
