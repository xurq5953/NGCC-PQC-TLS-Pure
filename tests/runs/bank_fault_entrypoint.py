"""Test-only ASGI entrypoint that delays one owned Run's bank response body.

The bank route and its database transaction complete before response streaming
starts. A private per-Run marker enables six response chunks spaced 25 RAW seconds
apart, exceeding the frozen curl 120-second deadline while keeping each upstream
read gap below the owned gateway's 120-second read timeout. There is no HTTP
fault-control route and no caller-selectable path, URL, or delay.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from app.business.pqc.orchestration import runtime_files
from tools.contracts.canonical_encoding import load_json
from worker.pqc.entrypoint import app as bank_application

_PACKETS_PATH = "/api/pqc/v1/bank/packets"
_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_BODY_LIMIT = 16 * 1024 * 1024
_CHUNKS = 6
_CHUNK_DELAY_SECONDS = 25.1
_RESPONSE_HOLD_SECONDS = 90.0
_RESPONSE_HOLD_POLL_SECONDS = 0.05


async def _await_curl_chunk_delay() -> None:
    """Keep the fixed timeout stimulus in the frozen libcurl's timer domain."""
    deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + _CHUNK_DELAY_SECONDS
    while True:
        remaining = deadline - time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
        if remaining <= 0:
            return
        await asyncio.sleep(min(remaining, 1.0))


def _claim_first_accepted_response(body: bytes, response_status: int | None, response_body: bytes) -> dict[str, Any] | None:
    """Claim one real, complete 100-item success response for an exact Run."""
    if response_status != 200:
        return None
    try:
        packet = load_json(body)
        result = load_json(response_body)
    except Exception:
        return None
    if not isinstance(packet, dict) or set(packet) != {"run_id", "packet_id", "request_id", "records"}:
        return None
    run_id, packet_id, request_id, records = (packet.get("run_id"), packet.get("packet_id"), packet.get("request_id"), packet.get("records"))
    if (
        not isinstance(run_id, str)
        or not _RUN_ID.fullmatch(run_id)
        or not isinstance(packet_id, str)
        or not _RUN_ID.fullmatch(packet_id)
        or not isinstance(request_id, str)
        or not _RUN_ID.fullmatch(request_id)
        or not isinstance(records, list)
        or len(records) != 100
        or any(not isinstance(record, dict) or not isinstance(record.get("payment_id"), str) for record in records)
    ):
        return None
    try:
        marker = load_json(runtime_files.read(runtime_files.run_directory(run_id) / "gate-response-hold.json", 4096))
    except (FileNotFoundError, OSError, ValueError):
        return None
    if marker != {"run_id": run_id, "policy": "hold-first-accepted-response-v1"}:
        return None
    expected_payment_ids = [record["payment_id"] for record in records]
    items = result.get("items") if isinstance(result, dict) else None
    item_ids = [item.get("payment_id") for item in items if isinstance(item, dict)] if isinstance(items, list) else []
    if (
        not isinstance(result, dict)
        or result.get("schema_version") != "1.0.0"
        or result.get("run_id") != run_id
        or result.get("packet_id") != packet_id
        or result.get("request_id") != request_id
        or result.get("accepted_count") != 100
        or result.get("rejected_count") != 0
        or result.get("duplicate_count") != 0
        or not isinstance(items, list)
        or len(items) != 100
        or item_ids != expected_payment_ids
        or any(item.get("state") != "ACCEPTED" or item.get("valid") is not True or item.get("duplicate") is not False for item in items)
    ):
        return None
    acknowledgment = {
        "run_id": run_id,
        "packet_id": packet_id,
        "request_id": request_id,
        "policy": "response-held-v1",
        "accepted_count": 100,
        "rejected_count": 0,
        "duplicate_count": 0,
    }
    try:
        runtime_files.write_once(runtime_files.run_directory(run_id) / "gate-response-held.json", runtime_files.json_bytes(acknowledgment))
    except FileExistsError:
        return None
    return acknowledgment


async def _await_response_release(held: dict[str, Any]) -> None:
    run_id = held["run_id"]
    root = runtime_files.run_directory(run_id)
    release = {"run_id": run_id, "policy": "release-first-accepted-response-v1"}
    deadline = asyncio.get_running_loop().time() + _RESPONSE_HOLD_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        try:
            marker = load_json(runtime_files.read(root / "gate-response-release.json", 4096))
        except (FileNotFoundError, OSError, ValueError):
            marker = None
        if marker == release:
            acknowledged = {
                "run_id": run_id,
                "packet_id": held["packet_id"],
                "request_id": held["request_id"],
                "policy": "response-released-v1",
            }
            try:
                runtime_files.write_once(root / "gate-response-released.json", runtime_files.json_bytes(acknowledged))
            except FileExistsError:
                pass
            return
        await asyncio.sleep(_RESPONSE_HOLD_POLL_SECONDS)
    expired = {
        "run_id": run_id,
        "packet_id": held["packet_id"],
        "request_id": held["request_id"],
        "policy": "response-hold-expired-v1",
    }
    try:
        runtime_files.write_once(root / "gate-response-expired.json", runtime_files.json_bytes(expired))
    except FileExistsError:
        pass


def _target_run(body: bytes) -> str | None:
    try:
        packet = load_json(body)
    except Exception:
        return None
    if not isinstance(packet, dict) or set(packet) != {"run_id", "packet_id", "request_id", "records"}:
        return None
    run_id = packet.get("run_id")
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        return None
    try:
        marker = load_json(runtime_files.read(runtime_files.run_directory(run_id) / "gate-delay.json", 4096))
    except (FileNotFoundError, OSError, ValueError):
        return None
    if marker != {"run_id": run_id, "policy": "delay-response-v1"}:
        return None
    return run_id


async def _read_body(receive: Any) -> bytes | None:
    chunks = bytearray()
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            return None
        data = message.get("body", b"")
        if not isinstance(data, bytes) or len(chunks) + len(data) > _BODY_LIMIT:
            return None
        chunks.extend(data)
        if not message.get("more_body", False):
            return bytes(chunks)


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope.get("type") != "http" or scope.get("method") != "POST" or scope.get("path") != _PACKETS_PATH:
        await bank_application(scope, receive, send)
        return

    body = await _read_body(receive)
    if body is None:
        await bank_application(scope, receive, send)
        return

    received = False

    async def replay_receive() -> dict[str, Any]:
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    messages: list[dict[str, Any]] = []

    async def collect(message: dict[str, Any]) -> None:
        messages.append(dict(message))

    await bank_application(scope, replay_receive, collect)

    response_start = next((message for message in messages if message.get("type") == "http.response.start"), None)
    response_body = b"".join(message.get("body", b"") for message in messages if message.get("type") == "http.response.body" and isinstance(message.get("body", b""), bytes))
    held = _claim_first_accepted_response(body, response_start.get("status") if response_start is not None else None, response_body)
    if held is not None:
        await _await_response_release(held)
        for message in messages:
            await send(message)
        return
    target_run = _target_run(body)
    if target_run is None or response_start is None or response_start.get("status") != 200 or len(response_body) < _CHUNKS:
        for message in messages:
            await send(message)
        return

    await send(response_start)
    for index in range(_CHUNKS):
        start = len(response_body) * index // _CHUNKS
        end = len(response_body) * (index + 1) // _CHUNKS
        await send({"type": "http.response.body", "body": response_body[start:end], "more_body": index + 1 < _CHUNKS})
        if index + 1 < _CHUNKS:
            await _await_curl_chunk_delay()
