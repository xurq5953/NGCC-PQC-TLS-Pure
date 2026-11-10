"""Real EVP and fresh TLS 1.3 probes through the project's OpenSSL/curl/Nginx.

This writes integration evidence, not the benchmark engine's 100-message
qualification. No existing service is restarted or existing CA replaced.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import ssl
import time
from pathlib import Path

from native import toolchain as subprocess

from .registry import PILOT, ROOT, RUNTIME, digest, enabled, environment

BASE = ROOT / ".runtime/crypto/install"
OPENSSL = str(BASE / "bin/openssl")


def public_trace(text: str) -> str:
    # s_client prints resumption secrets even on a fresh TLS 1.3 connection.
    return re.sub(r"(?m)^(\s*(?:Resumption PSK|Master-Key):)[^\r\n]*", r"\1 [redacted]", text)


def export_evidence(folder: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    files = {}
    for filename in ("openssl-trace.log", "curl.log"):
        source, target = folder / filename, destination / filename
        target.write_text(public_trace(source.read_text()), encoding="utf-8")
        files[filename] = {"source_sha256": digest(source), "public_sha256": digest(target)}
    (destination / "export.json").write_text(json.dumps({"redacted_fields": ["Resumption PSK", "Master-Key"], "files": files}, indent=2) + "\n")


def command(args: list[str], *, data: bytes | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=data, capture_output=True, env=environment(), timeout=timeout, umask=0o077)


def require(args: list[str]) -> bytes:
    result = command(args)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-4000:])
    return result.stdout


def materials(rows: list[dict]) -> tuple[Path, dict[str, tuple[Path, Path]]]:
    folder = RUNTIME / "test-certificates"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    ca, ca_key = folder / "ca.pem", folder / "ca.key"
    if not ca.exists():
        require([
            OPENSSL,
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-noenc",
            "-keyout",
            str(ca_key),
            "-out",
            str(ca),
            "-subj",
            "/CN=NGCC integration test CA",
            "-days",
            "30",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
        ])
    extension = folder / "leaf.ext"
    extension.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n")
    result = {}
    for row in [{"tls_name": "ecdsa", "kind": "signature"}, *rows]:
        if row["kind"] != "signature":
            continue
        name = row["tls_name"]
        key, csr, cert = [folder / (name + suffix) for suffix in (".key", ".csr", ".pem")]
        if not cert.exists():
            args = [OPENSSL, "genpkey", "-algorithm", "EC" if name == "ecdsa" else name, "-out", str(key)]
            if name == "ecdsa":
                args += ["-pkeyopt", "ec_paramgen_curve:P-256"]
            require(args)
            require([OPENSSL, "req", "-new", "-key", str(key), "-subj", "/CN=localhost", "-out", str(csr)])
            require([
                OPENSSL,
                "x509",
                "-req",
                "-in",
                str(csr),
                "-CA",
                str(ca),
                "-CAkey",
                str(ca_key),
                "-set_serial",
                "0x" + os.urandom(16).hex(),
                "-days",
                "30",
                "-sha256",
                "-extfile",
                str(extension),
                "-out",
                str(cert),
            ])
        require([OPENSSL, "verify", "-CAfile", str(ca), "-verify_hostname", "localhost", str(cert)])
        if require([OPENSSL, "pkey", "-in", str(key), "-pubout"]) != require([OPENSSL, "x509", "-in", str(cert), "-pubkey", "-noout"]):
            raise RuntimeError("Certificate/private key mismatch")
        result[name] = cert, key
    return ca, result


def tls_pair(kem: dict | None, sig: dict | None, ca: Path, certs: dict) -> dict:
    group = kem["tls_name"] if kem else "X25519"
    scheme = sig["tls_name"] if sig else "ecdsa_secp256r1_sha256"
    name = (sig["id"] if sig else "ecdsa") + "--" + (kem["id"] if kem else "x25519")
    cert, key = certs[sig["tls_name"] if sig else "ecdsa"]
    folder = RUNTIME / "tls-tests" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "www").mkdir(exist_ok=True)
    (folder / "www/probe.txt").write_text("ngcc-tls-application-data-ok\n")
    access = folder / "access.jsonl"
    # Reserve an ephemeral loopback port; start only this test's own foreground process.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    conf = folder / "nginx.conf"
    conf.write_text(f'''daemon off;
master_process off;
pid "{folder}/nginx.pid";
error_log "{folder}/error.log" info;
events {{ worker_connections 32; }}
http {{
    log_format probe escape=json '{{"group":"$ssl_curve","protocol":"$ssl_protocol","reused":"$ssl_session_reused","early_data":"$ssl_early_data","status":"$status"}}';
    access_log "{access}" probe;
    server {{
        listen 127.0.0.1:{port} ssl;
        server_name localhost;
        ssl_protocols TLSv1.3;
        ssl_conf_command Ciphersuites TLS_AES_128_GCM_SHA256;
        ssl_conf_command SignatureAlgorithms {scheme}:ecdsa_secp256r1_sha256;
        ssl_ecdh_curve {group};
        ssl_certificate "{cert}";
        ssl_certificate_key "{key}";
        ssl_session_cache off;
        ssl_session_tickets off;
        ssl_early_data off;
        keepalive_timeout 0;
        location / {{ root "{folder}/www"; }}
    }}
}}
''')
    require([str(BASE / "nginx/sbin/nginx"), "-t", "-p", str(folder), "-c", str(conf)])
    process = subprocess.Popen([str(BASE / "nginx/sbin/nginx"), "-p", str(folder), "-c", str(conf)], env=environment(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Test Nginx exited before listening")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        probe = command(
            [
                OPENSSL,
                "s_client",
                "-connect",
                f"127.0.0.1:{port}",
                "-servername",
                "localhost",
                "-CAfile",
                str(ca),
                "-verify_hostname",
                "localhost",
                "-verify_return_error",
                "-tls1_3",
                "-groups",
                group,
                "-sigalgs",
                scheme + ":ecdsa_secp256r1_sha256",
                "-no_ticket",
                "-showcerts",
                "-trace",
                "-ign_eof",
            ],
            data=b"GET /probe.txt HTTP/1.0\r\nHost: localhost\r\n\r\n",
        )
        text = (probe.stdout + probe.stderr).decode(errors="replace")
        (folder / "openssl-trace.log").write_text(text)
        if probe.returncode or "ngcc-tls-application-data-ok" not in text or not ("Verify return code: 0 (ok)" in text or "Verification: OK" in text):
            raise RuntimeError("Verified OpenSSL application-data handshake failed; see trace")
        actual = re.search(r"(?:Negotiated TLS1.3 group|(?:Server|Peer) Temp Key):\s*([A-Za-z0-9_-]+)", text)
        if actual is None or actual[1] != group:
            raise RuntimeError(f"Negotiated group differs: {actual[1] if actual else 'missing'}")
        cv = re.search(r"CertificateVerify,\s*Length=\d+\s+Signature Algorithm:\s*([^\n]+)", text)
        expected_code = sig["code_point"] if sig else 0x0403
        observed_codes = [] if cv is None else [int(token, 0) if token.startswith("0x") else int(token) for token in re.findall(r"(?<![a-zA-Z0-9_])(?:0x[0-9a-fA-F]+|\d+)(?![a-zA-Z0-9_])", cv[1])]
        observed_name = cv[1].split(" ")[0].strip() if cv else None
        if cv is None or not (observed_name == scheme or expected_code in observed_codes):
            raise RuntimeError(f"CertificateVerify differs: {cv[1] if cv else 'missing'}")
        peer_certs = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", text, re.S)
        expected_der = ssl.PEM_cert_to_DER_cert(cert.read_text())
        if {hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() for pem in peer_certs} != {hashlib.sha256(expected_der).hexdigest()}:
            raise RuntimeError("Observed peer certificate differs from the selected leaf")
        details = require([OPENSSL, "x509", "-in", str(cert), "-noout", "-text"]).decode()
        key_type = re.search(r"Public Key Algorithm:\s*(\S+)", details)
        issuer = re.search(r"Signature Algorithm:\s*(\S+)", details)
        if key_type is None or key_type[1] != (sig["tls_name"] if sig else "id-ecPublicKey") or issuer is None or issuer[1] != "ecdsa-with-SHA256":
            raise RuntimeError("Leaf public key or issuer algorithm differs")
        curl = command([
            str(BASE / "bin/curl"),
            "--silent",
            "--show-error",
            "--fail",
            "--noproxy",
            "*",
            "--cacert",
            str(ca),
            "--resolve",
            f"localhost:{port}:127.0.0.1",
            "--tlsv1.3",
            "--tls-max",
            "1.3",
            "--curves",
            group,
            "--no-sessionid",
            "--http1.1",
            f"https://localhost:{port}/probe.txt",
        ])
        (folder / "curl.log").write_bytes(curl.stdout + curl.stderr)
        if curl.returncode or curl.stdout.strip() != b"ngcc-tls-application-data-ok":
            raise RuntimeError("Verified private curl/Nginx application-data exchange failed")
        events = [json.loads(line) for line in access.read_text().splitlines()]
        latest = events[-2:]
        if len(latest) != 2 or any(event["protocol"] != "TLSv1.3" or event["reused"] != "." or event["early_data"] not in ("", "0") or event["status"] != "200" for event in latest):
            raise RuntimeError("Fresh TLS 1.3 access evidence differs")
        allowed_groups = {group, hex(kem["code_point"] if kem else 29)}
        if any(event["group"] not in allowed_groups for event in latest):
            raise RuntimeError("Nginx observed a different group on the probe/curl connection")
        public_evidence = PILOT / "reports/tls-evidence" / name
        export_evidence(folder, public_evidence)
        (public_evidence / "access.json").write_text(json.dumps(latest, indent=2) + "\n")
        return {
            "id": name,
            "kem_id": kem["id"] if kem else None,
            "signature_id": sig["id"] if sig else None,
            "status": "pass",
            "actual_group": actual[1],
            "certificate_verify": cv[1].strip(),
            "certificate_verify_code_point": expected_code,
            "ca_hostname_verified": True,
            "curl_application_data": True,
            "fresh_connections": 2,
            "session_resumption": False,
            "early_data": False,
            "certificate_sha256": digest(cert),
            "leaf_public_key_algorithm": key_type[1],
            "leaf_public_key_oid": sig["experimental_oid"] if sig else "1.2.840.10045.2.1",
            "issuer_signature_algorithm": issuer[1],
            "trace_sha256": digest(folder / "openssl-trace.log"),
            "access_events": latest,
            "fullchain_qualification": "not_run",
        }
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        if process.stderr:
            process.stderr.close()


def test() -> dict:
    rows = enabled()
    logs = RUNTIME / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    binary = RUNTIME / "evp-probe"
    require(["gcc", "-O2", str(ROOT / "native/ngcc/evp_probe.c"), "-I" + str(BASE / "include"), "-L" + str(BASE / "lib"), "-Wl,-rpath," + str(BASE / "lib"), "-lcrypto", "-o", str(binary)])
    report = {
        "schema_version": 1,
        "registry_sha256": digest(PILOT / "registry.json"),
        "build_report_sha256": digest(RUNTIME / "build-report.json"),
        "evp": [],
        "tls": [],
        "fullchain_qualification": "not_run",
    }
    passed = []
    for row in rows:
        size = row["sizes"]["signature_bytes_max" if row["kind"] == "signature" else "shared_secret_bytes"]
        try:
            result = command([str(binary), row["kind"], row["tls_name"], str(size)])
            (logs / ("evp-" + row["id"] + ".log")).write_bytes(result.stdout + result.stderr)
            status = "pass" if result.returncode == 0 else "fail"
            report["evp"].append({"id": row["id"], "status": status, "exit_code": result.returncode})
            if status == "pass":
                passed.append(row)
        except subprocess.TimeoutExpired:
            report["evp"].append({"id": row["id"], "status": "fail", "reason": "EVP operation timed out"})
    ca, certs = materials(passed)
    kems = [r for r in passed if r["kind"] == "kem"]
    sigs = [r for r in passed if r["kind"] == "signature"]
    pairs = [(k, None) for k in kems] + [(None, s) for s in sigs] + [(k, s) for k in kems for s in sigs]
    for kem, sig in pairs:
        try:
            value = tls_pair(kem, sig, ca, certs)
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as error:
            value = {"kem_id": kem["id"] if kem else None, "signature_id": sig["id"] if sig else None, "status": "fail", "reason": str(error)}
        report["tls"].append(value)
        (PILOT / "reports/tls-integration.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(value), flush=True)
    (PILOT / "reports/tls-integration.json").write_text(json.dumps(report, indent=2) + "\n")
    if not rows or any(row["status"] != "pass" for row in report["evp"] + report["tls"]):
        raise RuntimeError("NGCC EVP/TLS acceptance failed; see ngcc-pilot/reports/tls-integration.json")
    return report
