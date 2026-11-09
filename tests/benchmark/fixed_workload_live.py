"""Isolated real TLS acceptance. Synthetic HTTP receiver, real gateway/library/bytes.

No existing application server is stopped, restarted, or queried. This does not
claim a live FastAPI/UI acceptance; the production receiver contract is reused.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from benchmark import cycle_protocol
from benchmark.cycles import run_case
from benchmark.qualification import record_failure, record_pass
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import canonical, digest
from benchmark.workloads import WORKLOAD_PROFILES
from native.core.process_control import stop_group
from profiles.tls import benchmark_gateway as gateway
from profiles.tls.backends import registered
from tests.benchmark.test_fixed_workloads import financial_items
from tools.contracts.errors import ContractError


def available_port(port: int) -> bool:
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


class Receiver(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store: Store
    credential_paths: tuple

    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        try:
            scope = {"client": ("127.0.0.1", 0), "headers": [(name.lower().encode(), value.encode()) for name, value in self.headers.items()]}
            trusted = gateway.authenticate_scope(scope, credential_paths=self.credential_paths)
            size = int(self.headers["Content-Length"])
            if not 0 < size < 1024 * 1024:
                raise ValueError("Invalid body size")
            packet = json.loads(self.rfile.read(size))
            result = cycle_protocol.receive(self.store, packet, trusted.profile_id)
            # Same application envelope, with exact original snake-case values.
            body = canonical({"code": "0000", "msg": "success", "data": result})
            self.send_response(200)
            for key, name in (("group_id", "Group-ID"), ("case_id", "Case-ID"), ("repeat_index", "Repeat-Index"), ("request_id", "Client-Request-ID")):
                self.send_header("X-Bench-" + name, str(packet[key]))
        except Exception as error:
            body = canonical({"code": "4400", "data": {"message": str(error)}})
            self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run(store: Store, row: dict, workload_id: str, server_port: int) -> dict:
    group_id, case_id = str(uuid4()), str(uuid4())
    backend_id = row.get("tls_backend_id", "oqs-reference")
    owner = "fixed-acceptance"
    gateway.prepare_selected_authentication(row["tls_authentication_id"], backend_id)
    items = financial_items(workload_id)
    metadata = store.create_dataset(owner, items=items, name="Fixed TLS acceptance (synthetic)", workload_profile_id=workload_id)
    case = {
        "case_id": case_id,
        "ordinal": 1,
        **{name: row[name] for name in ("key_establishment_id", "tls_authentication_id")},
        "tls_profile_id": row["id"],
        "network_profile_id": "local",
        "network_profile": {"id": "local", "topology": "loopback-v1"},
    }
    config = {
        "group_id": group_id,
        "owner_id": owner,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "draft": {"spec_version": "bench-4", "tls_backend_id": backend_id, "tls_mode": row.get("tls_mode", "hybrid"), "repetitions": 1, "workload_profile_id": workload_id},
        "dataset": metadata,
        "cases": [case],
        "workload_profile": WORKLOAD_PROFILES[workload_id].snapshot(),
        "planned_repeats": 1,
        "method": "tls-business-cycle-v1",
        "environment": {"acceptance": "isolated_real_tls_synthetic_receiver"},
    }
    config["draft"].update(
        dataset={"source": "existing", "dataset_id": metadata["dataset_id"]},
        key_establishment_ids=[row["key_establishment_id"]],
        tls_authentication_ids=[row["tls_authentication_id"]],
        network_profile_ids=["local"],
        security_level=0,
        classical_group=row.get("classical_group"),
    )
    config.update(planned_messages=len(items), planned_requests=WORKLOAD_PROFILES[workload_id].request_count)
    root = store.group_path(group_id)
    store.write_json(root / "config.json", config)
    store.write_json(root / "status.json", {"status": "running", "cancel_requested": False})
    network = root / "network"
    store.directory(network)
    store.directory(network / "client-body")
    for name in ("access.jsonl", "error.log"):
        store.write(network / name, b"")
    raw = gateway.namespace_configuration(group_id, namespaced=False)
    if backend_id == "openhitls":
        document = json.loads(raw)
        document["upstream_port"] = server_port
        raw = canonical(document)
    else:
        raw = raw.replace(b"http://127.0.0.1:20999", f"http://127.0.0.1:{server_port}".encode())
    config_path = network / gateway.config_name(backend_id)
    store.write(config_path, raw)
    if backend_id == "openhitls":
        from native.tls_hitls.transport import server_command

        command = server_command(config_path)
    else:
        command = [str(gateway.runtime_binary("nginx/sbin/nginx", backend_id)), "-p", str(network) + "/", "-c", str(config_path)]
    with (network / "error.log").open("ab") as diagnostic:
        process = subprocess.Popen(command, cwd=gateway.ROOT, env=gateway.server_environment(backend_id), stdin=subprocess.DEVNULL, stdout=diagnostic, stderr=diagnostic, start_new_session=True)
    lease = SimpleNamespace(root=network, group_id=group_id, namespaced=False, process=process)

    def probe_command(profile_id, argv):
        return subprocess.run(argv, cwd=gateway.ROOT, env=gateway.process_environment(profile_id), capture_output=True, timeout=30)

    lease.probe = probe_command
    try:
        deadline = time.monotonic() + 15
        while available_port(row["port"]):
            if process.poll() is not None or time.monotonic() >= deadline:
                raise ContractError("PROFILE_UNVERIFIED", "Isolated gateway did not start")
            time.sleep(0.05)
        gateway.probe(row["id"], force=True, group_id=group_id, experiment_gateway=lease)
        profile = gateway.resolve_profile(row["id"], group_id=group_id)
        case["tls_profile"] = profile
        store.write_json(root / "config.json", config)
        context = {
            "group_id": group_id,
            "case_id": case_id,
            "owner_id": owner,
            "method": config["method"],
            "dataset_digest": metadata["dataset_digest"],
            "config_digest": digest({"dataset_digest": metadata["dataset_digest"], "tls_profile": profile, "workload": config["workload_profile"]}),
            "tls_profile_id": row["id"],
            "payload_digests": [hashlib.sha256(item).hexdigest() for item in items],
            "repetitions": 1,
        }
        store.write_json(root / "cases" / case_id / "context.json", context)
        samples = run_case(store, config, case, context, items, lease, lambda: False)
        sample = samples[0]
        store.update_status(group_id, status="completed" if sample["status"] == "success" else "failed")
        if sample["status"] == "success":
            record_pass(store, backend_id, row["id"], sample)
        summary = summarize(config, samples)
        output = Path(".runtime/fixed-workloads/runs")
        output.mkdir(parents=True, exist_ok=True)
        case.update(summary=summary, signature_label=row["tls_authentication_id"], kem_label=row["expected_group"])
        group = {
            "group_id": group_id,
            "config": config,
            "status": "completed" if sample["status"] == "success" else "completed_with_failures",
            "error": None,
            "cancel_requested": False,
            "summary": summary,
            "cases": [case],
            "progress": {"phase": "completed", "percent": 100, "completed_repeats": int(sample["status"] == "success"), "total_repeats": 1},
            "updated_at": sample["started_at"],
        }
        (output / (group_id + ".json")).write_bytes(canonical({"group": group, "samples": samples}))
        return {
            "backend_id": backend_id,
            "tls_profile_id": row["id"],
            "workload_profile_id": workload_id,
            "status": "PASS" if sample["status"] == "success" else "FAIL",
            "run_id": group_id,
            "dataset_digest": metadata["dataset_digest"],
            "confirmed_count": sample["confirmed_count"],
            "completed_requests": sample["completed_requests"],
            "skipped_requests": sample["skipped_requests"],
            "connection_evidence": sample["connection_evidence"],
            "error": sample["error"],
        }
    finally:
        stop_group(process, kind="acceptance-gateway")


def serve_receiver(ready) -> None:
    Receiver.store = Store()
    Receiver.credential_paths = gateway.prepare_receiver()
    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
        ready.send(server.server_port)
        ready.close()
        server.serve_forever()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["all", *registered()], default="all")
    parser.add_argument("--workload", choices=["all", *WORKLOAD_PROFILES], default="all")
    parser.add_argument("--mode", choices=["pure_pqc", "hybrid"], default="pure_pqc")
    args = parser.parse_args()
    store = Store()
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    server = context.Process(target=serve_receiver, args=(writer,), daemon=True)
    server.start()
    writer.close()
    if not reader.poll(60):
        server.terminate()
        server.join(10)
        raise RuntimeError("Isolated receiver did not prepare its catalog")
    server_port = reader.recv()
    reader.close()
    results = []
    try:
        for backend_id in registered():
            if args.backend not in {"all", backend_id}:
                continue
            rows = gateway.registry(backend_id)
            selected = next(
                (
                    row
                    for row in rows
                    if row.get("reference") and row["key_establishment_id"] == "ke-nist-mlkem768" and row["tls_authentication_id"] == "auth-nist-mldsa65" and row.get("tls_mode") == args.mode
                ),
                None,
            )
            if selected is None:
                selected = next((row for row in rows if row.get("reference") and row.get("tls_mode") == args.mode), None)
            for workload_id in WORKLOAD_PROFILES:
                if args.workload not in {"all", workload_id}:
                    continue
                if selected is None or not available_port(selected["port"]):
                    result = {"backend_id": backend_id, "workload_profile_id": workload_id, "status": "NOT_RUN", "reason": "No registered representative binding or its port is already owned"}
                else:
                    try:
                        result = run(store, selected, workload_id, server_port)
                    except Exception as error:
                        result = {"backend_id": backend_id, "workload_profile_id": workload_id, "status": "FAIL", "reason": str(error)}
                results.append(result)
                if selected is not None and result["status"] == "FAIL":
                    record_failure(store, backend_id, selected["id"], workload_id, result.get("reason") or (result.get("error") or {}).get("message", "Fixed workload acceptance failed"))
                print(json.dumps(result), flush=True)
    finally:
        server.terminate()
        server.join(10)
    output = Path(".runtime/fixed-workloads")
    output.mkdir(exist_ok=True)
    report = {"kind": "real_tls_synthetic_receiver", "mode": args.mode, "results": results}
    (output / f"acceptance-{args.backend}-{args.mode}-{args.workload}.json").write_bytes(canonical(report))
    (output / "acceptance.json").write_bytes(canonical(report))
    if any(result["status"] == "FAIL" for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
