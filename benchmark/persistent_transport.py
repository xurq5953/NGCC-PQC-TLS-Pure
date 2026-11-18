"""Verified persistent HTTP/1.1 sessions on the selected, pinned TLS runtime."""

from __future__ import annotations

import hashlib
import os
import select
import shlex
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path

from native import toolchain as subprocess
from native.core.process_control import stop_group
from native.platform_support import library_name, require_linkage
from profiles.tls import benchmark_gateway as gateway
from tools.contracts.boundary import normalize_control
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError
from tools.runtime_sources import source_file

from .store import Store
from .types import canonical

BOUND = 1024 * 1024
SOURCE = source_file(Path(__file__).resolve().parents[1], "native/tls_reference/persistent_client.c")


def client_binary(profile: dict, store: Store) -> Path:
    """Link libcurl.a and libssl from the exact registered curl prefix, in WSL."""
    curl, _, _ = gateway.client_material(profile["id"])
    prefix = curl.parent.parent
    artifacts = [SOURCE, prefix / "lib/libcurl.a", prefix / "lib/" / library_name("ssl", 3), prefix / "lib/" / library_name("crypto", 3)]
    if sys.platform not in {"linux", "darwin"} or any(not path.is_file() for path in artifacts):
        raise ContractError("PROFILE_UNVERIFIED", "Persistent client requires the locked Linux libcurl/TLS prefix")
    checksum = hashlib.sha256(b"".join(hashlib.sha256(path.read_bytes()).digest() for path in artifacts)).hexdigest()
    root = store.path("clients", checksum)
    binary = root / "persistent-client"
    with store.lock("persistent-build"):
        if not binary.exists():
            store.directory(root)
            config = prefix / "bin/curl-config"
            flags = subprocess.run([str(config), "--static-libs"], check=True, capture_output=True, text=True, timeout=10).stdout
            command = [
                "cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I" + str(prefix / "include"),
                str(SOURCE),
                "-o",
                str(binary),
                "-L" + str(prefix / "lib"),
                "-Wl,-rpath," + str(prefix / "lib"),
                *shlex.split(flags),
            ]
            built = subprocess.run(command, capture_output=True, timeout=60)
            if built.returncode:
                binary.unlink(missing_ok=True)
                raise ContractError("PROFILE_UNVERIFIED", "Pinned persistent TLS client did not compile: " + built.stderr.decode(errors="replace")[-2000:])
            binary.chmod(0o700)
            store.write_json(root / "build.json", {"inputs_digest": checksum, "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest()})
        saved = store.read_json(root / "build.json")
        if hashlib.sha256(binary.read_bytes()).hexdigest() != saved["binary_sha256"]:
            raise ContractError("CONTENT_CONFLICT", "Persistent client executable changed")
        linked = subprocess.run(["ldd", str(binary)], env=gateway.process_environment(profile["id"]), capture_output=True, text=True, timeout=10).stdout
        try:
            require_linkage(linked, prefix, ("libssl.so.3", "libcrypto.so.3"))
        except RuntimeError as error:
            raise ContractError("PROFILE_UNVERIFIED", "Persistent client linked a different TLS library") from error
    return binary


class Session:
    """A single owned subprocess/socket. Errors permanently retire the connection."""

    def __init__(
        self, profile: dict, store: Store, experiment_gateway: object, *, binary: Path | None = None, cancelled: Callable[[], bool] = lambda: False, material: tuple[Path, Path, Path] | None = None
    ) -> None:
        self.profile, self.store, self.cancelled = profile, store, cancelled
        self.count = 0
        self.connection_id = None
        _, ca, auth = gateway.client_material(profile["id"]) if material is None else material
        self.event_cursor = {}
        authorization = auth.read_bytes().strip()
        if not authorization.lower().startswith(b"authorization:") or b"\n" in authorization or b"\r" in authorization:
            raise ContractError("UNAUTHORIZED", "Invalid locked client authorization header")
        self.authorization = authorization
        if profile.get("tls_backend_id") == "openhitls":
            argv = [sys.executable, "-m", "native.tls_hitls.transport", "persistent", str(experiment_gateway.root / "openhitls.json"), profile["id"], str(ca)]
        else:
            if binary is None:
                raise ContractError("PROFILE_UNVERIFIED", "Pinned persistent client is not built")
            argv = [str(binary), f"https://localhost:{profile['port']}", str(ca), profile["expected_group"], profile.get("cipher", "TLS_AES_128_GCM_SHA256")]
        self.process = subprocess.Popen(
            argv, cwd=gateway.ROOT, env=gateway.process_environment(profile["id"]), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077
        )
        try:
            if self._read(4, time.monotonic() + 15) != b"\0" * 4:
                raise ContractError("TLS_HANDSHAKE_FAILED", "Persistent TLS client did not establish its connection")
        except BaseException:
            self.close()
            raise

    def _read(self, count: int, deadline: float) -> bytes:
        result = bytearray()
        while len(result) < count:
            if self.cancelled():
                raise ContractError("CANCELLED", "Business cycle cancelled")
            if time.monotonic() >= deadline:
                raise ContractError("NETWORK_TIMEOUT", "Persistent TLS response deadline exceeded")
            if not select.select([self.process.stdout], [], [], 0.05)[0]:
                continue
            part = os.read(self.process.stdout.fileno(), count - len(result))
            if not part:
                raise ContractError("TLS_TRANSPORT_ERROR", "Persistent TLS connection closed; no automatic reconnect")
            result.extend(part)
        return bytes(result)

    def send(self, packet: dict) -> dict:
        body = canonical(packet)
        head = (
            b"POST /api/pqc/v1/bench-receiver/packets HTTP/1.1\r\nHost: localhost\r\n"
            + self.authorization
            + b"\r\nContent-Type: application/json\r\nConnection: keep-alive\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
        )
        raw = head + body
        if len(raw) > BOUND:
            raise ContractError("LIMIT_EXCEEDED", "HTTP frame exceeds its fixed bound")
        try:
            self.process.stdin.write(struct.pack(">I", len(raw)) + raw)
            self.process.stdin.flush()
            deadline = time.monotonic() + 12
            length = struct.unpack(">I", self._read(4, deadline))[0]
            if not 0 < length <= BOUND:
                raise ContractError("RESULT_INCOMPLETE", "Persistent response frame is invalid")
            response = self._read(length, deadline)
        except (BrokenPipeError, OSError) as error:
            raise ContractError("TLS_TRANSPORT_ERROR", "Persistent TLS connection failed; request is not retried") from error
        headers, separator, payload = response.partition(b"\r\n\r\n")
        lines = headers.split(b"\r\n")
        if not separator or not lines[0].startswith(b"HTTP/1.1 "):
            raise ContractError("RESULT_INCOMPLETE", "Malformed persistent HTTP response")
        fields = {}
        for line in lines[1:]:
            name, colon, value = line.partition(b":")
            name = name.lower()
            if not colon or name in fields:
                raise ContractError("RESULT_INCOMPLETE", "Duplicate or malformed response header")
            fields[name] = value.strip()
        if fields.get(b"content-length") != str(len(payload)).encode():
            raise ContractError("RESULT_INCOMPLETE", "Persistent HTTP message boundary differs")
        status = int(lines[0].split(b" ")[1])
        if status != 200:
            raise ContractError("HTTP_ERROR", "Trusted receiver did not accept the request")
        response_id = fields.get(b"x-pqfin-request-id", b"").decode("ascii")
        self.count += 1
        evidence = gateway.read_access_event(response_id, packet, self.profile, group_id=packet["group_id"], connection_requests=self.count, event_cursor=self.event_cursor)
        if self.connection_id is not None and evidence["connection_id"] != self.connection_id:
            raise ContractError("PROFILE_MISMATCH", "Connection changed inside a persistent transfer cycle")
        self.connection_id = evidence["connection_id"]
        value = load_json(payload)
        if not isinstance(value, dict) or value.get("code") == "4400":
            raise ContractError("RESULT_INCOMPLETE", "Authenticated receiver rejected the fixed request")
        return {
            "response": normalize_control(status, value),
            "tls_evidence": evidence,
            "http_request_body_bytes": len(body),
            "http_response_body_bytes": len(payload),
        }

    def close(self) -> None:
        if self.process.poll() is None:
            stop_group(self.process, kind="persistent-tls")
        for pipe in (self.process.stdin, self.process.stdout):
            if pipe:
                pipe.close()
