"""Exercise the verified Reference combinations through real curl/Nginx."""

from __future__ import annotations

import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from profiles.tls.backends import reference

from .build import RUNTIME, digest
from .handshake import LEGACY_OPENSSL, Backend


def application_pair(group: str, code: int, signature: dict, certs: Path, folder: Path, *, backend: Backend = LEGACY_OPENSSL) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "logs").mkdir()
    (folder / "www").mkdir()
    (folder / "www/probe.txt").write_text("reference-tls-ok\n")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    conf, access = folder / "nginx.conf", folder / "access.jsonl"
    conf.write_text(f'''daemon off;
master_process off;
pid "{folder}/nginx.pid";
error_log "{folder}/error.log";
events {{ worker_connections 16; }}
http {{
log_format probe escape=json '{{"group":"$ssl_curve","protocol":"$ssl_protocol","reused":"$ssl_session_reused","status":$status}}';
access_log "{access}" probe;
server {{
    listen 127.0.0.1:{port} ssl;
    server_name localhost;
    ssl_protocols TLSv1.3;
    ssl_conf_command SignatureAlgorithms {signature["tls_name"]};
    ssl_ecdh_curve {group};
    ssl_certificate "{certs}/leaf.pem";
    ssl_certificate_key "{certs}/leaf.key";
    ssl_session_cache off;
    ssl_session_tickets off;
    ssl_early_data off;
    location / {{ root "{folder}/www"; }}
}}
}}
''')
    process = None
    try:
        args = [str(backend.prefix() / "nginx/sbin/nginx"), "-p", str(folder), "-c", str(conf)]
        checked = subprocess.run([*args, "-t"], env=backend.environment(), capture_output=True, timeout=30)
        if checked.returncode:
            raise RuntimeError(checked.stderr.decode(errors="replace")[-1200:])
        process = subprocess.Popen(args, env=backend.environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Reference test Nginx exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.03)
        response = subprocess.run(
            [
                str(backend.prefix() / "bin/curl"),
                "-q",
                "--http1.1",
                "--noproxy",
                "*",
                "--silent",
                "--show-error",
                "--fail",
                "--tlsv1.3",
                "--tls-max",
                "1.3",
                "--curves",
                group,
                "--cacert",
                str(certs / "ca.pem"),
                "--resolve",
                f"localhost:{port}:127.0.0.1",
                "--max-time",
                "30",
                f"https://localhost:{port}/probe.txt",
            ],
            env=backend.environment(),
            capture_output=True,
            timeout=35,
        )
        if response.returncode or response.stdout != b"reference-tls-ok\n":
            raise RuntimeError(response.stderr.decode(errors="replace")[-1200:])
        row = json.loads(access.read_text().splitlines()[-1])
        if row["protocol"] != "TLSv1.3" or row["reused"] != "." or row["status"] != 200 or row["group"].lower() not in {group.lower(), f"0x{code:04x}"}:
            raise RuntimeError("Unexpected Nginx negotiated TLS metadata: " + json.dumps(row))
        return {
            "group": group,
            "signature_id": signature["id"],
            "status": "pass",
            "actual_group": row["group"],
            "ca_hostname_verified": True,
            "session_reuse": False,
            "curl_nginx_application_data": True,
        }
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def probe() -> dict:
    handshake_path = RUNTIME / "handshake-report.json"
    handshakes = json.loads(handshake_path.read_text())
    build_path = RUNTIME / "provider-build-report.json"
    build = json.loads(build_path.read_text())
    if handshakes["provider_build_sha256"] != digest(build_path):
        raise RuntimeError("TLS provider changed after the handshake verification")
    rows = {row["id"]: row for row in build["algorithms"]}
    root = Path(handshakes["probe_directory"])
    result = {"schema": "tls-reference-application-1", "handshake_report_sha256": digest(handshake_path), "results": [], "failures": []}
    available = set()
    codes = {row["tls_name"]: row["code_point"] for row in rows.values() if row["kind"] == "kem"}
    codes.update({value[0]: value[1] for value in reference.HYBRID_GROUPS.values()})
    for proof in handshakes["results"]:
        group, signature = proof["group"], rows[proof["signature_id"]]
        folder = Path(tempfile.mkdtemp(prefix="ngcc-reference-application-"))
        try:
            value = application_pair(group, codes[group], signature, root / signature["tls_name"], folder)
            result["results"].append({**value, "kem_id": proof.get("kem_id")})
            if proof.get("standard") is None:
                available.add(proof.get("kem_id", signature["id"]))
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            result["failures"].append({
                "id": proof.get("kem_id", group if proof.get("standard") else signature["id"]),
                "kind": "hybrid" if proof.get("standard") else "kem" if proof.get("kem_id") else "signature",
                "group": group,
                "signature_id": signature["id"],
                "reason": str(error),
                "log_directory": str(folder),
            })
    result["application_available_ids"] = sorted(available)
    application_path = RUNTIME / "application-report.json"
    application_path.write_text(json.dumps(result, indent=2) + "\n")
    validation = {
        "schema": "tls-reference-validation-1",
        "backend_id": reference.BACKEND_ID,
        "reports": {path.name: digest(path) for path in (build_path, handshake_path, application_path)},
        "tls_available_ids": sorted(set(build["tls_available_ids"]) & available),
        "failures": [*handshakes["failures"], *result["failures"]],
    }
    (RUNTIME / "validation-report.json").write_text(json.dumps(validation, indent=2) + "\n")
    return result


if __name__ == "__main__":
    result = probe()
    print(json.dumps({"passed": len(result["results"]), "failures": result["failures"]}, indent=2))
