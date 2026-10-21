"""The three small F03 checks on the original bound instance; no new gate."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import time
from uuid import uuid4

from benchmark.network import call
from benchmark.store import Store
from tests.benchmark.run_f02_live import ROOT, Client


def diagnose() -> None:
    group_id = str(uuid4())
    created = False
    observations = []
    try:
        call("create", group_id)
        created = True
        for preset in ("local", "delay20", "limited"):
            facts = call("apply", group_id, preset)
            text = call("diagnose", group_id, preset, text=True)
            match = re.search(r"=\s*[0-9.]+/([0-9.]+)/", text)
            observations.append({"preset": preset, "ping_rtt_avg_ms": float(match[1]) if match else None, "qdiscs": facts["qdiscs"]})
        print(json.dumps({"network_diagnosis": observations, "formal_https_warmup": False}))
    finally:
        if created:
            call("close", group_id)


def run(cancel: bool, existing_group: str | None = None) -> None:
    client = Client()
    options = client.call("GET", ROOT + "/options")
    networks = options["network_profiles"]
    assert {row["id"] for row in networks if row["available"] and row["topology"] == "namespaces-v1"} == {"local", "delay20", "limited"}
    signature = next(
        row["selection"] for row in options["signatures"] if row["selection"]["algorithm_id"] == "ml-dsa" and row["selection"]["parameter_set_id"] == "65" and row["capability"]["available"]
    )
    draft = {
        "spec_version": "bench-1",
        "dataset": {"source": "auto", "dataset_id": None},
        "message_signatures": [signature],
        "key_establishment_ids": ["ke-x25519", "ke-x25519-mlkem768"],
        "tls_authentication_ids": ["auth-ecdsa-p256"],
        "network_profile_ids": ["local", "delay20", "limited"],
        "repetitions": 5,
    }
    if existing_group is None:
        preview = client.call("POST", ROOT + "/preview", draft)
        assert preview["case_count"] == 6 and preview["planned_repeats"] == 30
        group_id = client.call("POST", ROOT + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})["group_id"]
    else:
        assert not cancel
        group_id = existing_group
    if cancel:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            current = client.call("GET", ROOT + "/experiments/" + group_id)
            if current["started_repeats"]:
                break
            time.sleep(1.1)
        client.call("POST", ROOT + "/experiments/" + group_id + "/cancel", {})
    group = client.wait(group_id)
    samples = client.call("GET", ROOT + "/experiments/" + group_id + "/samples?page_size=100")["items"]
    assert len(group["cases"]) == 6
    assert all(sample["topology"] == "namespaces-v1" for sample in samples)
    assert all(len(sample["network_observation"]["qdiscs"]) == 2 for sample in samples)
    if cancel:
        assert group["status"] == "cancelled" and len(samples) < 30
    else:
        assert group["status"] in {"completed", "completed_with_failures"}, group.get("error")
        assert len(samples) == 30
        assert {sample["network_profile_id"] for sample in samples} == {"local", "delay20", "limited"}
        assert {sample["tls_evidence"]["actual_group"] for sample in samples if sample["status"] == "success"} == {"X25519", "X25519MLKEM768"}
    assert group["summary"]["not_run"] == 30 - len(samples)
    csv_export = client.call("GET", ROOT + "/experiments/" + group_id + "?representation=csv")
    rows = list(csv.DictReader(io.StringIO(csv_export["content"])))
    assert len(rows) == len(samples)
    json_export = client.call("GET", ROOT + "/experiments/" + group_id + "?representation=json")
    assert len(json.loads(json_export["content"])["samples"]) == len(samples)
    assert len(client.call("GET", ROOT + "/experiments/" + group_id + "/samples?page_size=100")["items"]) == len(samples)
    store = Store()
    assert store.read_json(store.group_path(group_id) / "network/lease.json")["closed"] is True
    names = subprocess.run(["/usr/sbin/ip", "netns", "list"], capture_output=True, text=True, check=True).stdout
    assert "ngb-" + group_id.replace("-", "") not in names
    print(
        json.dumps({
            "group_id": group_id,
            "status": group["status"],
            "case_count": 6,
            "summary": group["summary"],
            "started_sample_count": len(samples),
            "network_lease_closed": True,
            "csv_rows": len(rows),
            "exports_created_samples": False,
        })
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancel", action="store_true")
    parser.add_argument("--group-id", help="Read-only recheck of a previously completed real group")
    parser.add_argument("--diagnose", action="store_true")
    args = parser.parse_args()
    diagnose() if args.diagnose else run(args.cancel, args.group_id)


if __name__ == "__main__":
    main()
