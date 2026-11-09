"""Refresh reviewable UI bundles from retained real runs using current statistics."""

from __future__ import annotations

import json
from pathlib import Path

from benchmark.qualification import status
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import canonical


def main() -> None:
    store = Store()
    root = Path(".runtime/fixed-workloads")
    output = root / "runs"
    output.mkdir(parents=True, exist_ok=True)
    accepted = {}
    for report in root.glob("acceptance-*.json"):
        for row in json.loads(report.read_bytes())["results"]:
            if row.get("status") != "PASS" or not row.get("tls_profile_id"):
                continue
            qualification = status(row["backend_id"], row["tls_profile_id"], row["workload_profile_id"])
            if not qualification["available"] or qualification["run_id"] != row["run_id"]:
                continue
            accepted[row["run_id"]] = row
    for run_id, record in accepted.items():
        config = store.group_config("fixed-acceptance", run_id)
        samples = store.samples(run_id)
        state = store.read_json(store.group_path(run_id) / "status.json")
        summary = summarize(config, samples)
        cases = [
            {
                **case,
                "summary": summarize({**config, "planned_repeats": config["draft"]["repetitions"]}, [row for row in samples if row["case_id"] == case["case_id"]]),
                "signature_label": case["tls_authentication_id"],
                "kem_label": case["tls_profile"]["expected_group"],
            }
            for case in config["cases"]
        ]
        group = {
            **state,
            "group_id": run_id,
            "config": config,
            "summary": summary,
            "cases": cases,
            "progress": {"phase": state["status"], "percent": 100, "completed_repeats": summary["success"], "total_repeats": config["planned_repeats"]},
        }
        (output / (run_id + ".json")).write_bytes(canonical({"group": group, "samples": samples}))
        record["workload_profile"] = config["workload_profile"]
        record["single_cycle_elapsed_ms"] = summary["single_cycle_elapsed_ms"]
    (root / "verified-matrix.json").write_bytes(canonical({"kind": "real_tls_qualified_current_source", "results": list(accepted.values())}))
    print(json.dumps({"refreshed_real_run_bundles": len(accepted)}))


if __name__ == "__main__":
    main()
