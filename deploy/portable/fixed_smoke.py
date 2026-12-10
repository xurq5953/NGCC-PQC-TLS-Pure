"""Real operator/API/worker smoke against a newly created portable instance."""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

from benchmark.workloads import PRESETS, Workload
from profiles.tls.benchmark_gateway import registry
from tools.contracts.boundary import normalize_control

from .runtime import PRIVATE, WEB_PORT, read_private


def run() -> dict:
    token = ""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}" + path, data=None if body is None else json.dumps(body).encode(), headers=headers, method=method)
        with opener.open(request, timeout=90) as response:
            value = json.load(response)
            if value.get("code") != "0000":
                raise RuntimeError(f"{method} {path}: " + json.dumps(value, ensure_ascii=False)[:2000])
            return normalize_control(response.status, value)

    login = json.loads(read_private(PRIVATE / "login.json"))
    token = call("POST", "/api/v1/auth/login", {"userName": login["username"], "password": login["password"]})["token"]
    root = "/api/pqc/v1/bench"
    workloads = {**PRESETS, "custom": Workload(17, 101, 1, "fixed_keepalive_pool", 2)}
    results = []
    for backend, mode in (("oqs-reference", "pure_pqc"), ("tongsuo", "pure_pqc"), ("openhitls", "pure_pqc"), ("oqs-reference", "hybrid")):
        pair = next(row for row in registry(backend) if row["key_establishment_id"] == "ke-nist-mlkem768" and row["tls_authentication_id"] == "auth-nist-mldsa65" and row["tls_mode"] == mode)
        for identity, profile in workloads.items():
            draft = {
                "spec_version": "tls-benchmark-v1",
                "sampling_policy": "planned_cycles",
                "workload": profile.parameters(),
                "dataset": {"source": "auto", "dataset_id": None},
                "key_establishment_ids": [pair["key_establishment_id"]],
                "tls_authentication_ids": [pair["tls_authentication_id"]],
                "network_profile_ids": ["local"],
                "repetitions": 1,
                "tls_backend_id": backend,
                "tls_mode": mode,
                "classical_group": pair.get("classical_group"),
                "security_level": 0,
            }
            preview = call("POST", root + "/preview", draft)
            assert preview["planned_messages"] == profile.item_count and preview["planned_requests"] == profile.request_count
            accepted = call("POST", root + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})
            identifier = accepted["group_id"]
            deadline = time.monotonic() + 240
            while True:
                group = call("GET", root + "/experiments/" + identifier)
                if group["status"] in {"completed", "completed_with_failures", "failed", "cancelled", "interrupted"}:
                    break
                assert time.monotonic() < deadline, "Fixed API smoke exceeded deadline"
                time.sleep(1)
            assert group["status"] == "completed", group.get("error") or group["summary"]
            assert group["summary"]["confirmed_count"] == profile.item_count
            assert group["summary"]["completed_requests"] == profile.request_count
            samples = call("GET", root + "/experiments/" + identifier + "/samples")["items"]
            assert len(samples) == 1 and samples[0]["status"] == "success"
            assert samples[0]["initial_connections"] == profile.pool_size and samples[0]["reconnections"] == 0
            exported = call("GET", root + "/experiments/" + identifier + "?representation=json")
            assert exported["content"] and samples[0]["transfer_qualification"]["status"] == "PASS"
            result = {
                "backend_id": backend,
                "mode": mode,
                "workload_profile_id": identity,
                "group_id": identifier,
                "confirmed_count": profile.item_count,
                "completed_requests": profile.request_count,
                "initial_connections": profile.pool_size,
                "dataset_digest": group["config"]["dataset"]["dataset_digest"],
                "status": "PASS",
            }
            results.append(result)
            print(json.dumps(result), flush=True)
    reserved_ports = Path("/proc/sys/net/ipv4/ip_local_reserved_ports").read_text().strip()
    assert reserved_ports == "28000-39999"
    report = {"kind": "fresh_operator_real_api_worker_tls", "passed": True, "results": results, "reserved_tls_listener_ports": reserved_ports}
    (PRIVATE / "fixed-smoke-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    run()
