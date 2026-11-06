"""Fresh TLS handshakes for every Reference algorithm and RFC 10024 group."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from types import ModuleType

from profiles.tls.backends import reference
from profiles.tls.backends.provider import ProviderRuntime

from .build import RUNTIME, digest

LEGACY_OPENSSL = ProviderRuntime(reference.BACKEND_ID, RUNTIME / "install")
Backend = ModuleType | ProviderRuntime


def run(args: list[str], data: bytes | None = None, *, timeout: int = 300, backend: Backend = LEGACY_OPENSSL) -> subprocess.CompletedProcess:
    result = subprocess.run([str(backend.prefix() / "bin/openssl"), *args], input=data, env=backend.environment(), capture_output=True, timeout=timeout, umask=0o077)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-1500:])
    return result


def certificate(row: dict, folder: Path, reuse: Path | None = None, *, backend: Backend = LEGACY_OPENSSL) -> tuple[Path, Path, Path]:
    def issue(args: list[str]) -> subprocess.CompletedProcess:
        return run(args, timeout=30 if row.get("uses_iccs") else 300, backend=backend)

    name = row["tls_name"]
    directory = folder / name
    directory.mkdir(parents=True, exist_ok=True)
    ca, ca_key, cert, key, csr, extensions = (directory / filename for filename in ("ca.pem", "ca.key", "leaf.pem", "leaf.key", "leaf.csr", "leaf.ext"))
    if reuse is not None and all((reuse / name / target.name).is_file() for target in (ca, cert, key)):
        for target in (ca, cert, key):
            shutil.copy2(reuse / name / target.name, target)
        issue(["verify", "-CAfile", str(ca), "-verify_hostname", "localhost", str(cert)])
        return ca, cert, key
    extensions.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n")
    keygen_name = row.get("openssl_name", name)
    keygen = ["genpkey", "-algorithm", keygen_name]
    if row.get("curve"):
        keygen += ["-pkeyopt", "ec_paramgen_curve:" + row["curve"]]
    issue([*keygen, "-out", str(ca_key)])
    issue([
        "req",
        "-new",
        "-x509",
        "-key",
        str(ca_key),
        "-subj",
        "/CN=Reference probe CA",
        "-days",
        "2",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-out",
        str(ca),
    ])
    issue([*keygen, "-out", str(key)])
    issue(["req", "-new", "-key", str(key), "-subj", "/CN=localhost", "-out", str(csr)])
    issue(["x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key), "-set_serial", "1", "-days", "2", "-extfile", str(extensions), "-out", str(cert)])
    issue(["verify", "-CAfile", str(ca), "-verify_hostname", "localhost", str(cert)])
    return ca, cert, key


def pair(
    group: str, signature: dict, certs: tuple[Path, Path, Path], *, timeout: int = 120, client_backend: Backend = LEGACY_OPENSSL, server_backend: Backend = LEGACY_OPENSSL, trace_scheme: bool = False
) -> dict:
    ca, cert, key = certs
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    args = [
        str(server_backend.prefix() / "bin/openssl"),
        "s_server",
        "-accept",
        f"127.0.0.1:{port}",
        "-cert",
        str(cert),
        "-key",
        str(key),
        "-tls1_3",
        "-groups",
        group,
        "-sigalgs",
        signature["tls_name"],
        "-no_ticket",
        "-www",
        "-quiet",
    ]
    server_log = cert.parent / ("server-" + group + ".log")
    error_stream = server_log.open("wb")
    server = subprocess.Popen(args, env=server_backend.environment(), stdout=subprocess.DEVNULL, stderr=error_stream)
    try:
        for _ in range(100):
            if server.poll() is not None:
                error_stream.flush()
                raise RuntimeError("Reference TLS probe server exited: " + server_log.read_text(errors="replace")[-1500:])
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.03)
        result = run(
            [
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
                signature["tls_name"],
                "-no_ticket",
                "-brief",
                *(["-trace"] if trace_scheme else []),
                "-ign_eof",
            ],
            b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n",
            timeout=timeout,
            backend=client_backend,
        )
        text = (result.stdout + result.stderr).decode(errors="replace")
        if "Verification: OK" not in text or "HTTP/1.0 200" not in text or "TLSv1.3" not in text:
            raise RuntimeError("TLS verification or HTTP response missing: " + text[-1500:])
        if not re.search(r"^Negotiated TLS1\.3 group: " + re.escape(group) + r"\s*$", text, re.MULTILINE):
            raise RuntimeError("Negotiated TLS group differs from the selected group")
        code = signature.get("code_point")
        verify = re.search(r"CertificateVerify,\s*Length=\d+\s+Signature Algorithm:[^\n]*?\((0x[0-9a-fA-F]+|[0-9]+)\)", text)
        if trace_scheme and (verify is None or int(verify[1], 0) != code):
            raise RuntimeError("CertificateVerify SignatureScheme differs from the selected signature")
        return {
            "status": "pass",
            "group": group,
            "handshake_summary": [
                line for line in text.splitlines() if any(label in line for label in ("Protocol version:", "Peer signature type:", "Negotiated TLS1.3 group:", "Server Temp Key:", "Verification:"))
            ],
            "signature_id": signature["id"],
            "ca_hostname_verified": True,
            "pqc_leaf": not bool(signature.get("curve")),
            "pqc_ca": not bool(signature.get("curve")),
            "application_data": True,
            "session_reuse": False,
            "signature_scheme": signature["tls_name"],
            **({"signature_code_point": code} if trace_scheme else {}),
        }
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        error_stream.close()


def probe(signature_id: str | None = None, reuse_certificates: Path | None = None) -> dict:
    report_path = RUNTIME / "provider-build-report.json"
    build = json.loads(report_path.read_text())
    rows = build["algorithms"]
    signatures = [row for row in rows if row["kind"] == "signature"]
    kems = [row for row in rows if row["kind"] == "kem"]
    baseline = next(row for row in signatures if row["id"] == "mldsa65")
    if signature_id:
        signatures = [row for row in signatures if row["id"] == signature_id]
        kems = []
    results, failures, available = [], [], set()
    retry_failures = []

    def handshake(group: str, signature: dict, certs: tuple[Path, Path, Path], *, timeout: int = 120) -> dict:
        for attempt in range(1, 11):
            try:
                return {**pair(group, signature, certs, timeout=timeout), "attempted_handshakes": attempt}
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                retry_failures.append({"signature_id": signature["id"], "group": group, "attempt": attempt, "reason": str(error)})
                if attempt == 10:
                    raise
                time.sleep(0.2)
        raise AssertionError("unreachable")

    temporary = tempfile.mkdtemp(prefix="ngcc-reference-handshake-")
    if temporary:
        folder = Path(temporary)
        certs = {}
        for signature in signatures:
            try:
                certs[signature["id"]] = certificate(signature, folder, reuse_certificates)
                results.append(handshake("mlkem768", signature, certs[signature["id"]], timeout=30 if signature.get("uses_iccs") else 120))
                available.add(signature["id"])
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                failures.append({"id": signature["id"], "kind": "signature", "reason": str(error)})
        for kem in kems:
            try:
                results.append({**handshake(kem["tls_name"], baseline, certs[baseline["id"]], timeout=30 if kem.get("uses_iccs") else 120), "kem_id": kem["id"]})
                available.add(kem["id"])
            except (OSError, RuntimeError, KeyError, subprocess.TimeoutExpired) as error:
                failures.append({"id": kem["id"], "kind": "kem", "reason": str(error)})
        for group, _, _, _ in [] if signature_id else reference.HYBRID_GROUPS.values():
            try:
                results.append({**handshake(group, baseline, certs[baseline["id"]]), "standard": "RFC 10024"})
            except (OSError, RuntimeError, KeyError, subprocess.TimeoutExpired) as error:
                failures.append({"id": group, "kind": "hybrid", "reason": str(error)})
    if not signature_id:
        build["tls_available_ids"] = sorted(available)
        build["tls_failures"] = failures
        report_path.write_text(json.dumps(build, indent=2) + "\n")
    report = {
        "schema": "tls-reference-handshake-1",
        "provider_build_sha256": digest(report_path),
        "probe_directory": temporary,
        "certificate_fixture_source": str(reuse_certificates) if reuse_certificates else None,
        "results": results,
        "failures": failures,
        "retry_failures": retry_failures,
    }
    (RUNTIME / (f"handshake-{signature_id}.json" if signature_id else "handshake-report.json")).write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--signature")
    parser.add_argument("--reuse-certificates", type=Path)
    args = parser.parse_args()
    result = probe(args.signature, args.reuse_certificates)
    print(json.dumps({"passed": len(result["results"]), "failures": result["failures"]}, indent=2))
