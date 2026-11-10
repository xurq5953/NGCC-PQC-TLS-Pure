"""Small real F02 authenticated run on the existing bound instance."""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from uuid import uuid4

from native.platform_support import IS_MACOS
from profiles.tls.gateway import RUNTIME
from tools.contracts.boundary import normalize_control

ROOT = "/api/pqc/v1/bench"
ORIGIN = "http://127.0.0.1:19528"
TERMINAL = {"completed", "completed_with_failures", "failed", "cancelled", "interrupted"}


class Client:
    def __init__(self) -> None:
        self.token = ""
        if IS_MACOS:
            from deploy.portable.runtime import PRIVATE, read_private

            credentials = json.loads(read_private(PRIVATE / "login.json"))
        else:
            from worker.pqc.runtime import bank

            credentials = json.loads(bank.read(RUNTIME / "application-p10-main/actor.json"))
        data = self.call("POST", "/api/v1/auth/login", {"userName": credentials["username"], "password": credentials["password"]})
        credentials.clear()
        self.token = data["token"]

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(ORIGIN + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                status, raw = response.status, response.read(16 * 1024 * 1024 + 1)
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise RuntimeError("Bounded benchmark response exceeded its limit")
        value = json.loads(raw)
        if value.get("code") != "0000":
            safe = value.get("data") or {}
            raise RuntimeError(f"Control refused HTTP {status}: {safe.get('errorCode', value.get('code'))} {value.get('msg')}")
        return normalize_control(status, value)

    def wait(self, group_id: str) -> dict:
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            value = self.call("GET", ROOT + "/experiments/" + group_id)
            if value["status"] in TERMINAL:
                return value
            time.sleep(1.1)
        raise RuntimeError("Benchmark did not reach its own terminal boundary")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancel", action="store_true")
    args = parser.parse_args()
    client = Client()
    options = client.call("GET", ROOT + "/options")
    signature = next(
        row["selection"] for row in options["signatures"] if row["selection"]["algorithm_id"] == "ml-dsa" and row["selection"]["parameter_set_id"] == "65" and row["capability"]["available"]
    )
    unavailable = [{key: row.get(key) for key in ("id", "reason_code", "reason")} for row in options["bindings"] if not row["available"]]
    if unavailable:
        raise RuntimeError("Bindings unavailable: " + json.dumps(unavailable))
    draft = {
        "spec_version": "bench-1",
        "dataset": {"source": "auto", "dataset_id": None},
        "message_signatures": [signature],
        "key_establishment_ids": ["ke-x25519", "ke-x25519-mlkem768"],
        "tls_authentication_ids": ["auth-ecdsa-p256"],
        "network_profile_ids": ["local"],
        "repetitions": 100 if args.cancel else 5,
    }
    count = client.call("GET", ROOT + "/datasets")["total"]
    preview = client.call("POST", ROOT + "/preview", draft)
    assert client.call("GET", ROOT + "/datasets")["total"] == count
    request = {"client_request_id": str(uuid4()), "draft": draft}
    admitted = client.call("POST", ROOT + "/experiments", request)
    group_id = admitted["group_id"]
    assert client.call("POST", ROOT + "/experiments", request)["group_id"] == group_id
    assert client.call("GET", ROOT + "/datasets")["total"] == count + 1
    if args.cancel:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            value = client.call("GET", ROOT + "/experiments/" + group_id)
            if value["started_repeats"]:
                break
            time.sleep(1.1)
        client.call("POST", ROOT + "/experiments/" + group_id + "/cancel", {})
    group = client.wait(group_id)
    samples = client.call("GET", ROOT + "/experiments/" + group_id + "/samples?page_size=100")["items"]
    if args.cancel:
        assert group["status"] == "cancelled", group.get("error")
        assert len(samples) < preview["planned_repeats"]
        assert group["summary"]["not_run"] == preview["planned_repeats"] - len(samples)
    else:
        assert group["status"] == "completed", group.get("error")
        assert len(group["cases"]) == 2 and len(samples) == 10
        assert all(row["status"] == "success" and row["confirmed_count"] == 100 for row in samples)
        assert {row["tls_evidence"]["actual_group"] for row in samples} == {"X25519", "X25519MLKEM768"}
        assert len({row["request_id"] for row in samples}) == 10
    print(
        json.dumps(
            {
                "group_id": group_id,
                "status": group["status"],
                "summary": group["summary"],
                "actual_groups": sorted({row["tls_evidence"]["actual_group"] for row in samples if row.get("tls_evidence")}),
                "sample_count": len(samples),
                "preview_read_only": True,
                "submission_idempotent": True,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
