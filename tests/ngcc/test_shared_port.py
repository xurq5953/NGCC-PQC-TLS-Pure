"""Verify two real TLS groups select different gateway profiles on one port."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from native.tls_reference.build import ROOT, RUNTIME, digest
from profiles.tls import reference_bindings
from profiles.tls.backends import reference

OUTPUT = ROOT / ".runtime/ngcc-parameters/shared-port.json"
RUNTIME_REPORT = ROOT / ".runtime/ngcc-parameters/runtime/report.json"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def bindings_from_runtime(build: dict, runtime: dict) -> tuple[list[dict], int]:
    """Use current binding code without waiting for independent application publication."""
    registered = {row["id"]: row for row in build["algorithms"]}
    proven = {row["id"]: row for row in runtime["parameters"]}
    catalogue = reference_bindings.algorithms()
    for row in catalogue:
        identity = row.get("source_id")
        proof, installed = proven.get(identity, {}), registered.get(identity, {})
        row["available"] = bool(proof.get("evp_status") == proof.get("tls_status") == "pass" and installed.get("module_sha256") == row.get("module_sha256") == proof.get("module_sha256"))
    # Only availability is supplied by the completed native runtime. IDs, groups,
    # aliases and shared-port layout come from the real full-catalogue generator.
    with patch.object(reference_bindings, "algorithms", return_value=catalogue):
        return reference_bindings.bindings(), len(catalogue)


def run(ngcc_id: str = "aigis-enc-plus-i-sha3") -> dict:
    require(sys.platform == "linux", "Run curl, Nginx and OpenSSL in WSL/Linux")
    os.umask(0o077)
    provider_path = RUNTIME / "provider-build-report.json"
    inputs = {str(path): digest(path) for path in (provider_path, RUNTIME_REPORT)}
    build = json.loads(provider_path.read_text(encoding="utf-8"))
    runtime = json.loads(RUNTIME_REPORT.read_text(encoding="utf-8"))
    require(runtime.get("status") == "complete" and runtime.get("provider_build_unchanged") is True, "Completed runtime evidence is required")
    installed = {row["id"]: row for row in build["algorithms"]}
    proven = {row["id"]: row for row in runtime["parameters"]}
    for identity in ("mldsa65", "mlkem768", ngcc_id):
        require(identity in installed and identity in proven, "Runtime parameter is missing: " + identity)
        row, proof = installed[identity], proven[identity]
        require(proof.get("evp_status") == proof.get("tls_status") == "pass", "Runtime parameter has not passed: " + identity)
        require(row["module_sha256"] == proof.get("module_sha256"), "Runtime module differs from installed provider: " + identity)
        module = Path(row["module"])
        require(module.is_file() and digest(module) == row["module_sha256"], "Installed module checksum differs: " + identity)
    require(installed[ngcc_id]["kind"] == "kem" and not installed[ngcc_id].get("canonical_id"), "Select an NGCC KEM")
    bindings, catalogue_size = bindings_from_runtime(build, runtime)
    chosen = []
    for identity in ("mlkem768", ngcc_id):
        kem = installed[identity]
        canonical = kem.get("canonical_id", "ke-ngcc-" + identity)
        chosen.append(next(row for row in bindings if row["tls_authentication_id"] == "auth-nist-mldsa65" and row["key_establishment_id"] == canonical and row["tls_mode"] == "pure_pqc"))
    require(chosen[0]["port"] == chosen[1]["port"] and chosen[0]["id"] != chosen[1]["id"], "Binding generator must share the listener and distinguish profiles")
    certs = Path(runtime["probe_directory"]) / installed["mldsa65"]["tls_name"]
    require(all((certs / name).is_file() for name in ("ca.pem", "leaf.pem", "leaf.key")), "Runtime PQC certificate files are missing")
    folder = Path(tempfile.mkdtemp(prefix="ngcc-shared-port-"))
    (folder / "logs").mkdir()
    (folder / "www").mkdir()
    (folder / "www/shared-port").write_text("shared-port-pqc-ok\n", encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    mappings = "\n".join(f'"{port}:{alias}" "{row["id"]}";' for row in chosen for alias in row["group_aliases"])
    groups = ":".join(row["expected_group"] for row in chosen)
    config, access = folder / "nginx.conf", folder / "access.jsonl"
    config.write_text(
        f'''daemon off;
master_process off;
pid "{folder}/nginx.pid";
error_log "{folder}/error.log" crit;
events {{ worker_connections 16; }}
http {{
    map "$server_port:$ssl_curve" $bench_profile {{ default ""; {mappings} }}
    log_format probe escape=json '{{"profile":"$bench_profile","group":"$ssl_curve","port":$server_port,"protocol":"$ssl_protocol","reused":"$ssl_session_reused","status":$status}}';
    access_log "{access}" probe;
    server {{
        listen 127.0.0.1:{port} ssl;
        server_name localhost;
        ssl_protocols TLSv1.3;
        ssl_conf_command SignatureAlgorithms mldsa65;
        ssl_ecdh_curve {groups};
        ssl_certificate "{certs}/leaf.pem";
        ssl_certificate_key "{certs}/leaf.key";
        ssl_session_cache off;
        ssl_session_tickets off;
        ssl_early_data off;
        keepalive_timeout 0;
        location = /shared-port {{
            root "{folder}/www";
            default_type text/plain;
            add_header X-Shared-Profile $bench_profile always;
            add_header X-Shared-Group $ssl_curve always;
            add_header X-Shared-Port $server_port always;
            add_header X-Shared-Protocol $ssl_protocol always;
        }}
        location / {{ deny all; }}
    }}
}}
''',
        encoding="utf-8",
    )
    result = {
        "schema": "ngcc-shared-port-1",
        "status": "not_run",
        "catalogue_size": catalogue_size,
        "generated_binding_count": len(bindings),
        "binding_availability_source": "completed parameter runtime; independent of application publication",
        "input_sha256": inputs,
        "directory": str(folder),
        "port": port,
        "signature_id": "mldsa65",
        "certificate_sha256": {name: digest(certs / name) for name in ("ca.pem", "leaf.pem")},
        "configuration_sha256": digest(config),
        "map_key": "$server_port:$ssl_curve",
        "requests": [],
        "commands": [],
    }
    process = None

    def command(args: list[str], label: str, timeout: int = 30) -> subprocess.CompletedProcess:
        completed = subprocess.run(args, env=reference.environment(), capture_output=True, timeout=timeout)
        (folder / (label + ".stdout.log")).write_bytes(completed.stdout)
        (folder / (label + ".stderr.log")).write_bytes(completed.stderr)
        result["commands"].append({"label": label, "argv": args, "exit_code": completed.returncode})
        require(completed.returncode == 0, label + " failed; inspect " + str(folder / (label + ".stderr.log")))
        return completed

    try:
        command([str(reference.prefix() / "bin/openssl"), "verify", "-CAfile", str(certs / "ca.pem"), "-verify_hostname", "localhost", str(certs / "leaf.pem")], "verify-pqc-chain")
        nginx = [str(reference.prefix() / "nginx/sbin/nginx"), "-p", str(folder) + "/", "-c", str(config)]
        command([*nginx, "-t"], "nginx-config")
        with (folder / "nginx-process.log").open("wb") as log:
            process = subprocess.Popen(nginx, env=reference.environment(), stdout=log, stderr=log, start_new_session=True)
        for _ in range(100):
            require(process.poll() is None, "Isolated Nginx exited before requests")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.03)
        else:
            raise RuntimeError("Isolated Nginx did not become ready")
        for index, row in enumerate(chosen):
            body = folder / f"response-{index}.txt"
            headers = folder / f"response-{index}.headers"
            args = [
                str(reference.prefix() / "bin/curl"),
                "--noproxy",
                "*",
                "--silent",
                "--show-error",
                "--fail",
                "--http1.1",
                "--tlsv1.3",
                "--tls-max",
                "1.3",
                "--no-sessionid",
                "--curves",
                row["expected_group"],
                "--cacert",
                str(certs / "ca.pem"),
                "--resolve",
                f"localhost:{port}:127.0.0.1",
                "--connect-timeout",
                "5",
                "--max-time",
                "20",
                "--output",
                str(body),
                "--dump-header",
                str(headers),
                "--write-out",
                "%{json}",
                f"https://localhost:{port}/shared-port",
            ]
            metrics = json.loads(command(args, f"curl-{index}", timeout=25).stdout)
            require(body.read_bytes() == b"shared-port-pqc-ok\n", "Unexpected isolated application response")
            response_headers = {name.lower(): value.strip() for line in headers.read_text(encoding="utf-8").splitlines() if ":" in line for name, value in [line.split(":", 1)]}
            actual = {
                "profile": response_headers["x-shared-profile"],
                "group": response_headers["x-shared-group"],
                "port": int(response_headers["x-shared-port"]),
                "protocol": response_headers["x-shared-protocol"],
            }
            aliases = {alias.lower() for alias in row["group_aliases"]}
            require(actual["profile"] == row["id"] and actual["port"] == port, "Negotiated group mapped to an incorrect profile or listener")
            require(actual["group"].lower() in aliases and actual["protocol"] == "TLSv1.3", "Negotiated group or protocol differs")
            require(
                metrics["ssl_verify_result"] == 0 and metrics["http_code"] == 200 and metrics["remote_ip"] == "127.0.0.1" and metrics["remote_port"] == port,
                "curl certificate verification or loopback request failed",
            )
            result["requests"].append({
                "kem_id": ("mlkem768", ngcc_id)[index],
                "expected_group": row["expected_group"],
                "group_aliases": row["group_aliases"],
                **actual,
                "ca_hostname_verified": True,
                "curl_ssl_verify_result": metrics["ssl_verify_result"],
                "http_status": metrics["http_code"],
            })
        for _ in range(100):
            records = [json.loads(line) for line in access.read_text(encoding="utf-8").splitlines()] if access.is_file() else []
            if len(records) == 2:
                break
            time.sleep(0.01)
        require(len(records) == 2, "Expected exactly two isolated HTTP access records")
        for expected, record in zip(result["requests"], records, strict=True):
            require(all(record[key] == expected[key] for key in ("profile", "group", "port", "protocol")), "Access log differs from response routing")
            require(record["reused"] == "." and record["status"] == 200, "Expected fresh, successful TLS requests")
        require(all(digest(Path(path)) == expected for path, expected in inputs.items()), "Provider or runtime evidence changed during this probe")
        result.update(status="pass", same_port=True, same_pqc_certificate=True, distinct_profiles=True, access_records=records, input_evidence_unchanged=True)
    except Exception as error:
        result.update(status="fail", reason=str(error), error_type=type(error).__name__)
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            result.update(nginx_pid=process.pid, nginx_exit_code=process.returncode, child_process_cleaned=process.poll() is not None)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ngcc-id", default="aigis-enc-plus-i-sha3")
    args = parser.parse_args()
    result = run(args.ngcc_id)
    print(json.dumps({key: result.get(key) for key in ("status", "port", "catalogue_size", "generated_binding_count", "requests", "child_process_cleaned", "reason")}, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
