"""Explicit local qualification through the same store, worker and engine."""

from __future__ import annotations

import json
import time
from uuid import uuid4

from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError

from . import catalog
from .store import Store, now
from .types import TERMINAL, digest, parse_draft, uuid_text


def qualify(owner_group: str) -> dict:
    store = Store()
    previous = store.read_json(store.group_path(uuid_text(owner_group)) / "config.json")
    owner = previous["owner_id"]
    current = catalog.options(for_registration=True)
    signature = next(
        row["selection"] for row in current["signatures"] if row["selection"]["algorithm_id"] == "ml-dsa" and row["selection"]["parameter_set_id"] == "65" and row["capability"]["available"]
    )
    draft = parse_draft({
        "spec_version": "bench-1",
        "dataset": {"source": "auto", "dataset_id": None},
        "message_signatures": [signature],
        "key_establishment_ids": ["ke-x25519", "ke-x25519-mlkem768"],
        "tls_authentication_ids": ["auth-ecdsa-p256", "auth-mldsa65"],
        "network_profile_ids": ["local"],
        "repetitions": 1,
    })
    cases = catalog.expand(draft, current)
    admitted = store.submit(
        owner,
        str(uuid4()),
        draft,
        cases,
        {"method": "fullchain-curl-v1", "purpose": "binding_qualification", "topologies": ["namespaces-v1"], "runtime_ids": sorted({case["tls_profile"]["runtime_id"] for case in cases})},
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
    if status["status"] != "completed" or len(samples) != 4:
        raise ContractError("PROFILE_UNVERIFIED", "The same engine did not qualify all four bindings")
    for case in config["cases"]:
        rows = [row for row in samples if row["case_id"] == case["case_id"]]
        sample = rows[0] if len(rows) == 1 else {}
        tls = sample.get("tls_evidence") or {}
        profile = gateway.resolve_profile(case["tls_profile_id"])
        if (
            sample.get("status") != "success"
            or sample.get("verified_count") != 100
            or sample.get("confirmed_count") != 100
            or tls.get("actual_group") != profile["expected_group"]
            or not tls.get("client_peer_verified")
            or not tls.get("client_hostname_verified")
        ):
            raise ContractError("PROFILE_UNVERIFIED", "A full 100-message confirmation and verified TLS identity are required")
        proof = {
            "profile_id": profile["id"],
            "profile_fingerprint": digest(gateway.profile_facts(profile["id"])),
            "status": "success",
            "verified_count": 100,
            "confirmed_count": 100,
            "group_id": group_id,
            "case_id": case["case_id"],
            "request_id": sample["request_id"],
            "sample_sha256": digest(sample),
            "verified_at": now(),
        }
        store.write_json(gateway.RUNTIME / "bindings" / (profile["id"] + "-fullchain.json"), proof)
    return {"qualification_group_id": group_id, "qualified_profiles": [case["tls_profile_id"] for case in config["cases"]], "confirmed_count": 400, "same_managed_worker_and_engine": True}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner_group", help="Existing synthetic group whose owner receives this retained qualification group")
    print(json.dumps(qualify(parser.parse_args().owner_group)))


if __name__ == "__main__":
    main()
