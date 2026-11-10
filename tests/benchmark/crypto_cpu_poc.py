"""Isolated, real curl/OpenSSL handshakes; no managed service or business API."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from benchmark.crypto_cpu import FIELDS, HYBRID_FIELDS, connection_cpu
from benchmark.stage_trace import build_trace
from native.platform_support import loader_environment
from profiles.tls import benchmark_gateway as gateway
from profiles.tls import reference_materials

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / ".runtime/results-cpu-poc"


def probe(profile: dict) -> dict:
    expected = {**HYBRID_FIELDS, **{key: value for key, value in FIELDS.items() if key.startswith("tls_")}} if profile.get("tls_mode") == "hybrid" else FIELDS
    directory = OUTPUT / profile["id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "logs").mkdir(exist_ok=True)
    (directory / "index.html").write_text("cpu-poc")
    backend = profile["tls_backend_id"]
    prefix = gateway.runtime_binary("bin/openssl", backend).parent.parent
    build_trace(directory, prefix, hitls=False)
    environment = gateway.process_environment(profile["id"])
    environment = loader_environment(environment, preload=directory / "stage-timing.so")
    cert, key = reference_materials.paths(profile["tls_authentication_id"], backend)
    ca = reference_materials.ca_file(profile["tls_authentication_id"], backend)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    configuration = directory / "nginx.conf"
    configuration.write_text(f'''daemon off;
master_process off;
pid "{directory}/nginx.pid";
error_log stderr info;
events {{ worker_connections 128; }}
http {{ access_log off; server {{
listen 127.0.0.1:{port} ssl;
ssl_certificate "{cert}";
ssl_certificate_key "{key}";
ssl_protocols TLSv1.3;
ssl_ecdh_curve {profile["expected_group"]};
ssl_conf_command SignatureAlgorithms {profile["signature_scheme"]};
ssl_session_cache off;
ssl_session_tickets off;
location / {{ root "{directory}"; }}
}} }}
''')
    command = [str(prefix / "nginx/sbin/nginx"), "-p", str(directory) + "/", "-c", str(configuration)]
    with (directory / "server.log").open("wb") as log:
        server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log, env=environment)
        try:
            deadline = time.monotonic() + 10
            while True:
                if server.poll() is not None:
                    raise RuntimeError("Isolated TLS server exited")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError("Isolated TLS server did not start") from None
                    time.sleep(0.05)

            def request(index: int, fail: bool = False) -> tuple[dict, subprocess.CompletedProcess]:
                packet = {"group_id": "isolated-poc", "case_id": profile["id"], "repeat_index": index, "request_id": str(uuid4())}
                args = [
                    str(prefix / "bin/curl"),
                    "--silent",
                    "--show-error",
                    "--no-sessionid",
                    "--noproxy",
                    "*",
                    "--cacert",
                    str(ca),
                    "--curves",
                    "X25519" if fail else profile["expected_group"],
                    "--tlsv1.3",
                    "--tls-max",
                    "1.3",
                    "--max-time",
                    "15",
                    f"https://localhost:{port}/",
                ]
                return packet, subprocess.run(args, capture_output=True, env=environment, timeout=20)

            with ThreadPoolExecutor(max_workers=4) as pool:
                observations = list(pool.map(request, range(1, 5)))
            peer = (directory / "server.log").read_bytes()
            traces = []
            for packet, client in observations:
                if client.returncode or client.stdout != b"cpu-poc":
                    raise RuntimeError(f"Real curl TLS request failed ({client.returncode}): " + client.stderr.decode(errors="replace")[-1500:])
                trace = connection_cpu(client.stderr, peer, packet, profile)
                if trace["trace_status"] != "verified" or any(trace[role].get(key) is None for key, (role, _) in expected.items()):
                    raise RuntimeError("CPU trace unavailable: " + json.dumps(trace))
                traces.append(trace)
            assert len({trace["handshake_trace_id"] for trace in traces}) == 4
            failed_packet, failed_client = request(5, fail=True)
            assert failed_client.returncode != 0
            failed = connection_cpu(failed_client.stderr, (directory / "server.log").read_bytes(), failed_packet, profile)
            assert failed["trace_status"] != "verified"
            retry_packet, retry_client = request(6)
            assert retry_client.returncode == 0
            retried = connection_cpu(retry_client.stderr, (directory / "server.log").read_bytes(), retry_packet, profile)
            assert retried["trace_status"] == "verified" and all(retried[role].get(key) is not None for key, (role, _) in expected.items())
            assert retried["handshake_trace_id"] not in {trace["handshake_trace_id"] for trace in traces}
            # A peer that accepts TCP but never completes TLS creates no CPU sample.
            with socket.socket() as stalled:
                stalled.bind(("127.0.0.1", 0))
                stalled.listen(1)
                timed = subprocess.run(
                    [str(prefix / "bin/curl"), "--silent", "--noproxy", "*", "--max-time", "0.1", f"https://127.0.0.1:{stalled.getsockname()[1]}/"], capture_output=True, env=environment, timeout=5
                )
                assert timed.returncode == 28
                timeout_trace = connection_cpu(timed.stderr, peer, {**retry_packet, "request_id": str(uuid4())}, profile)
                assert timeout_trace["trace_status"] != "verified"
            return {
                "profile": profile,
                "connections": traces + [retried],
                "concurrent_clients": 4,
                "all_five_operations": True,
                "failure_trace_status": failed["trace_status"],
                "timeout_trace_status": timeout_trace["trace_status"],
                "fresh_retry_verified": True,
            }
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def main() -> None:
    if os.name != "posix":
        raise RuntimeError("Run the C instrumentation PoC in WSL/Linux")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    rows = [row for row in gateway.registry("oqs-reference") if row.get("tls_mode") == "pure_pqc"]
    nist = next(row for row in rows if row["key_establishment_id"] == "ke-nist-mlkem512" and row["tls_authentication_id"] == "auth-nist-mldsa44")
    ngcc = next(row for row in rows if row["key_establishment_id"] == "ke-ngcc-aigis-enc-plus-i-sha3" and row["tls_authentication_id"] == "auth-ngcc-aigis-sig-plus-i-sha3")
    results = [probe(profile) for profile in (nist, ngcc)]
    calibration = OUTPUT / "clock-overhead"
    subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", str(ROOT / "tests/benchmark/cpu_clock_overhead.c"), "-o", str(calibration)], check=True)
    overhead = json.loads(subprocess.check_output([str(calibration)]))
    report = {
        "passed": True,
        "isolated": True,
        "business_api_calls": 0,
        "clock": "CLOCK_THREAD_CPUTIME_ID",
        "scope": "evp_operation_boundary",
        "timer_overhead": overhead,
        "metrics": list(FIELDS),
        "results": results,
    }
    (OUTPUT / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"passed": True, "profiles": [row["profile"]["id"] for row in results], "connections": 10, "timer_overhead": overhead, "output": str(OUTPUT / "result.json")}))


if __name__ == "__main__":
    main()
