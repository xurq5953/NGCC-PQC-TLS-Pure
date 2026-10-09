"""Closed P09 lane-B ASGI stimuli; all ordinary requests use the P07 wrapper."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import re
import stat
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from app.business.pqc.orchestration import runtime_files
from tests.runs.bank_fault_entrypoint import app as p07_bank_app
from tools.contracts.canonical_encoding import load_json
from worker.pqc.entrypoint import app as production_bank_app

_PACKETS_PATH = "/api/pqc/v1/bank/packets"
_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_BODY_LIMIT = 16 * 1024 * 1024
_BARRIER_SECONDS = 30.0
_PACKET_KEYS = {"run_id", "packet_id", "request_id", "records"}


def _run_id(value: Any) -> str | None:
    if not isinstance(value, str) or not _RUN_ID.fullmatch(value):
        return None
    try:
        return value if str(UUID(value)) == value else None
    except (ValueError, TypeError, AttributeError):
        return None


def _marker(run_id: str, name: str, *, maximum: int = 4096) -> Any:
    try:
        return load_json(runtime_files.read(runtime_files.run_directory(run_id) / name, maximum))
    except (FileNotFoundError, OSError, ValueError):
        return None


async def _read_body(receive: Any) -> bytes | None:
    body = bytearray()
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            return None
        chunk = message.get("body", b"")
        if not isinstance(chunk, bytes) or len(body) + len(chunk) > _BODY_LIMIT:
            return None
        body.extend(chunk)
        if not message.get("more_body", False):
            return bytes(body)


def _replay(body: bytes, receive: Any) -> Any:
    yielded = False

    async def receive_once() -> dict[str, Any]:
        nonlocal yielded
        if not yielded:
            yielded = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return receive_once


def _request(body: bytes) -> dict[str, Any] | None:
    try:
        value = load_json(body)
    except Exception:
        return None
    if not isinstance(value, dict) or set(value) != _PACKET_KEYS:
        return None
    if _run_id(value.get("run_id")) is None or _run_id(value.get("packet_id")) is None or _run_id(value.get("request_id")) is None:
        return None
    if not isinstance(value.get("records"), list) or not value["records"]:
        return None
    return value


def _write_marker(run_id: str, name: str, value: dict[str, Any]) -> None:
    path = runtime_files.run_directory(run_id) / name
    runtime_files.write_once(path, runtime_files.json_bytes(value))


@contextmanager
def _run_marker_lock(run_id: str):
    """Serialize fixed state transitions across ASGI workers using one Run file."""
    path = runtime_files.run_directory(run_id) / "gate-p09-lane-b.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(descriptor)
    if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1):
        os.close(descriptor)
        raise RuntimeError("P09 lane-B lock is not an owned private regular file")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _publish_marker(run_id: str, name: str, value: dict[str, Any]) -> None:
    path = runtime_files.run_directory(run_id) / name
    if path.exists():
        runtime_files.publish_json(path, value)
    else:
        runtime_files.write_once(path, runtime_files.json_bytes(value))


def _write_failure_once(run_id: str, name: str, value: dict[str, Any]) -> None:
    path = runtime_files.run_directory(run_id) / name
    if not path.exists():
        runtime_files.write_once(path, runtime_files.json_bytes(value))


def _response_summary(messages: list[dict[str, Any]]) -> dict[str, Any]:
    start = next((item for item in messages if item.get("type") == "http.response.start"), None)
    body = b"".join(item.get("body", b"") for item in messages if item.get("type") == "http.response.body" and isinstance(item.get("body", b""), bytes))
    result: dict[str, Any] = {"status": None, "duplicate_count": None, "accepted_count": None}
    if start is not None:
        result["status"] = start.get("status")
    try:
        document = load_json(body)
    except Exception:
        document = None
    if isinstance(document, dict):
        result["duplicate_count"] = document.get("duplicate_count")
        result["accepted_count"] = document.get("accepted_count")
    return result


async def _capture_production(scope: dict[str, Any], receive: Any, body: bytes) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []

    async def collect(message: dict[str, Any]) -> None:
        messages.append(dict(message))

    await production_bank_app(scope, _replay(body, receive), collect)
    return messages


async def _concurrent_request(scope: dict[str, Any], receive: Any, send: Any, body: bytes, packet: dict[str, Any]) -> None:
    run_id = packet["run_id"]
    packet_id = packet["packet_id"]
    request_id = packet["request_id"]
    digest = hashlib.sha256(body).hexdigest()

    with _run_marker_lock(run_id):
        state = _marker(run_id, "gate-p09-concurrent-state.json")
        if state is None:
            state = {
                "run_id": run_id,
                "packet_id": packet_id,
                "request_id": request_id,
                "policy": "concurrent-identical-v1",
                "body_sha256": digest,
                "body_bytes": len(body),
                "arrivals": 1,
                "responses": [],
            }
            runtime_files.write_once(
                runtime_files.run_directory(run_id) / "gate-p09-concurrent-state.json",
                runtime_files.json_bytes(state),
            )
            _write_marker(
                run_id,
                "gate-p09-concurrent-arrival.json",
                {
                    **{key: value for key, value in state.items() if key != "responses"},
                },
            )
        elif state.get("arrivals") == 1:
            same_request = state.get("packet_id") == packet_id and state.get("request_id") == request_id and state.get("body_sha256") == digest and state.get("body_bytes") == len(body)
            if not same_request:
                _write_failure_once(
                    run_id,
                    "gate-p09-concurrent-mismatch.json",
                    {
                        "run_id": run_id,
                        "packet_id": packet_id,
                        "request_id": request_id,
                        "policy": "concurrent-identical-v1",
                        "first_sha256": state.get("body_sha256"),
                        "second_sha256": digest,
                    },
                )
                raise ConnectionAbortedError("P09 duplicate requests were not byte-identical")
            state["arrivals"] = 2
            _publish_marker(run_id, "gate-p09-concurrent-state.json", state)
            _write_marker(
                run_id,
                "gate-p09-concurrent-ready.json",
                {
                    "run_id": run_id,
                    "packet_id": packet_id,
                    "request_id": request_id,
                    "policy": "concurrent-identical-v1",
                    "body_sha256": digest,
                    "body_bytes": len(body),
                    "arrivals": 2,
                },
            )
        else:
            _write_failure_once(
                run_id,
                "gate-p09-concurrent-overflow.json",
                {
                    "run_id": run_id,
                    "packet_id": packet_id,
                    "request_id": request_id,
                    "policy": "concurrent-identical-v1",
                    "attempts_seen": state.get("arrivals", 2) + 1,
                },
            )
            raise ConnectionAbortedError("P09 bounded duplicate barrier already consumed")

    deadline = asyncio.get_running_loop().time() + _BARRIER_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        ready = _marker(run_id, "gate-p09-concurrent-ready.json")
        if ready is not None:
            break
        await asyncio.sleep(0.05)
    else:
        _write_failure_once(
            run_id,
            "gate-p09-concurrent-timeout.json",
            {
                "run_id": run_id,
                "packet_id": packet_id,
                "request_id": request_id,
                "policy": "concurrent-identical-v1",
                "arrivals": 1,
            },
        )
        raise ConnectionAbortedError("P09 duplicate barrier expired")

    messages = await _capture_production(scope, receive, body)
    summary = _response_summary(messages)
    for message in messages:
        await send(message)
    with _run_marker_lock(run_id):
        state = _marker(run_id, "gate-p09-concurrent-state.json")
        if not isinstance(state, dict) or state.get("arrivals") != 2:
            raise RuntimeError("P09 concurrent barrier state disappeared before real responses completed")
        responses = state.get("responses")
        if not isinstance(responses, list) or len(responses) >= 2:
            raise RuntimeError("P09 concurrent response count exceeded its closed two-request bound")
        responses.append(summary)
        _publish_marker(run_id, "gate-p09-concurrent-state.json", state)
        if len(responses) == 2:
            _write_marker(
                run_id,
                "gate-p09-concurrent-complete.json",
                {
                    "run_id": run_id,
                    "packet_id": packet_id,
                    "request_id": request_id,
                    "policy": "concurrent-identical-complete-v1",
                    "request_count": 2,
                    "body_sha256": digest,
                    "responses": list(responses),
                },
            )


async def _drop_response(scope: dict[str, Any], receive: Any, send: Any, body: bytes, packet: dict[str, Any]) -> None:
    run_id = packet["run_id"]
    first_call = {
        "run_id": run_id,
        "packet_id": packet["packet_id"],
        "request_id": packet["request_id"],
        "policy": "commit-then-truncate-v1",
        "request_count": 1,
    }
    try:
        _write_marker(run_id, "gate-p09-drop-attempt.json", first_call)
    except FileExistsError:
        _write_failure_once(
            run_id,
            "gate-p09-drop-repeated.json",
            {
                "run_id": run_id,
                "packet_id": packet["packet_id"],
                "request_id": packet["request_id"],
                "policy": "commit-then-truncate-v1",
                "request_count": 2,
            },
        )
        raise ConnectionAbortedError("P09 response-loss Run must never resubmit")

    messages = await _capture_production(scope, receive, body)
    start = next((item for item in messages if item.get("type") == "http.response.start"), None)
    response_body = b"".join(item.get("body", b"") for item in messages if item.get("type") == "http.response.body" and isinstance(item.get("body", b""), bytes))
    if start is None or start.get("status") != 200 or len(response_body) < 2:
        for message in messages:
            await send(message)
        _write_marker(
            run_id,
            "gate-p09-drop-unexpected-response.json",
            {
                "run_id": run_id,
                "packet_id": packet["packet_id"],
                "request_id": packet["request_id"],
                "policy": "commit-then-truncate-v1",
                "status": None if start is None else start.get("status"),
                "response_bytes": len(response_body),
            },
        )
        return

    from app.business.pqc.domain.models import Acceptance

    row = await Acceptance.get(run_id=UUID(run_id), payment_id=packet["records"][0]["payment_id"])
    if row.state != "ACCEPTED" or row.valid is not True:
        raise RuntimeError("P09 response-loss fixture requires the original committed Acceptance")
    prefix = response_body[: max(1, min(32, len(response_body) - 1))]
    content_length = next(
        (value for key, value in start.get("headers", []) if key.lower() == b"content-length"),
        None,
    )
    if content_length is None or content_length.decode("ascii", "strict") != str(len(response_body)):
        for message in messages:
            await send(message)
        _write_marker(
            run_id,
            "gate-p09-drop-unexpected-response.json",
            {
                "run_id": run_id,
                "packet_id": packet["packet_id"],
                "request_id": packet["request_id"],
                "policy": "commit-then-truncate-v1",
                "status": start["status"],
                "content_length": None if content_length is None else content_length.decode("ascii", "replace"),
                "response_bytes": len(response_body),
            },
        )
        return
    _write_marker(
        run_id,
        "gate-p09-drop-complete.json",
        {
            "run_id": run_id,
            "packet_id": packet["packet_id"],
            "request_id": packet["request_id"],
            "policy": "commit-then-truncate-v1",
            "request_count": 1,
            "status": start["status"],
            "content_length": None if content_length is None else content_length.decode("ascii", "strict"),
            "response_bytes": len(response_body),
            "delivered_prefix_bytes": len(prefix),
            "response_sha256": hashlib.sha256(response_body).hexdigest(),
            "acceptance": {
                "state": row.state,
                "valid": row.valid,
                "reason_code": row.reason_code,
                "payload_digest": row.payload_digest,
            },
        },
    )
    # Send the actual committed response's status, headers and a strict prefix.
    # The declared original Content-Length makes the transport observe truncation.
    await send(start)
    await send({"type": "http.response.body", "body": prefix, "more_body": True})
    raise ConnectionAbortedError("P09 deliberately truncates the already-committed response")


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """Delegate all ordinary traffic; only exact Run-owned markers enable stimuli."""
    if scope.get("type") != "http" or scope.get("method") != "POST" or scope.get("path") != _PACKETS_PATH:
        await p07_bank_app(scope, receive, send)
        return

    body = await _read_body(receive)
    if body is None:
        await p07_bank_app(scope, receive, send)
        return
    packet = _request(body)
    if packet is None:
        await p07_bank_app(scope, _replay(body, receive), send)
        return

    run_id = packet["run_id"]
    marker = _marker(run_id, "gate-p09-concurrent.json")
    if marker == {"run_id": run_id, "policy": "concurrent-identical-v1"}:
        await _concurrent_request(scope, receive, send, body, packet)
        return
    marker = _marker(run_id, "gate-p09-drop-response.json")
    if marker == {"run_id": run_id, "policy": "commit-then-truncate-v1"}:
        await _drop_response(scope, receive, send, body, packet)
        return
    await p07_bank_app(scope, _replay(body, receive), send)
