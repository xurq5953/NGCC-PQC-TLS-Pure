"""Explicit local qualification through the same store, worker and engine."""

from __future__ import annotations

import json
import time
from uuid import uuid4

from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError

from . import menu
from .store import Store, now
from .types import BENCHMARK_VERSION, TERMINAL, digest, parse_draft, uuid_text


def qualify(owner_group: str, profile_ids: list[str] | None = None) -> dict:
    store = Store()
    previous = store.read_json(store.group_path(uuid_text(owner_group)) / "config.json")
    if previous.get("draft", {}).get("dataset", {}).get("source") != "auto":
        raise ContractError("PROFILE_UNVERIFIED", "Qualification ownership must come from an existing synthetic group")
    owner = previous["owner_id"]
    selected = [row for row in gateway.registry() if row.get("reference") and (profile_ids is None or row["id"] in profile_ids)]
    if not selected or (profile_ids is not None and (len(set(profile_ids)) != len(profile_ids) or {row["id"] for row in selected} != set(profile_ids))):
        raise ContractError("PROFILE_UNVERIFIED", "Select registered TLS bindings to qualify")
    results = [_qualify_binding(store, owner, row) for row in selected]
    return {
        "qualification_group_ids": [row["qualification_group_id"] for row in results],
        "qualified_profiles": [row["id"] for row in selected],
        "confirmed_count": 100 * len(results),
        "same_managed_worker_and_engine": True,
    }


def _qualify_binding(store: Store, owner: str, binding: dict) -> dict:
    draft = parse_draft({
        "spec_version": BENCHMARK_VERSION,
        "sampling_policy": "successful_repeats",
        "tls_mode": binding["tls_mode"],
        "tls_backend_id": binding["tls_backend_id"],
        "security_level": 0,
        "classical_group": binding["classical_group"],
        "dataset": {"source": "auto", "dataset_id": None},
        "key_establishment_ids": [binding["key_establishment_id"]],
        "tls_authentication_ids": [binding["tls_authentication_id"]],
        "network_profile_ids": ["local"],
        "repetitions": 1,
    })
    cases = menu.plan(draft, trial=False)
    if {case["tls_profile_id"] for case in cases} != {binding["id"]}:
        raise ContractError("PROFILE_MISMATCH", "Qualification does not resolve the selected binding")
    admitted = store.submit(
        owner,
        str(uuid4()),
        draft,
        cases,
        {
            "method": draft.method,
            "purpose": "binding_qualification",
            "validation": "pending",
        },
    )
    group_id = admitted["group_id"]
    print(json.dumps({"qualification_group_id": group_id}), flush=True)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        status = store.read_json(store.group_path(group_id) / "status.json")
        if status["status"] in TERMINAL:
            break
        time.sleep(0.5)
    else:
        raise ContractError("RESULT_INCOMPLETE", "Qualification has not finished; no availability proof written")
    samples = store.samples(group_id)
    config = store.group_config(owner, group_id)
    if status["status"] not in {"completed", "completed_with_failures"} or sum(sample["status"] == "success" for sample in samples) != len(cases):
        raise ContractError("PROFILE_UNVERIFIED", "The same engine did not qualify the selected binding")
    for case in config["cases"]:
        rows = [row for row in samples if row["case_id"] == case["case_id"] and row["status"] == "success"]
        sample = rows[0] if len(rows) == 1 else {}
        tls = sample.get("tls_evidence") or {}
        profile = gateway.resolve_profile(case["tls_profile_id"], group_id=group_id)
        if (
            sample.get("status") != "success"
            or sample.get("confirmed_count") != 100
            or tls.get("actual_group") != profile["expected_group"]
            or not tls.get("client_peer_verified")
            or not tls.get("client_hostname_verified")
        ):
            raise ContractError("PROFILE_UNVERIFIED", "A full 100-message confirmation and verified TLS identity are required")
        proof = {
            "profile_id": profile["id"],
            "profile_fingerprint": profile["probe"]["profile_fingerprint"],
            "status": "success",
            "method": draft.method,
            "confirmed_count": 100,
            "group_id": group_id,
            "case_id": case["case_id"],
            "request_id": sample["request_id"],
            "sample_sha256": digest(sample),
            "attempted_repeats": len(samples),
            "excluded_attempts": sum(row["status"] != "success" for row in samples),
            "verified_at": now(),
        }
        store.write_json(gateway.RUNTIME / "bindings" / (profile["id"] + "-fullchain.json"), proof)
    return {"qualification_group_id": group_id, "qualified_profiles": [case["tls_profile_id"] for case in config["cases"]], "confirmed_count": 100 * len(cases), "same_managed_worker_and_engine": True}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner_group", help="Existing synthetic group whose owner receives this retained qualification group")
    parser.add_argument("--profile", action="append", dest="profile_ids", help="Exact profile to qualify; repeat for multiple profiles")
    args = parser.parse_args()
    print(json.dumps(qualify(args.owner_group, args.profile_ids)))


if __name__ == "__main__":
    main()
