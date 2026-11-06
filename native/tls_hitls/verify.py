"""Qualify the project's NIST parameters and NGCC pairs on openHiTLS."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import product
from pathlib import Path

from native.core.process_control import stop_group
from native.tls_reference.build import build_lock, digest

from .materials import certificate_materials
from .socket_api import ROOT, RUNTIME
from .transport import PATH, probe_command, request_command, server_command

REPORTS = ("build-report.json", "provider-build-report.json", "transport-build-report.json")
NGCC_PAIRS = (*product(("aigis-sig-plus-i-sha3", "bit-128-shake"), ("aigis-enc-plus-i-sha3", "nev-c1-sha3")), ("aigis-sig-aigis-sig-ii", "aigis-enc-ii-sha3"))


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        profile = self.server.profile
        expected = {
            "X-PQFIN-Internal-Token": "local-test-token",
            "X-PQFIN-TLS-Profile": profile["id"],
            "X-PQFIN-TLS-Version": "TLSv1.3",
            "X-PQFIN-TLS-Group": f"0x{profile['group_code_point']:04x}",
            "Authorization": "Bearer local-test-client",
        }
        good = self.path == PATH and payload == b"openhitls-application-data" and all(self.headers.get(key) == val for key, val in expected.items())
        content = b"openhitls-post-ok" if good else b"bad request"
        self.send_response(200 if good else 400)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_args: object) -> None:
        pass


def run(args: list[str], timeout: int = 140, *, worker: bool = False) -> bytes:
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=worker, umask=0o077) as child:
        try:
            stdout, stderr = child.communicate(timeout=timeout)
        except BaseException:
            if worker:
                stop_group(child, kind="openhitls-pair")
            else:
                child.kill()
            raise
        if child.returncode:
            raise RuntimeError(stderr.decode(errors="replace")[-1024:] or f"exit {child.returncode}")
        return stdout


def test_pair(sig: dict, kem: dict, root: Path) -> tuple[dict, dict]:
    ca, cert, key = certificate_materials(sig, root)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    row = {
        "id": "openhitls-probe",
        "port": port,
        "group_code_point": kem["code_point"],
        "signature_code_point": sig["code_point"],
        "expected_group": kem["tls_name"],
        "certificate": str(cert),
        "private_key": str(key),
    }
    token, access, config = root / "token", root / "access.jsonl", root / "gateway.json"
    token.write_text("local-test-token\n")
    with HTTPServer(("127.0.0.1", 0), Receiver) as receiver:
        receiver.profile = row
        thread = threading.Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        config.write_text(json.dumps({"profiles": [row], "upstream_port": receiver.server_port, "access_log": str(access), "internal_token_file": str(token)}))
        with (root / "server.log").open("wb") as log:
            server = subprocess.Popen(server_command(config), stdout=log, stderr=log, umask=0o077)
            try:
                for _ in range(200):
                    if server.poll() is not None:
                        raise RuntimeError("openHiTLS server exited before startup")
                    if config.with_suffix(".ready").is_file():
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError("openHiTLS test server readiness timeout")
                facts = json.loads(run(probe_command(config, row["id"], ca)))
                expected_leaf = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
                if facts["group"] != kem["code_point"] or facts["signature"] != sig["code_point"] or facts["leaf_der_sha256"] != expected_leaf or not facts["verified"] or facts["session_reused"]:
                    raise RuntimeError("openHiTLS negotiated unexpected parameters")
                if (sig["id"], kem["id"]) == ("mldsa65", "mlkem768"):
                    other_ca, _, _ = certificate_materials(sig, root / "unrelated")
                    untrusted = subprocess.run(probe_command(config, row["id"], other_ca), capture_output=True, timeout=140)
                    if not untrusted.returncode or b"handshake / peer verification failed" not in untrusted.stderr:
                        raise RuntimeError("openHiTLS did not reject the unrelated CA")
                    facts["untrusted_ca_rejected"] = True
                client_header, payload, body, headers = (root / name for name in ("client.header", "request", "response", "headers"))
                payload.write_bytes(b"openhitls-application-data")
                client_header.write_text("Authorization: Bearer local-test-client\n")
                stats = json.loads(run(request_command(config, row["id"], ca, client_header, payload, body, headers)))
                event = json.loads(access.read_text().strip())
                if event["status"] != 200 or event["group"] != f"0x{facts['group']:04x}" or event["session_reused"] != "." or stats["http_code"] != "200" or body.read_bytes() != b"openhitls-post-ok":
                    raise RuntimeError("Fresh openHiTLS HTTPS transaction did not match the requested pair")
                identities = {"signature_id": sig["id"], "kem_id": kem["id"]}
                return {**identities, **facts}, {**identities, "actual_group": event["group"], "status": 200, "https_application_data": True}
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                raise RuntimeError(str(error) + "\n" + (root / "server.log").read_text(errors="replace")[-1000:]) from error
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                receiver.shutdown()
                thread.join()


def save(name: str, value: dict) -> None:
    path = RUNTIME / name
    tmp = path.with_suffix(".pending")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def verify(extra: list[tuple[str, str]]) -> dict:
    hashes = {name: digest(RUNTIME / name) for name in REPORTS}
    for name in REPORTS:
        component = json.loads((RUNTIME / name).read_bytes())
        if component["backend_id"] != "openhitls" or (name != "build-report.json" and component["tls_build_report_sha256"] != hashes["build-report.json"]):
            raise RuntimeError(f"Rebuild {name} for the installed openHiTLS")
        for relative, expected in component["artifacts"].items():
            path = (ROOT / relative).resolve(strict=True)
            if not path.is_relative_to(ROOT) or digest(path) != expected:
                raise RuntimeError(f"openHiTLS build artifact changed: {relative}")
    provider = json.loads((RUNTIME / REPORTS[1]).read_bytes())
    rows = {row["id"]: row for row in provider["algorithms"]}
    pairs = list(NGCC_PAIRS)
    for row in rows.values():
        if row.get("canonical_id", "").startswith(("auth-nist-", "ke-nist-")):
            pairs.append((row["id"], "mlkem768") if row["kind"] == "signature" else ("mldsa65", row["id"]))
    pairs = list(dict.fromkeys([*pairs, *extra]))
    handshake_rows, application_rows, verified, failures = [], [], [], []

    def check(pair: tuple[str, str]) -> dict:
        sig, kem = pair
        if rows[sig]["kind"] != "signature" or rows[kem]["kind"] != "kem":
            raise ValueError("Expected signature and KEM")
        return json.loads(run([sys.executable, "-m", "native.tls_hitls.verify", "--worker", sig, kem], timeout=480, worker=True))

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        futures = {pool.submit(check, pair): pair for pair in pairs}
        for future in concurrent.futures.as_completed(futures):
            sig, kem = futures[future]
            try:
                output = future.result()
                handshake_rows.append(output["handshake"])
                application_rows.append(output["application"])
                verified.append({"key_establishment_id": rows[kem].get("canonical_id", "ke-ngcc-" + kem), "tls_authentication_id": rows[sig].get("canonical_id", "auth-ngcc-" + sig)})
            except (OSError, KeyError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                failures.append({"signature_id": sig, "kem_id": kem, "reason": str(error)})
    if any(digest(RUNTIME / name) != value for name, value in hashes.items()):
        raise RuntimeError("openHiTLS installation changed during validation")
    save("handshake-report.json", {"backend_id": "openhitls", "results": handshake_rows, "failures": failures})
    save("application-report.json", {"backend_id": "openhitls", "results": application_rows, "failures": failures})
    links = {name: digest(RUNTIME / name) for name in (*REPORTS, "handshake-report.json", "application-report.json")}
    validation = {
        "backend_id": "openhitls",
        "verified_pairs": sorted(verified, key=lambda row: (row["tls_authentication_id"], row["key_establishment_id"])),
        "tls_available_ids": sorted({source for row in handshake_rows for source in (row["signature_id"], row["kem_id"])}),
        "reports": links,
        "failures": failures,
    }
    save("validation-report.json", validation)
    return validation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, action="append", metavar=("SIGNATURE", "KEM"))
    parser.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        sig, kem = args.worker
        rows = {row["id"]: row for row in json.loads((RUNTIME / REPORTS[1]).read_bytes())["algorithms"]}
        with tempfile.TemporaryDirectory(prefix="ngcc-hitls-probe-") as root:
            handshake, application = test_pair(rows[sig], rows[kem], Path(root))
        print(json.dumps({"handshake": handshake, "application": application}))
    else:
        with build_lock(RUNTIME):
            result = verify([tuple(pair) for pair in args.pair or ()])
        print(json.dumps({"passed": len(result["verified_pairs"]), "failures": result["failures"]}, indent=2))
        if result["failures"] or not result["verified_pairs"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
