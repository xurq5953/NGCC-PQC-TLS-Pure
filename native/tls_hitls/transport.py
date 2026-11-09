"""Fresh HTTP/1.1 connections over openHiTLS for the local experiment worker."""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import secrets
import selectors
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from .socket_api import TLSError, TLSStream, library

PATH = "/api/pqc/v1/bench-receiver/packets"
MAX_BODY = 16 * 1024 * 1024


def server_command(config: Path) -> list[str]:
    return [sys.executable, "-m", "native.tls_hitls.transport", "serve", str(config)]


def probe_command(config: Path, profile_id: str, ca: Path) -> list[str]:
    return [sys.executable, "-m", "native.tls_hitls.transport", "probe", str(config), profile_id, str(ca)]


def request_command(config: Path, profile_id: str, ca: Path, client_headers: Path, request: Path, body: Path, headers: Path) -> list[str]:
    return [sys.executable, "-m", "native.tls_hitls.transport", "request", str(config), profile_id, str(ca), str(client_headers), str(request), str(headers), "--output", str(body)]


def profile(config: Path, profile_id: str) -> dict:
    return next(row for row in json.loads(config.read_bytes())["profiles"] if row["id"] == profile_id)


def probe(config: Path, profile_id: str, ca: Path) -> dict:
    row = profile(config, profile_id)
    with socket.create_connection(("127.0.0.1", row["port"]), timeout=10) as sock, TLSStream(sock, row, server=False, ca=ca) as stream:
        facts = stream.facts
        return {
            "group": facts.group,
            "signature": facts.signature,
            "cipher": facts.cipher,
            "protocol": "TLSv1.3",
            "verified": True,
            "leaf_der_sha256": bytes(facts.leaf).hex(),
            "session_reused": bool(facts.reused),
        }


def send_response(stream: TLSStream, status: int, body: bytes, request_id: str, *, keepalive: bool = False) -> bytes:
    head = (
        f"HTTP/1.1 {status} {http.client.responses.get(status, 'Response')}\r\n"
        f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\nConnection: {'keep-alive' if keepalive else 'close'}\r\nX-PQFIN-Request-ID: {request_id}\r\n\r\n"
    ).encode("ascii")
    stream.send(head)
    stream.send(body)
    return head


def handle(config: dict, row: dict, sock: socket.socket, token: str) -> None:
    with TLSStream(sock, row, server=True, timeout_s=10) as stream, io.BufferedReader(stream) as reader:
        connection_id = secrets.token_hex(12)
        deadline = time.monotonic() + 60
        for count in range(1, 2101):
            if time.monotonic() >= deadline or not handle_request(config, row, stream, reader, token, connection_id, count):
                return


def handle_request(config: dict, row: dict, stream: TLSStream, reader: io.BufferedReader, token: str, connection_id: str, count: int) -> bool:
    request = reader.readline(8193)
    if not request:
        return False  # Handshake-only probe.
    request_id = secrets.token_hex(16)
    if request != f"POST {PATH} HTTP/1.1\r\n".encode():
        send_response(stream, 404, b"{}", request_id)
        return False
    headers = http.client.parse_headers(reader)
    lengths = headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not lengths[0].isdecimal() or len(lengths[0]) > 9 or int(lengths[0]) > MAX_BODY or headers.get("Transfer-Encoding"):
        send_response(stream, 400, b"{}", request_id)
        return False
    size = int(lengths[0])
    body = reader.read(size)
    if len(body) != size:
        raise OSError("Incomplete HTTP request body")
    keepalive = headers.get("Connection", "").lower() != "close"
    trusted = {
        "Internal-Token": token,
        "Request-ID": request_id,
        "TLS-Profile": row["id"],
        "TLS-Version": "TLSv1.3",
        "TLS-Group": f"0x{stream.facts.group:04x}",
        "TLS-Cipher": row.get("cipher", "TLS_AES_256_GCM_SHA384"),
        "Connection-ID": connection_id,
        "Connection-Requests": str(count),
        "Session-Reused": ".",
        "Early-Data": "0",
    }
    outgoing = {"Content-Type": "application/json", "Connection": "close", **{"X-PQFIN-" + k: v for k, v in trusted.items()}}
    if auth := headers.get("Authorization"):
        outgoing["Authorization"] = auth
    upstream = http.client.HTTPConnection("127.0.0.1", config["upstream_port"], timeout=120)
    try:
        upstream.request("POST", PATH, body=body, headers=outgoing)
        response = upstream.getresponse()
        packet = response.read(MAX_BODY + 1)
        if len(packet) > MAX_BODY:
            raise OSError("Upstream response exceeds limit")
        event = {
            "nginx_request_id": request_id,
            "profile_id": row["id"],
            "protocol": "TLSv1.3",
            "group": trusted["TLS-Group"],
            "cipher": trusted["TLS-Cipher"],
            "connection_id": connection_id,
            "connection_requests": str(count),
            "session_reused": ".",
            "early_data": "0",
            "status": response.status,
            **{
                field: response.getheader("X-Bench-" + name, "")
                for field, name in (("group_id", "Group-ID"), ("case_id", "Case-ID"), ("repeat_index", "Repeat-Index"), ("client_request_id", "Client-Request-ID"))
            },
        }
        with Path(config["access_log"]).open("a", encoding="utf-8") as log:
            log.write(json.dumps(event) + "\n")
        send_response(stream, response.status, packet, request_id, keepalive=keepalive)
    finally:
        upstream.close()
    return keepalive


def serve(path: Path) -> None:
    config = json.loads(path.read_bytes())
    token = Path(config["internal_token_file"]).read_text().strip()
    ready = path.with_suffix(".ready")
    library()
    slots = threading.BoundedSemaphore(16)

    def worker(client: socket.socket, row: dict) -> None:
        try:
            with client:
                handle(config, row, client, token)
        except (OSError, ValueError, http.client.HTTPException) as error:
            print(str(error), file=sys.stderr, flush=True)
        finally:
            slots.release()

    with ExitStack() as stack, ThreadPoolExecutor(max_workers=16) as executor:
        selector = stack.enter_context(selectors.DefaultSelector())
        for row in config["profiles"]:
            listener = stack.enter_context(socket.socket())
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", row["port"]))
            listener.listen()
            selector.register(listener, selectors.EVENT_READ, row)
        ready.write_text(str(os.getpid()))
        try:
            while True:
                for key, _ in selector.select():
                    client, _ = key.fileobj.accept()
                    if slots.acquire(blocking=False):
                        executor.submit(worker, client, key.data)
                    else:
                        client.close()
        finally:
            ready.unlink(missing_ok=True)


def request(config: Path, identity: str, ca: Path, authorization: Path, payload: Path, output: Path, headers_file: Path) -> None:
    row = profile(config, identity)
    body = payload.read_bytes()
    auth = authorization.read_text().strip()
    if not auth.lower().startswith("authorization:") or "\r" in auth or "\n" in auth or len(body) > MAX_BODY:
        raise ValueError("Invalid request headers or payload")
    library()
    start = time.monotonic()
    with socket.create_connection(("127.0.0.1", row["port"]), timeout=10) as sock:
        connected = time.monotonic() - start
        with TLSStream(sock, row, server=False, ca=ca) as stream, io.BufferedReader(stream) as reader:
            handshaken = time.monotonic() - start
            stream.send((f"POST {PATH} HTTP/1.1\r\nHost: localhost\r\n{auth}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode("ascii"))
            stream.send(body)
            first = reader.read(1)
            first_byte = time.monotonic() - start
            line = first + reader.readline(8192)
            parts = line.decode("ascii").rstrip().split(" ", 2)
            if len(parts) < 2 or parts[0] != "HTTP/1.1" or not parts[1].isdigit():
                raise ValueError("Malformed HTTP/1.1 status")
            headers = http.client.parse_headers(reader)
            length = int(headers["Content-Length"])
            if not 0 <= length <= MAX_BODY:
                raise ValueError("Invalid gateway response size")
            result = reader.read(length)
            if len(result) != length:
                raise ValueError("Incomplete gateway response body")
            total = time.monotonic() - start
            headers_file.write_bytes(line + b"".join(f"{k}: {v}\r\n".encode("latin1") for k, v in headers.items()) + b"\r\n")
            output.write_bytes(result)
    print(
        json.dumps({
            "http_code": parts[1],
            "http_version": "1.1",
            "num_connects": "1",
            "size_upload": str(len(body)),
            "size_download": str(len(result)),
            **{key: f"{val:.6f}" for key, val in (("time_namelookup", 0), ("time_connect", connected), ("time_appconnect", handshaken), ("time_starttransfer", first_byte), ("time_total", total))},
        })
    )


def persistent(config: Path, identity: str, ca: Path) -> None:
    """Length-framed worker, owning exactly one TLSStream until EOF or failure."""
    row = profile(config, identity)
    with socket.create_connection(("127.0.0.1", row["port"]), timeout=10) as sock, TLSStream(sock, row, server=False, ca=ca, timeout_s=10) as stream, io.BufferedReader(stream) as reader:
        output, source = sys.stdout.buffer, sys.stdin.buffer
        output.write(struct.pack(">I", 0))
        output.flush()
        for _ in range(2000):
            frame = source.read(4)
            if not frame:
                return
            if len(frame) != 4 or not 0 < (length := struct.unpack(">I", frame)[0]) <= 1024 * 1024:
                raise ValueError("Invalid request frame")
            raw = source.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete request frame")
            stream.send(raw)
            status = reader.readline(8193)
            if not status.startswith(b"HTTP/1.1 ") or len(status) > 8192:
                raise ValueError("Invalid HTTP status")
            headers = http.client.parse_headers(reader)
            lengths = headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isdecimal() or not 0 <= int(lengths[0]) <= 1024 * 1024 or headers.get("Transfer-Encoding"):
                raise ValueError("Invalid response framing")
            body = reader.read(int(lengths[0]))
            if len(body) != int(lengths[0]):
                raise ValueError("Incomplete response")
            response = status + b"".join(f"{key}: {value}\r\n".encode("latin1") for key, value in headers.items()) + b"\r\n" + body
            output.write(struct.pack(">I", len(response)) + response)
            output.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("serve", "probe", "request", "persistent"):
        sub = commands.add_parser(name)
        sub.add_argument("config", type=Path)
        if name != "serve":
            sub.add_argument("profile_id")
            sub.add_argument("ca", type=Path)
        if name == "request":
            for field in ("authorization", "payload", "headers"):
                sub.add_argument(field, type=Path)
            sub.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "serve":
        serve(args.config)
    elif args.action == "probe":
        print(json.dumps(probe(args.config, args.profile_id, args.ca)))
    elif args.action == "persistent":
        persistent(args.config, args.profile_id, args.ca)
    else:
        try:
            request(args.config, args.profile_id, args.ca, args.authorization, args.payload, args.output, args.headers)
        except TLSError as error:
            print(error, file=sys.stderr)
            raise SystemExit(35) from error


if __name__ == "__main__":
    main()
