"""Explicit smoke test against a newly deployed instance, using its real APIs."""

from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.request
from uuid import uuid4

from .runtime import PRIVATE, WEB_PORT, read_private


def run(*, reuse_only: bool = False) -> dict:
    token = ""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        with opener.open(urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}" + path, data=data, headers=headers), timeout=60) as response:
            value = json.load(response)
        if value.get("code") != "0000":
            raise RuntimeError(f"Smoke API rejected {path}: {value.get('msg')}")
        return value["data"]

    login = json.loads(read_private(PRIVATE / "login.json"))
    token = request("/api/v1/auth/login", {"userName": login["username"], "password": login["password"]})["token"]
    root = "/api/pqc/v1/bench"
    if reuse_only:
        datasets = request(root + "/datasets")
        groups = request(root + "/experiments")
        assert datasets["total"] >= 1 and groups["total"] >= 1, "Saved data did not survive restart"
        return {"login": "pass", "saved_datasets": datasets["total"], "saved_experiments": groups["total"]}
    options = request(root + "/options")
    key = next(row for row in options["keyEstablishments"] if row["available"] and "aigis" in row["id"].lower() and "pure_pqc" in row["modes"])
    auth = next(row for row in options["tlsAuthentications"] if row["available"] and "aigis" in row["id"].lower())
    items = [json.dumps({"type": "synthetic-deployment-smoke", "index": index}, separators=(",", ":")).encode() for index in range(100)]
    dataset = request(root + "/datasets", {"source": "encoded", "name": "Portable deployment smoke", "items": [base64.b64encode(item).decode() for item in items]})
    assert dataset["itemCount"] == 100 and dataset["rawBytes"] == sum(map(len, items))
    detail = request(root + "/datasets/" + dataset["datasetId"])
    assert detail["total"] == 100 and base64.b64decode(detail["items"][0]["payloadB64"]) == items[0]
    draft = {
        "spec_version": "tls-benchmark-v1",
        "sampling_policy": "successful_repeats",
        "tls_mode": "pure_pqc",
        "tls_backend_id": "oqs-reference",
        "security_level": 0,
        "classical_group": None,
        "dataset": {"source": "existing", "dataset_id": dataset["datasetId"]},
        "key_establishment_ids": [key["id"]],
        "tls_authentication_ids": [auth["id"]],
        "network_profile_ids": ["local", "delay20", "limited"],
        "repetitions": 1,
    }
    preview = request(root + "/preview", draft)
    assert preview["caseCount"] == 3 and preview["plannedMessages"] == 300
    group = request(root + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        result = request(root + "/experiments/" + group["groupId"])
        if result["status"] in {"completed", "failed", "interrupted", "cancelled"}:
            assert result["status"] == "completed", f"Experiment ended as {result['status']}: {result.get('error')}"
            assert result["summary"]["confirmedCount"] == 300 and result["summary"]["failed"] == 0
            return {"login": "pass", "dataset": "pass", "networks": ["local", "delay20", "limited"], "confirmed_messages": 300, "status": "pass"}
        time.sleep(2)
    raise RuntimeError("Portable experiment did not complete within 240 seconds")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(reuse_only=args.reuse_only)))


if __name__ == "__main__":
    main()
