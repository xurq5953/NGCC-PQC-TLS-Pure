"""Create only fresh synthetic groups through the real API/managed worker."""

from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
from uuid import uuid4

from benchmark.crypto_cpu import FIELDS, HYBRID_FIELDS
from profiles.tls import benchmark_gateway as gateway
from tests.benchmark.run_f02_live import ROOT, Client

OUTPUT = Path(__file__).resolve().parents[2] / ".runtime/results-cpu-live.json"


def run(client: Client, profile: dict) -> dict:
    networks = ["local", "delay20", "limited"] if profile["tls_backend_id"] == "oqs-reference" else ["local"]
    mode = profile["tls_mode"]
    draft = {
        "spec_version": "tls-benchmark-v1",
        "sampling_policy": "successful_repeats",
        "dataset": {"source": "auto", "dataset_id": None},
        "key_establishment_ids": [profile["key_establishment_id"]],
        "tls_authentication_ids": [profile["tls_authentication_id"]],
        "network_profile_ids": networks,
        "repetitions": 2,
        "tls_backend_id": profile["tls_backend_id"],
        "tls_mode": mode,
        "classical_group": profile.get("classical_group"),
        "security_level": 0,
    }
    group_id = client.call("POST", ROOT + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})["group_id"]
    print(json.dumps({"group_id": group_id, "backend": profile["tls_backend_id"], "mode": mode, "stage": "submitted"}), flush=True)
    return verify(client, group_id, profile)


def verify(client: Client, group_id: str, profile: dict) -> dict:
    networks = ["local", "delay20", "limited"] if profile["tls_backend_id"] == "oqs-reference" else ["local"]
    mode = profile["tls_mode"]
    group = client.wait(group_id)
    expected = {**HYBRID_FIELDS, **{k: v for k, v in FIELDS.items() if k.startswith("tls_")}} if mode == "hybrid" else FIELDS
    assert group["status"] in {"completed", "completed_with_failures"}, group.get("error")
    assert group["summary"]["confirmed_count"] == len(networks) * 200
    samples = client.call("GET", ROOT + f"/experiments/{group_id}/samples?page_size=100")["items"]
    good = [sample for sample in samples if sample["status"] == "success"]
    assert len(good) == len(networks) * 2
    for sample in good:
        cpu = sample["tls_crypto_cpu"]
        assert cpu["trace_status"] == "verified", cpu
        assert all(cpu[role].get(key) is not None for key, (role, _) in expected.items()), cpu
        assert all(cpu["identity"][key] == sample[key] for key in ("group_id", "case_id", "repeat_index", "request_id"))
    assert len({sample["tls_crypto_cpu"]["handshake_trace_id"] for sample in good}) == len(good)
    for case in group["cases"]:
        for key in expected:
            metric = case["summary"]["metrics"][key]
            assert metric["count"] == 2, metric
            assert isinstance(metric["p50"], str) and int(metric["p50"]) > 0
            assert int(metric["p95"]) >= int(metric["p50"])
    csv_export = client.call("GET", ROOT + f"/experiments/{group_id}?representation=csv")
    exported = list(csv.DictReader(io.StringIO(csv_export["content"])))
    for row in exported:
        if row["status"] == "success":
            assert all(row[key].isdigit() for key in expected), row
    json_export = json.loads(client.call("GET", ROOT + f"/experiments/{group_id}?representation=json")["content"])
    assert len(json_export["samples"]) == len(samples)
    result = {
        "group_id": group_id,
        "backend": profile["tls_backend_id"],
        "mode": mode,
        "network_profiles": networks,
        "topologies": sorted({sample["topology"] for sample in good}),
        "successful_handshakes": len(good),
        "confirmed_count": group["summary"]["confirmed_count"],
        "metrics": {key: group["summary"]["metrics"][key] for key in expected},
        "sample_cpu": [{"network": sample["network_profile_id"], "cpu": sample["tls_crypto_cpu"]} for sample in good],
        "csv_verified": True,
        "json_verified": True,
    }
    print(json.dumps({"group_id": group_id, "stage": "verified", "handshakes": len(good), "metrics": list(expected)}), flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume-group", help="Verify the already-created final synthetic group after a failed export check.")
    args = parser.parse_args()
    client = Client()
    rows = gateway.registry("oqs-reference")
    selected = [
        next(row for row in rows if row["tls_authentication_id"] == "auth-nist-mldsa44" and row["key_establishment_id"] == "ke-nist-mlkem512" and row["tls_mode"] == "pure_pqc"),
        next(
            row
            for row in rows
            if row["tls_authentication_id"] == "auth-ngcc-aigis-sig-plus-i-sha3" and row["key_establishment_id"] == "ke-ngcc-aigis-enc-plus-i-sha3" and row["tls_mode"] == "pure_pqc"
        ),
        next(row for row in rows if row["tls_authentication_id"] == "auth-nist-mldsa44" and row["expected_group"] == "X25519MLKEM768"),
    ]
    for backend in ("tongsuo", "openhitls"):
        candidates = gateway.registry(backend)
        selected.append(
            next(
                row
                for row in candidates
                if row["tls_authentication_id"].startswith("auth-ngcc-aigis-sig") and row["key_establishment_id"].startswith("ke-ngcc-aigis-enc") and row["tls_mode"] == "pure_pqc"
            )
        )
        if backend == "tongsuo":
            hybrid = next((row for row in candidates if row["tls_authentication_id"].startswith("auth-nist-mldsa") and row["expected_group"] == "X25519MLKEM768"), None)
            if hybrid is not None:
                selected.append(hybrid)
    results = json.loads(OUTPUT.read_text())["results"] if args.resume_group else []
    pending = [profile for profile in selected if (profile["tls_backend_id"], profile["tls_mode"]) not in {(result["backend"], result["mode"]) for result in results}]
    if args.resume_group:
        assert len(pending) == 1, "Resume requires exactly one pending profile in the existing verification report."
        results.append(verify(client, args.resume_group, pending[0]))
        OUTPUT.write_text(json.dumps({"passed": len(results) == len(selected), "new_synthetic_groups_only": True, "results": results}, indent=2) + "\n")
        return
    for profile in pending:
        results.append(run(client, profile))
        OUTPUT.write_text(json.dumps({"passed": len(results) == len(selected), "new_synthetic_groups_only": True, "results": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
