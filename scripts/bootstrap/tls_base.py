#!/usr/bin/env python3
"""P01 real TLS smoke test. This is separate from the payment path in P05."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import time
import uuid


ROOT = Path(__file__).resolve().parents[2]
PROFILES = {18443: ("tls-classical-v1", "X25519"),
            19443: ("tls-hybrid-v1", "X25519MLKEM768")}
CIPHER = "TLS_AES_128_GCM_SHA256"


def read_json(path: Path) -> dict:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key: " + key)
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)


def atomic_json(path: Path, value: dict) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise RuntimeError("unsafe JSON output path")
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    with temporary.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


class TLSBase:
    def __init__(self):
        if os.name != "posix":
            raise RuntimeError("Run this tool in the bound Linux/WSL environment")
        os.umask(0o077)
        self.lock = read_json(ROOT / ".plan/environment.lock.json")
        self.binding = read_json(ROOT / ".plan/repo_binding.local.json")
        project = read_json(ROOT / ".plan/project.json")
        project_id = project["project_id"]
        if str(uuid.UUID(project_id)) != project_id or project_id != self.lock["project_id"]:
            raise RuntimeError("project identity mismatch")
        if str(ROOT) != self.binding["runtime_repo_root"]:
            raise RuntimeError("runtime repository does not match binding")
        expected = Path.home() / ".local/state/ngcc-pqfin" / project_id
        self.data = Path(self.binding["runtime_data_root"])
        if self.data != expected or str(self.data) != self.lock["runtime_data_root"]:
            raise RuntimeError("runtime data directory does not match frozen binding")
        self.check_private(self.data, 0o700)
        self.runtime = self.data / "tls-base"
        if self.runtime.is_symlink():
            raise RuntimeError("TLS runtime must not be a symlink")
        self.runtime.mkdir(mode=0o700, exist_ok=True)
        self.check_private(self.runtime, 0o700)
        self.prefix = ROOT / ".runtime/crypto/install"
        self.openssl = self.prefix / "bin/openssl"
        self.curl = self.prefix / "bin/curl"
        self.nginx = self.prefix / "nginx/sbin/nginx"
        for binary in (self.openssl, self.curl, self.nginx):
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise RuntimeError("missing built project binary: " + str(binary))
        self.env = os.environ.copy()
        for key in tuple(self.env):
            if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"} or key == "SSLKEYLOGFILE":
                self.env.pop(key)
        for key in tuple(self.env):
            if key.startswith("LD_") or key in {"DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH"}:
                self.env.pop(key)
        self.env["OPENSSL_CONF"] = str(self.prefix / "ssl/oqs-provider.cnf")
        self.env["OPENSSL_MODULES"] = str(self.prefix / "lib/ossl-modules")
        self.config = self.runtime / "nginx.conf"
        self.owner = self.runtime / "process.json"
        self.access = self.runtime / "access.jsonl"
        self.ca = self.runtime / "ca.pem"
        self.cert = self.runtime / "server.pem"
        self.key = self.runtime / "server.key.pem"
        self.wrong_ca = self.runtime / "wrong-ca.pem"
        self.assertions = 0

    @staticmethod
    def check_private(path: Path, mode: int):
        if path.is_symlink() or path.resolve() != path:
            raise RuntimeError("private path resolves outside its declared location")
        info = path.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
            raise RuntimeError("private path has incorrect owner or permissions: " + str(path))

    @staticmethod
    def guard_output(path: Path, boundary: Path, *, directory=False):
        path.relative_to(boundary)
        current = path
        while current != boundary:
            if current.is_symlink():
                raise RuntimeError("refusing symlinked TLS output before writing: " + str(current))
            current = current.parent
        if boundary.is_symlink() or boundary.resolve() != boundary or path.resolve() != path:
            raise RuntimeError("TLS output escapes its declared boundary")
        if path.exists() and not (path.is_dir() if directory else path.is_file()):
            raise RuntimeError("unexpected TLS output file type")
        if path.exists() and not directory and path.stat().st_nlink != 1:
            raise RuntimeError("refusing hardlinked TLS output before writing")

    def openssl_output(self, command: list[str], destination: Path):
        self.guard_output(destination, self.runtime)
        temporary = destination.with_name(destination.name + ".tmp-" + uuid.uuid4().hex)
        self.guard_output(temporary, self.runtime)
        try:
            self.run(command + ["-out", str(temporary)])
            self.check_private(temporary, 0o600)
            self.guard_output(destination, self.runtime)
            temporary.replace(destination)
        finally:
            if temporary.exists() and not temporary.is_symlink():
                temporary.unlink()

    def check(self, condition: bool, message: str):
        if not condition:
            raise RuntimeError(message)
        self.assertions += 1

    def run(self, argv: list[str], *, timeout=30, required=True):
        result = subprocess.run(argv, cwd=ROOT, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if required and result.returncode:
            raise RuntimeError(f"{Path(argv[0]).name} failed with exit {result.returncode}: " + result.stderr[-1500:])
        return result

    def initialize(self):
        names = ["ca.key.pem", "ca.pem", "server.key.pem", "server.pem", "wrong-ca.key.pem", "wrong-ca.pem"]
        for name in names + ["server.csr.pem", "server.ext", "ca.srl", "nginx.conf", "process.json",
                             "nginx.pid", "startup.txt", "error.txt", "access.jsonl", "response.headers", "response.body"]:
            self.guard_output(self.runtime / name, self.runtime)
        existing = [(self.runtime / name).exists() for name in names]
        if any(existing) and not all(existing):
            raise RuntimeError("partial certificate initialization; inspect project TLS runtime before recovery")
        if not any(existing):
            for name in ("ca", "server", "wrong-ca"):
                self.openssl_output([str(self.openssl), "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"],
                                    self.runtime / (name + ".key.pem"))
            for name, subject in (("ca", "PQFIN P01 Test CA"), ("wrong-ca", "PQFIN Wrong Test CA")):
                self.openssl_output([str(self.openssl), "req", "-new", "-x509", "-sha256", "-days", "365",
                          "-key", str(self.runtime / (name + ".key.pem")), "-subj", "/CN=" + subject,
                          "-addext", "basicConstraints=critical,CA:TRUE"], self.runtime / (name + ".pem"))
            csr = self.runtime / "server.csr.pem"
            extensions = self.runtime / "server.ext"
            extensions.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                                  "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n", encoding="ascii")
            self.openssl_output([str(self.openssl), "req", "-new", "-key", str(self.key), "-subj", "/CN=localhost"], csr)
            self.openssl_output([str(self.openssl), "x509", "-req", "-sha256", "-days", "365", "-in", str(csr),
                      "-CA", str(self.ca), "-CAkey", str(self.runtime / "ca.key.pem"), "-CAcreateserial",
                      "-extfile", str(extensions)], self.cert)
        for name in names:
            self.check_private(self.runtime / name, 0o600)
        public = self.runtime / "public"
        self.guard_output(public, self.runtime, directory=True)
        public.mkdir(mode=0o700, exist_ok=True)
        if public.is_symlink() or public.resolve() != public:
            raise RuntimeError("invalid TLS document root")
        self.guard_output(public / "health.txt", self.runtime)
        (public / "health.txt").write_text("PQFIN P01 real TLS smoke\n", encoding="ascii")
        text = (ROOT / "deploy/pqfin-base/tls/nginx.conf.template").read_text(encoding="utf-8")
        for token, value in {"@RUNTIME@": str(self.runtime), "@CERT@": str(self.cert),
                             "@KEY@": str(self.key), "@PUBLIC@": str(public)}.items():
            if any(char in value for char in ('"', "$", "\n", "\r", "\\")):
                raise RuntimeError("unsupported configuration path characters")
            text = text.replace(token, value)
        if "@" in text:
            raise RuntimeError("unresolved nginx template token")
        self.config.write_text(text, encoding="utf-8", newline="\n")
        self.run([str(self.nginx), "-t", "-p", str(self.runtime) + "/", "-c", str(self.config)])
        print(json.dumps({"action": "init", "status": "OK", "private_keys_exported": False}))

    @staticmethod
    def process_info(pid: int):
        proc = Path("/proc") / str(pid)
        fields = (proc / "stat").read_text().rpartition(")")[2].split()
        return {"pid": pid, "starttime": fields[19], "pgid": int(fields[2]),
                "session": int(fields[3]), "exe": str((proc / "exe").resolve()),
                "command": (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8")}

    def owned(self):
        self.guard_output(self.owner, self.runtime)
        if not self.owner.exists():
            return None
        saved = read_json(self.owner)
        try:
            current = self.process_info(saved["pid"])
        except (FileNotFoundError, ProcessLookupError):
            raise RuntimeError("TLS PID metadata is stale; refusing to signal or silently replace it")
        if any(saved[name] != current[name] for name in ("pid", "starttime", "pgid", "session", "exe")):
            raise RuntimeError("TLS process identity changed; refusing to signal")
        if current["exe"] != str(self.nginx.resolve()) or str(self.config) not in current["command"]:
            raise RuntimeError("TLS process is not the project's nginx")
        if current["pgid"] != current["pid"] or current["session"] != current["pid"]:
            raise RuntimeError("TLS process is not the isolated session leader")
        return current

    def start(self):
        for name in ("process.json", "nginx.pid", "startup.txt", "error.txt", "access.jsonl"):
            self.guard_output(self.runtime / name, self.runtime)
        if self.owned():
            return
        for path in (self.config, self.cert, self.ca, self.key, self.wrong_ca):
            if not path.is_file():
                raise RuntimeError("TLS initialization is required before start")
        self.check_private(self.key, 0o600)
        for port in PROFILES:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", port))
        self.run([str(self.nginx), "-t", "-p", str(self.runtime) + "/", "-c", str(self.config)])
        with (self.runtime / "startup.txt").open("a", encoding="utf-8") as log:
            process = subprocess.Popen([str(self.nginx), "-p", str(self.runtime) + "/", "-c", str(self.config)],
                                       cwd=ROOT, env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=log, start_new_session=True)
        for _ in range(50):
            if process.poll() is not None:
                raise RuntimeError("project nginx exited during startup; inspect its private startup log")
            current = self.process_info(process.pid)
            if current["exe"] == str(self.nginx.resolve()) and str(self.config) in current["command"]:
                atomic_json(self.owner, current)
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("nginx process identity was not established")
        for port in PROFILES:
            for _ in range(50):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("TLS listener did not become ready")

    def stop(self):
        process = self.owned()
        if process is None:
            return
        os.killpg(process["pgid"], signal.SIGTERM)
        for _ in range(100):
            active = False
            for proc in Path("/proc").iterdir():
                if proc.name.isdigit():
                    try:
                        fields = (proc / "stat").read_text().rpartition(")")[2].split()
                        if int(fields[2]) == process["pgid"] and fields[0] != "Z":
                            active = True
                    except (FileNotFoundError, ProcessLookupError, PermissionError):
                        continue
            if not active:
                self.owner.unlink()
                return
            time.sleep(0.1)
        raise RuntimeError("project TLS process group did not stop")

    def request(self, port, group, *, ca=None, hostname="localhost"):
        headers = self.runtime / "response.headers"
        body = self.runtime / "response.body"
        self.guard_output(headers, self.runtime)
        self.guard_output(body, self.runtime)
        argv = [str(self.curl), "-q", "--http1.1", "--tlsv1.3", "--tls-max", "1.3",
                "--tls13-ciphers", CIPHER, "--curves", group, "--no-sessionid",
                "--proxy", "", "--noproxy", "*", "--retry", "0", "--max-redirs", "0",
                "--connect-timeout", "10", "--max-time", "20", "--silent", "--show-error",
                "--cacert", str(ca or self.ca), "--resolve", f"{hostname}:{port}:127.0.0.1",
                "--dump-header", str(headers), "--output", str(body),
                "--write-out", "%{http_code}\n%{ssl_verify_result}\n%{remote_ip}\n",
                f"https://{hostname}:{port}/health.txt"]
        result = self.run(argv, timeout=30, required=False)
        return result, argv, headers, body

    def smoke(self):
        self.start()
        results = []
        connections = set()
        for port, (profile, expected_group) in PROFILES.items():
            for _ in range(2):
                response, command, headers, body = self.request(port, expected_group)
                self.check(response.returncode == 0, "real TLS request failed: " + response.stderr)
                self.check(response.stdout.splitlines() == ["200", "0", "127.0.0.1"], "HTTP/CA verification metadata mismatch")
                self.check(body.read_bytes() == b"PQFIN P01 real TLS smoke\n", "unexpected TLS response body")
                metadata = {}
                for line in headers.read_text(encoding="ascii").splitlines():
                    if ":" in line:
                        key, value = line.split(":", 1)
                        metadata[key.lower()] = value.strip()
                request_id = metadata.get("x-pqfin-request-id", "")
                self.check(bool(re.fullmatch("[0-9a-f]{32}", request_id)), "missing nginx request correlation")
                events = [json.loads(line) for line in self.access.read_text(encoding="utf-8").splitlines()]
                matching = [event for event in events if event["request_id"] == request_id]
                self.check(len(matching) == 1, "request must match exactly one actual nginx access event")
                event = matching[0]
                actual_group = {"x25519": "X25519", "X25519": "X25519",
                                "X25519MLKEM768": "X25519MLKEM768"}.get(event["group"])
                self.check(actual_group == expected_group, "actual negotiated TLS group is unverified or incorrect")
                self.check(event["protocol"] == "TLSv1.3" and event["cipher"] == CIPHER, "actual TLS protocol/cipher mismatch")
                self.check(event["profile"] == profile, "TLS profile mismatch")
                self.check(event["session_reused"] == "." and event["early_data"] in ("", "0"), "TLS resumption/early data occurred")
                self.check(event["connection_requests"] == "1" and event["connection"] not in connections,
                           "TLS request did not use a fresh connection")
                connections.add(event["connection"])
                results.append({"profile": profile, "actual": event, "command": command,
                                "verify_peer": True, "verify_hostname": True})
            wrong, command, _, _ = self.request(port, expected_group, ca=self.wrong_ca)
            self.check(wrong.returncode == 60, "wrong CA was not rejected as a certificate verification failure")
            results.append({"profile": profile, "negative": "wrong_ca", "exit_code": wrong.returncode, "command": command})
            wrong, command, _, _ = self.request(port, expected_group, hostname="wrong.local")
            self.check(wrong.returncode == 60, "wrong hostname was not rejected")
            results.append({"profile": profile, "negative": "wrong_hostname", "exit_code": wrong.returncode, "command": command})
        cert_text = self.run([str(self.openssl), "x509", "-in", str(self.cert), "-text", "-noout"]).stdout
        self.check("id-ecPublicKey" in cert_text and "prime256v1" in cert_text, "certificate public key is not ECDSA P-256")
        self.check("ecdsa-with-SHA256" in cert_text, "unexpected certificate issuer signature algorithm")
        fingerprints = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                        for name, path in (("ca_pem", self.ca), ("server_pem", self.cert))}
        public = ROOT / ".plan/evidence/raw/P01/certificates"
        self.guard_output(public, ROOT, directory=True)
        public.mkdir(parents=True, exist_ok=True)
        for path in (self.ca, self.cert):
            self.guard_output(public / path.name, ROOT)
            shutil.copyfile(path, public / path.name)
        report = {"status": "PASS", "purpose": "P01 TLS base smoke, not payment evidence",
                  "assertions": self.assertions, "skipped": 0, "connections": results,
                  "certificate": {"public_key_type": "ECDSA P-256", "issuer_signature_algorithm": "ecdsa-with-SHA256",
                                  "handshake_certificate_verify_algorithm": None, "reason": "not measured",
                                  "same_chain_for_both_profiles": True, "sha256": fingerprints}}
        output = ROOT / ".runtime/tls-base"
        self.guard_output(output, ROOT, directory=True)
        output.mkdir(parents=True, exist_ok=True)
        self.guard_output(output / "smoke-report.json", ROOT)
        atomic_json(output / "smoke-report.json", report)
        print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "start", "stop", "smoke", "restart"))
    args = parser.parse_args()
    service = TLSBase()
    if args.action == "init":
        service.initialize()
    elif args.action == "smoke":
        service.smoke()
    elif args.action == "restart":
        service.stop()
        service.start()
        service.smoke()
    else:
        getattr(service, args.action)()


if __name__ == "__main__":
    main()
