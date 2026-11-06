"""Exchange real TLS 1.3 HTTP traffic in both directions against OpenSSL and Tongsuo."""

import concurrent.futures
import hashlib
import json
import socket
import ssl
import subprocess
import tempfile
import time
from pathlib import Path

from native.tls_reference.build import digest
from profiles.tls.backends import reference, tongsuo

from .build import RUNTIME, VERSION
from .materials import certificate_materials
from .socket_api import TLSStream, library

PAIRS = (("aigis-sig-plus-i-sha3", "aigis-enc-plus-i-sha3"), ("mldsa65", "mlkem768"))
REQUEST = b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n"


def facts(stream: TLSStream, server: bool) -> dict:
    observed = stream.facts
    result = {"protocol": observed.protocol, "group_code_point": observed.group, "signature_code_point": observed.signature, "cipher": observed.cipher, "session_reused": bool(observed.reused)}
    if not server:
        result["leaf_der_sha256"] = bytes(observed.leaf).hex()
    return result


def incoming(peer, sig: dict, kem: dict, row: dict, ca: Path) -> dict:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(35)
        port = listener.getsockname()[1]

        def serve() -> dict:
            conn, _ = listener.accept()
            with conn, TLSStream(conn, row, server=True) as stream:
                if not stream.read(4096).startswith(b"GET / HTTP/1.0\r\n"):
                    raise RuntimeError("Unexpected HTTP request")
                stream.send(b"HTTP/1.0 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhitls")
                return facts(stream, True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            server = pool.submit(serve)
            cmd = [
                str(peer.prefix() / "bin/openssl"),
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
                kem["tls_name"],
                "-sigalgs",
                sig["tls_name"],
                "-ciphersuites",
                row["cipher"],
                "-no_ticket",
                "-ign_eof",
                "-brief",
            ]
            proc = subprocess.run(cmd, input=REQUEST, capture_output=True, env=peer.environment(), timeout=40)
            if proc.returncode or b"Verification: OK" not in proc.stderr or not proc.stdout.endswith(b"\r\n\r\nhitls"):
                raise RuntimeError((proc.stdout[-300:] + proc.stderr[-900:]).decode(errors="replace"))
            return {"client": peer.BACKEND_ID, "server": "openhitls", **server.result(timeout=2), "hostname_verified": True, "http_status": 200}


def outgoing(peer, sig: dict, kem: dict, row: dict, ca: Path) -> dict:
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    cmd = [
        str(peer.prefix() / "bin/openssl"),
        "s_server",
        "-accept",
        f"127.0.0.1:{port}",
        "-cert",
        str(row["certificate"]),
        "-key",
        str(row["private_key"]),
        "-tls1_3",
        "-groups",
        kem["tls_name"],
        "-sigalgs",
        sig["tls_name"],
        "-ciphersuites",
        row["cipher"],
        "-no_ticket",
        "-www",
        "-quiet",
    ]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, env=peer.environment(), stdout=subprocess.DEVNULL, stderr=log)
        try:
            for _ in range(200):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError("TLS server exited: " + log.read().decode(errors="replace")[-1000:])
                try:
                    conn = socket.create_connection(("127.0.0.1", port), timeout=1)
                    break
                except ConnectionRefusedError:
                    time.sleep(0.03)
            else:
                raise TimeoutError("Peer did not start")
            with conn, TLSStream(conn, row, server=False, ca=ca) as stream:
                stream.send(REQUEST)
                if not stream.read(4096).startswith(b"HTTP/1.0 200"):
                    raise RuntimeError("Missing HTTP response")
                result = facts(stream, False)
                expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert(Path(row["certificate"]).read_text())).hexdigest()
                if result["leaf_der_sha256"] != expected:
                    raise RuntimeError("The negotiated leaf differs from the selected certificate")
                return {"client": "openhitls", "server": peer.BACKEND_ID, **result, "hostname_verified": True, "http_status": 200}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main() -> None:
    tls_hash = digest(RUNTIME / "build-report.json")
    evidence = {}
    for name in ("provider-build-report.json", "transport-build-report.json"):
        source = RUNTIME / name
        if json.loads(source.read_bytes()).get("tls_build_report_sha256") != tls_hash:
            raise RuntimeError(f"Rebuild {name} for the current openHiTLS library")
        evidence[name] = digest(source)
    library()
    hi_rows = {r["id"]: r for r in json.loads((RUNTIME / "provider-build-report.json").read_bytes())["algorithms"]}
    report = {
        "backend_version": VERSION,
        "peer_versions": {},
        "openhitls_reports": {"build-report.json": tls_hash, **evidence},
        "provider_build_sha256": {"openhitls": evidence["provider-build-report.json"]},
        "results": [],
        "failures": [],
    }
    for peer in (reference, tongsuo):
        path = peer.prefix().parent / "provider-build-report.json"
        report["provider_build_sha256"][peer.BACKEND_ID] = digest(path)
        report["peer_versions"][peer.BACKEND_ID] = subprocess.check_output([str(peer.prefix() / "bin/openssl"), "version"], env=peer.environment(), text=True).strip()
        rows = {r["id"]: r for r in json.loads(path.read_bytes())["algorithms"]}
        for sig, kem in PAIRS:
            with tempfile.TemporaryDirectory(prefix="ngcc-openhitls-interop-") as tmp:
                ca, cert, key = certificate_materials(hi_rows[sig], Path(tmp))
                row = {"certificate": cert, "private_key": key, "signature_code_point": hi_rows[sig]["code_point"], "group_code_point": hi_rows[kem]["code_point"], "cipher": "TLS_AES_256_GCM_SHA384"}
                for direction in (incoming, outgoing):
                    try:
                        for identity in (sig, kem):
                            x, y = hi_rows[identity], rows[identity]
                            if x["code_point"] != y["code_point"] or (x["implementation_source"] == "shared-module" and x["module_sha256"] != y["module_sha256"]):
                                raise ValueError(f"Backend registration differs for {identity}")
                        proof = direction(peer, rows[sig], rows[kem], row, ca)
                        report["results"].append({"kem": kem, "signature": sig, **proof})
                    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                        report["failures"].append({"peer": peer.BACKEND_ID, "direction": direction.__name__, "signature": sig, "kem": kem, "reason": str(error)})
    if any(digest(RUNTIME / name) != expected for name, expected in report["openhitls_reports"].items()):
        raise RuntimeError("openHiTLS changed during interoperability checks")
    for peer in (reference, tongsuo):
        if digest(peer.prefix().parent / "provider-build-report.json") != report["provider_build_sha256"][peer.BACKEND_ID]:
            raise RuntimeError(f"{peer.BACKEND_ID} provider changed during interoperability checks")
    with tempfile.NamedTemporaryFile(mode="w", dir=RUNTIME, delete=False) as tmp:
        json.dump(report, tmp, indent=2)
        tmp.write("\n")
    Path(tmp.name).replace(RUNTIME / "interop-report.json")
    print(json.dumps({"passed": len(report["results"]), "failures": report["failures"]}, indent=2))
    if report["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
