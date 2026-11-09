"""Real managed worker + TLS + production ASGI Receiver in isolated file storage."""

from __future__ import annotations

import json
import secrets
import tempfile
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.business.pqc.benchmark_api import receiver
from benchmark import engine, menu, qualification
from benchmark.qualification import status as qualification_status
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import canonical, parse_draft
from benchmark.workloads import WORKLOAD_PROFILES
from profiles.tls import benchmark_gateway as gateway
from tests.benchmark.test_fixed_workloads import financial_items
from worker.pqc import lease


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", default="oqs-reference", choices=["oqs-reference", "tongsuo", "openhitls"])
    args = parser.parse_args()
    backend = args.backend
    shared_proofs = Store()
    pair = next(row for row in gateway.registry(backend) if row["key_establishment_id"] == "ke-nist-mlkem768" and row["tls_authentication_id"] == "auth-nist-mldsa65" and row["tls_mode"] == "pure_pqc")
    for identity in WORKLOAD_PROFILES:
        if not qualification_status(backend, pair["id"], identity)["available"]:
            raise RuntimeError("Qualify the selected backend/workload before managed acceptance")
    output = Path(".runtime/fixed-workloads/engine") / backend
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory(prefix="ngcc-fixed-engine-") as temporary, ExitStack() as stack:
        store = Store(Path(temporary))
        runtime = Path(temporary) / "tls"
        runtime.mkdir(mode=0o700)
        stack.enter_context(patch.object(gateway.base, "RUNTIME", runtime))
        stack.enter_context(patch.object(lease.files, "RUNTIME", runtime))
        stack.enter_context(patch.object(lease.files, "RUNS", runtime / "runs"))
        stack.enter_context(patch("benchmark.store.Store", return_value=store))
        stack.enter_context(patch.object(qualification, "Store", return_value=shared_proofs))
        stack.enter_context(patch.object(receiver, "Store", return_value=store))
        auth, token = runtime / "client.headers", runtime / "gateway.token"
        auth.write_text("Authorization: Bearer " + secrets.token_urlsafe(48) + "\n")
        token.write_text(secrets.token_urlsafe(48))
        for path in (auth, token):
            path.chmod(0o600)
        stack.enter_context(patch.object(gateway.base, "credential_files", return_value=(auth, token)))
        stack.enter_context(patch("benchmark.network.capability", return_value={"available": False}))
        application = FastAPI()
        application.include_router(receiver.router)
        client = stack.enter_context(TestClient(receiver.ReceiverBoundary(application), client=("127.0.0.1", 1)))

        class Bridge(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                response = client.post(self.path, headers=dict(self.headers), content=self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(response.status_code)
                for key, value in response.headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(response.content)

            def log_message(self, *_args: object) -> None:
                pass

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Bridge)
        Thread(target=upstream.serve_forever, daemon=True).start()
        stack.callback(upstream.server_close)
        stack.callback(upstream.shutdown)
        original_configuration = gateway.namespace_configuration

        def isolated_configuration(group_id: str, *, namespaced: bool) -> bytes:
            raw = original_configuration(group_id, namespaced=namespaced)
            if backend == "openhitls":
                document = json.loads(raw)
                document["upstream_port"] = upstream.server_port
                return canonical(document)
            return raw.replace(b"http://127.0.0.1:20999", f"http://127.0.0.1:{upstream.server_port}".encode())

        stack.enter_context(patch.object(gateway, "namespace_configuration", isolated_configuration))
        for identity in WORKLOAD_PROFILES:
            metadata = store.create_dataset("fixture", items=financial_items(identity), workload_profile_id=identity)
            draft = parse_draft({
                "spec_version": "bench-4",
                "workload_profile_id": identity,
                "dataset": {"source": "existing", "dataset_id": metadata["dataset_id"]},
                "tls_backend_id": backend,
                "tls_mode": "pure_pqc",
                "classical_group": None,
                "security_level": 0,
                "key_establishment_ids": [pair["key_establishment_id"]],
                "tls_authentication_ids": [pair["tls_authentication_id"]],
                "network_profile_ids": ["local"],
                "repetitions": 1,
            })
            accepted = store.submit("fixture", str(uuid4()), draft, menu.plan(draft), {"validation": "pending", "method": draft.method})
            group_id = accepted["group_id"]
            with lease.SingleWorkerLease() as owner:
                owner.begin(group_id, kind="benchmark")
                summary = engine.execute_group(group_id, lambda: False, store=store, process_observer=owner.observe, managed_gateway=True)
                owner.clear()
            config = store.group_config("fixture", group_id)
            samples = store.samples(group_id)
            state = store.read_json(store.group_path(group_id) / "status.json")
            result = {
                "backend_id": backend,
                "workload_profile_id": identity,
                "run_id": group_id,
                "status": "PASS" if state["status"] == "completed" and summary["success"] == 1 and summary["confirmed_count"] == config["workload_profile"]["item_count"] else "FAIL",
                "confirmed_count": summary["confirmed_count"],
                "completed_requests": summary["completed_requests"],
                "error": state.get("error"),
            }
            cases = [{**case, "summary": summarize(config, samples), "signature_label": pair["tls_authentication_id"], "kem_label": pair["expected_group"]} for case in config["cases"]]
            (output / (group_id + ".json")).write_bytes(canonical({"group": {**state, "config": config, "summary": summary, "cases": cases}, "samples": samples}))
            (output / (group_id + "-access.jsonl")).write_bytes(store.read(store.group_path(group_id) / "network/access.jsonl", 32 * 1024 * 1024))
            results.append(result)
            print(json.dumps(result), flush=True)
    (output / "result.json").write_bytes(canonical({"kind": "managed_worker_real_tls_production_receiver", "results": results}))
    if any(row["status"] != "PASS" for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
