"""Explicit managed NGCC qualification; retain only aggregate evidence here."""

from __future__ import annotations

import argparse
import json

from benchmark import catalog
from benchmark.registration import qualify
from benchmark.store import now
from profiles.tls import benchmark_gateway, ngcc


def qualification_counts(profiles: list[str]) -> list[dict]:
    store = benchmark_gateway._store()
    rows = []
    for profile_id in profiles:
        proof = store.read_json(benchmark_gateway.RUNTIME / "bindings" / (profile_id + "-fullchain.json"))
        rows.append({key: proof[key] for key in ("profile_id", "group_id", "status", "verified_count", "confirmed_count", "profile_fingerprint", "sample_sha256")})
    return rows


def restore_baseline(owner_group: str) -> None:
    destination = ngcc.native.PILOT / "reports/fullchain-results.json"
    report = json.loads(destination.read_text())
    if report.get("status") != "pass" or report.get("owner_group") != owner_group or report.get("runtime_facts") != ngcc.runtime_facts():
        raise RuntimeError("Current NGCC qualification report is required")
    before = [row for row in catalog.options()["bindings"] if not row.get("ngcc")]
    stale = [row["id"] for row in before if not row["available"]]
    restored = qualify(owner_group, stale) if stale else {"qualification_group_ids": [], "qualified_profiles": [], "confirmed_count": 0}
    current = catalog.options()
    after = [row for row in current["bindings"] if not row.get("ngcc")]
    if len(after) != len(benchmark_gateway.FIXED_BINDINGS) or not all(row["available"] for row in after):
        raise RuntimeError("Baseline availability was not restored")
    report["baseline_restoration"] = {
        "before": [{"id": row["id"], "available": row["available"], "reason": row["reason"]} for row in before],
        **restored,
        "available_profiles": [row["id"] for row in after],
        "verified_at": now(),
        "profile_results": qualification_counts([row["id"] for row in after]),
    }
    report["ngcc_profile_results"] = qualification_counts(report["qualified_profiles"])
    report["verified_count"] = sum(row["verified_count"] for row in report["ngcc_profile_results"])
    report["total_confirmed_count"] = report["confirmed_count"] + restored["confirmed_count"]
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"baseline_restoration": restored, "total_confirmed_count": report["total_confirmed_count"]}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner_group")
    parser.add_argument("--restore-baseline", action="store_true")
    args = parser.parse_args()
    if args.restore_baseline:
        restore_baseline(args.owner_group)
        return
    profiles = [row["id"] for row in ngcc.bindings()]
    if not profiles:
        raise RuntimeError("No current verified NGCC TLS combinations")
    result = qualify(args.owner_group, profiles)
    current = catalog.options()
    available = [row["id"] for row in current["bindings"] if row.get("ngcc") and row["available"]]
    baseline = [row["id"] for row in current["bindings"] if not row.get("ngcc")]
    if set(available) != set(profiles) or set(baseline) != set(benchmark_gateway.FIXED_BINDINGS):
        raise RuntimeError("Qualified NGCC catalog or preserved baseline inventory differs")
    report = {
        "schema_version": 1,
        "verified_at": now(),
        "owner_group": args.owner_group,
        "dataset_source": "auto",
        "status": "pass",
        **result,
        "ngcc_profile_results": qualification_counts(profiles),
        "verified_count": result["confirmed_count"],
        "available_ngcc_profiles": available,
        "preserved_baseline_profiles": baseline,
        "runtime_facts": ngcc.runtime_facts(),
        "message_contents_in_report": False,
    }
    destination = ngcc.native.PILOT / "reports/fullchain-results.json"
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": destination.relative_to(ngcc.native.ROOT).as_posix(), **result}))


if __name__ == "__main__":
    main()
