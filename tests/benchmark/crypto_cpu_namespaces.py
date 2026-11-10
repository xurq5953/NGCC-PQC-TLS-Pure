"""Real namespace/netem CPU checks on owned test groups; no live business reads."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from benchmark.crypto_cpu import FIELDS, HYBRID_FIELDS, read_cpu
from benchmark.network import capability, create_lease
from benchmark.store import Store
from native.platform_support import loader_environment
from profiles.tls import benchmark_gateway as gateway
from profiles.tls import reference_materials
from tools.transport.curl import _new_call_dir

OUTPUT = Path(__file__).resolve().parents[2] / ".runtime/results-cpu-namespaces.json"


def probe(profile: dict, network: str) -> dict:
    store = Store()
    group_id = str(uuid4())
    root = store.group_path(group_id)
    store.write_json(root / "config.json", {"owner_id": "cpu-namespace-fixture", "draft": {"tls_backend_id": profile["tls_backend_id"]}, "cases": [{"tls_profile_id": profile["id"]}]})
    lease = create_lease(group_id, store, namespaced=True)
    cert, key = reference_materials.paths(profile["tls_authentication_id"], profile["tls_backend_id"])
    ca = reference_materials.ca_file(profile["tls_authentication_id"], profile["tls_backend_id"])
    prefix = gateway.runtime_binary("bin/curl", profile["tls_backend_id"]).parent.parent

    def configuration(*_args: object, **_kwargs: object) -> bytes:
        return f'''daemon off;
pid "{lease.root}/nginx.pid";
error_log stderr info;
events {{ worker_connections 128; }}
http {{ access_log off; server {{
listen {lease.server_ip}:{profile["port"]} ssl;
ssl_certificate "{cert}";
ssl_certificate_key "{key}";
ssl_protocols TLSv1.3;
ssl_ecdh_curve {profile["expected_group"]};
ssl_conf_command SignatureAlgorithms {profile["signature_scheme"]};
ssl_session_cache off; ssl_session_tickets off;
location / {{ root "{lease.root}"; }}
}} }}
'''.encode()

    call = None
    process = None
    try:
        with patch.object(gateway, "namespace_configuration", configuration):
            lease.start()
        store.write(lease.root / "index.html", b"cpu-namespace-fixture")
        observation = lease.apply(network)
        call = _new_call_dir(store.root)
        for name in ("request.snapshot", "body.bin", "response.headers"):
            store.write(call / name, b"")
        args = [
            str(prefix / "bin/curl"),
            "--disable",
            "--silent",
            "--show-error",
            "--no-sessionid",
            "--noproxy",
            "*",
            "--proxy",
            "",
            "--cacert",
            str(ca),
            "--curves",
            profile["expected_group"],
            "--tlsv1.3",
            "--tls-max",
            "1.3",
            "--max-time",
            "30",
            "--resolve",
            f"localhost:{profile['port']}:{lease.server_ip}",
            "--output",
            str(call / "body.bin"),
            f"https://localhost:{profile['port']}/",
        ]
        store.write_json(call / "namespace-command.json", {"profile_id": profile["id"], "argv": args})
        packet = {"group_id": group_id, "case_id": str(uuid4()), "repeat_index": 1, "request_id": str(uuid4())}
        environment = None if lease.namespaced else loader_environment(gateway.process_environment(profile["id"]), preload=lease.root / "stage-timing.so")
        process = subprocess.Popen(lease.curl_command(call.name, profile["id"]), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)
        _, stderr = process.communicate(timeout=40)
        if process.returncode or (call / "body.bin").read_bytes() != b"cpu-namespace-fixture":
            raise RuntimeError("Namespace TLS request failed: " + stderr.decode(errors="replace")[-1000:])
        trace = read_cpu(stderr, lease.root / "error.log", packet, profile)
        expected = {**HYBRID_FIELDS, **{k: v for k, v in FIELDS.items() if k.startswith("tls_")}} if profile.get("tls_mode") == "hybrid" else FIELDS
        assert trace["trace_status"] == "verified", trace
        assert all(trace[role].get(key) is not None for key, (role, _) in expected.items()), trace
        return {"network": network, "topology": observation["topology"], "profile": profile["id"], "trace": trace, "queue_count": len(observation.get("qdiscs", observation.get("pipe_ids", [])))}
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        lease.close()
        if call is not None:
            for name in ("request.snapshot", "body.bin", "response.headers", "namespace-command.json"):
                (call / name).unlink(missing_ok=True)
            call.rmdir()


def main() -> None:
    assert capability()["available"], "Namespace helper is unavailable"
    rows = gateway.registry("oqs-reference")
    selected = [
        next(row for row in rows if row["tls_authentication_id"] == "auth-nist-mldsa44" and row["key_establishment_id"] == "ke-nist-mlkem512" and row["tls_mode"] == "pure_pqc"),
        next(
            row
            for row in rows
            if row["tls_authentication_id"] == "auth-ngcc-aigis-sig-plus-i-sha3" and row["key_establishment_id"] == "ke-ngcc-aigis-enc-plus-i-sha3" and row["tls_mode"] == "pure_pqc"
        ),
        next(row for row in rows if row["tls_authentication_id"] == "auth-nist-mldsa44" and row["expected_group"] == "X25519MLKEM768"),
    ]
    results = []
    for profile in selected:
        for network in ("local", "delay20", "limited"):
            result = probe(profile, network)
            results.append(result)
            print(json.dumps({"profile": result["profile"], "network": network, "cpu": "verified"}), flush=True)
    OUTPUT.write_text(json.dumps({"passed": True, "business_api_calls": 0, "results": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
