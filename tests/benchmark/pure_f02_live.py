"""One managed test process set; no rebinding, migration, or persistent service."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from uuid import uuid4

from native.core.process_control import stop_group
from profiles.tls import benchmark_gateway as gateway
from tests.benchmark import run_f02_live as live
from tests.benchmark.payment_import_blocker import assert_clean, configure_bound_test_process, install

ROOT = gateway.ROOT


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--authentication-id", choices=("auth-ecdsa-p256", "auth-mldsa65"), default="auth-ecdsa-p256")
    authentication_id = parser.parse_args().authentication_id
    install()
    configure_bound_test_process()
    from benchmark.engine import execute_group
    from benchmark.store import Store
    from worker.pqc.lease import SingleWorkerLease

    store = Store()
    store.write_json(store.path("pure-receiver-import-audit.json"), {"forbidden_modules": 0, "receiver_response_observed": False})
    process = None
    for port in (20999, *(row["port"] for row in gateway.registry())):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    log_path = store.path("pure-api-test.log")
    if not log_path.exists():
        store.write(log_path, b"")
    try:
        gateway.start()
        for profile in gateway.registry():
            gateway.probe(profile["id"])
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        with log_path.open("ab") as output:
            process = subprocess.Popen(
                [sys.executable, "-B", "-m", "granian", "--interface", "asgi", "--host", "127.0.0.1", "--port", "20999", "--workers", "1", "tests.benchmark.pure_entrypoint:app"],
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                start_new_session=True,
                umask=0o077,
            )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Pure test API exited; private test log retained")
            try:
                with socket.create_connection(("127.0.0.1", 20999), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("Pure test API readiness deadline exceeded")
        live.ORIGIN = "http://127.0.0.1:20999"
        client = live.Client()
        options = client.call("GET", live.ROOT + "/options")
        signature = next(
            row["selection"] for row in options["signatures"] if row["selection"]["algorithm_id"] == "ml-dsa" and row["selection"]["parameter_set_id"] == "65" and row["capability"]["available"]
        )
        draft = {
            "spec_version": "bench-1",
            "dataset": {"source": "auto", "dataset_id": None},
            "message_signatures": [signature],
            "key_establishment_ids": ["ke-x25519-mlkem768"],
            "tls_authentication_ids": [authentication_id],
            "network_profile_ids": ["local"],
            "repetitions": 1,
        }
        with store.lock():
            store.write_json(store.path("admission.json"), {"accepting": True})
        admitted = client.call("POST", live.ROOT + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})
        group_id = admitted["group_id"]
        with SingleWorkerLease() as lease:
            if lease.previous is not None:
                raise RuntimeError("Existing execution needs its original recovery")
            lease.begin(group_id, kind="benchmark")
            execute_group(group_id, lambda: False, store=store, process_observer=lease.observe)
            lease.clear()
        group = client.call("GET", live.ROOT + "/experiments/" + group_id)
        assert group["status"] == "completed", group.get("error")
        assert group["summary"]["success"] == 1 and group["summary"]["confirmed_count"] == 100
        assert_clean()
        audit = store.read_json(store.path("pure-receiver-import-audit.json"))
        assert audit["forbidden_modules"] == 0 and audit["receiver_response_observed"] is True
        print(
            json.dumps({
                "pure_group_id": group_id,
                "status": group["status"],
                "confirmed_count": 100,
                "worker_forbidden_modules": 0,
                "receiver_forbidden_modules": 0,
                "runtime_binding_unchanged": True,
                "tls_authentication_id": authentication_id,
            })
        )
    finally:
        if process is not None:
            stop_group(process, kind="pure-benchmark-test-api")
        if gateway._PROCESS is not None:
            gateway.stop()


if __name__ == "__main__":
    main()
