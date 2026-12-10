"""Run a 100-message experiment through the openHiTLS worker in isolated storage."""

import json
import secrets
import tempfile
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.business.pqc.benchmark_api import receiver
from benchmark import engine, menu, transport
from benchmark.store import Store
from benchmark.types import parse_draft
from benchmark.workloads import Workload
from profiles.tls import benchmark_gateway as gateway
from profiles.tls import reference_materials
from profiles.tls.backends import openhitls
from worker.pqc import lease


class ManagedOpenHiTLSTest(unittest.TestCase):
    def test_local_pqc_payment_batch(self) -> None:
        if not openhitls.validation():
            self.skipTest("Build and qualify openHiTLS in WSL first")
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            store = Store(root)
            runtime = root / "tls"
            runtime.mkdir(mode=0o700)
            stack.enter_context(patch.object(gateway.base, "RUNTIME", runtime))
            stack.enter_context(patch.object(lease.files, "RUNTIME", runtime))
            stack.enter_context(patch.object(lease.files, "RUNS", runtime / "runs"))
            stack.enter_context(patch("benchmark.store.Store", return_value=store))
            stack.enter_context(patch.object(receiver, "Store", return_value=store))
            stack.enter_context(patch.object(transport, "Store", return_value=store))
            stack.enter_context(patch.object(reference_materials, "MATERIALS", store.path("gateway", "reference-certificates")))
            auth, token = runtime / "client.hdr", runtime / "gateway.token"
            auth.write_text("Authorization: Bearer test-client\n")
            token.write_text(secrets.token_urlsafe(48))
            for path in (auth, token):
                path.chmod(0o600)
            stack.enter_context(patch.object(gateway.base, "credential_files", return_value=(auth, token)))
            app = FastAPI()
            app.include_router(receiver.router)
            client = stack.enter_context(TestClient(receiver.ReceiverBoundary(app), client=("127.0.0.1", 1)))

            class Receiver(BaseHTTPRequestHandler):
                def do_POST(self) -> None:
                    response = client.post(self.path, headers=dict(self.headers), content=self.rfile.read(int(self.headers["Content-Length"])))
                    self.send_response(response.status_code)
                    for key, value in response.headers.items():
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(response.content)

                def log_message(self, *_args: object) -> None:
                    pass

            upstream = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
            Thread(target=upstream.serve_forever, daemon=True).start()
            stack.callback(upstream.server_close)
            stack.callback(upstream.shutdown)
            configure = gateway.namespace_configuration

            def fixture_configuration(group_id: str, *, namespaced: bool, profile_id: str | None = None) -> bytes:
                config = json.loads(configure(group_id, namespaced=namespaced, profile_id=profile_id))
                config["upstream_port"] = upstream.server_port
                return json.dumps(config).encode()

            stack.enter_context(patch.object(gateway, "namespace_configuration", fixture_configuration))
            pair = {"key_establishment_id": "ke-nist-mlkem512", "tls_authentication_id": "auth-nist-mldsa44"}
            draft = parse_draft({
                "spec_version": "tls-benchmark-v1",
                "sampling_policy": "successful_repeats",
                "dataset": {"source": "auto", "dataset_id": None},
                "key_establishment_ids": [pair["key_establishment_id"]],
                "tls_authentication_ids": [pair["tls_authentication_id"], "auth-classic-sm2"],
                "network_profile_ids": ["local"],
                "repetitions": 1,
                "tls_backend_id": "openhitls",
                "tls_mode": "pure_pqc",
                "classical_group": None,
                "security_level": 0,
            })
            group_id = store.submit("fixture", str(uuid4()), draft, menu.plan(draft), {"validation": "pending", "method": draft.method})["group_id"]
            with lease.SingleWorkerLease() as owner:
                owner.begin(group_id, kind="benchmark")
                summary = engine.execute_group(group_id, lambda: False, store=store, process_observer=owner.observe, managed_gateway=True)
                owner.clear()
            self.assertEqual(summary["confirmed_count"], 100, store.read_json(store.group_path(group_id) / "status.json"))
            self.assertEqual(store.read_json(store.group_path(group_id) / "status.json")["status"], "completed_with_failures")
            cases = store.group_config("fixture", group_id)["cases"]
            self.assertIn("SM2", next(case["error"]["message"] for case in cases if case["tls_authentication_id"] == "auth-classic-sm2"))
            sample = store.samples(group_id)[0]
            self.assertEqual(sample["method"], "tls-benchmark-v1")
            self.assertEqual(sample["curl"]["client"], "openhitls")
            self.assertTrue(sample["tls_evidence"]["client_hostname_verified"])
            self.assertEqual(sample["tls_crypto_cpu"]["trace_status"], "verified")
            self.assertEqual(sample["tls_crypto_cpu"]["scope"], "eal_operation_boundary")
            self.assertEqual(sample["tls_crypto_cpu"]["missing_reasons"], {})
            for key in ("kem_keygen_cpu_ns", "kem_encaps_cpu_ns", "kem_decaps_cpu_ns", "tls_certverify_sign_cpu_ns", "tls_certverify_verify_cpu_ns"):
                self.assertEqual(summary["metrics"][key]["count"], 1)
                self.assertGreater(int(summary["metrics"][key]["p50"]), 0)
            point = summary["stage_breakdown"]["p50"]
            self.assertEqual(set(point["operations_ms"]), {"keygen", "sign", "verify", "encaps", "decaps"})
            self.assertTrue(all(ms > 0 for ms in point["operations_ms"].values()))
            self.assertAlmostEqual(sum(point["operations_ms"].values()) + point["other_ms"], sample["curl"]["request_total_ms"])

            transfer = parse_draft({
                **draft.to_dict(),
                "tls_authentication_ids": [pair["tls_authentication_id"]],
                "sampling_policy": "planned_cycles",
                "workload": Workload(32, 2, 1, "single_keepalive", 1).parameters(),
            })
            group_id = store.submit("fixture", str(uuid4()), transfer, menu.plan(transfer), {"validation": "pending"})["group_id"]
            with lease.SingleWorkerLease() as owner:
                owner.begin(group_id, kind="benchmark")
                summary = engine.execute_group(group_id, lambda: False, store=store, process_observer=owner.observe, managed_gateway=True)
                owner.clear()
            self.assertEqual(summary["confirmed_count"], 2, store.read_json(store.group_path(group_id) / "status.json"))
            self.assertEqual(summary["method"], "tls-benchmark-v1")
            self.assertEqual(summary["cycle_success_rate"], 1)
            [sample] = store.samples(group_id)
            self.assertEqual(sample["initial_connections"], 1)
            self.assertEqual(sample["completed_requests"], 2)
            self.assertEqual(sample["connection_evidence"][0]["request_count"], 2)
