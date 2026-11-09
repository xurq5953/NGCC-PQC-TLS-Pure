"""Exact context-bound bytes passed to the existing native Sign/Verify ABI."""

from __future__ import annotations

import hashlib
import re
import struct
from typing import Any
from uuid import UUID

from tools.contracts.errors import ContractError

from .dataset import MAX_ENCODED_ITEM
from .types import uuid_text

PREFIX = b"NGCC-BENCH-1\0"
FIXED_PREFIX = b"NGCC-BENCH-4\0"
HEADER = struct.Struct(">16s16sII32s32sI")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def encode(group_id: str, case_id: str, repeat_index: int, item_index: int, dataset_digest: str, config_digest: str, raw_payload: bytes, spec_version: str = "bench-1") -> bytes:
    uuid_text(group_id)
    uuid_text(case_id)
    if (
        spec_version not in {"bench-1", "bench-4"}
        or type(repeat_index) is not int
        or not 1 <= repeat_index <= 200
        or type(item_index) is not int
        or not 1 <= item_index <= (2000 if spec_version == "bench-4" else 100)
    ):
        raise ContractError("SCHEMA_INVALID", "Envelope indices are outside TLS attempt bounds")
    if not isinstance(dataset_digest, str) or not SHA256.fullmatch(dataset_digest) or not isinstance(config_digest, str) or not SHA256.fullmatch(config_digest):
        raise ContractError("SCHEMA_INVALID", "Envelope requires SHA256 digests")
    if type(raw_payload) is not bytes or not 1 <= len(raw_payload) <= MAX_ENCODED_ITEM:
        raise ContractError("LIMIT_EXCEEDED", "Envelope raw content is outside the fixed bounds")
    return (
        (FIXED_PREFIX if spec_version == "bench-4" else PREFIX)
        + HEADER.pack(UUID(group_id).bytes, UUID(case_id).bytes, repeat_index, item_index, bytes.fromhex(dataset_digest), bytes.fromhex(config_digest), len(raw_payload))
        + raw_payload
    )


def decode(payload: bytes) -> dict[str, Any]:
    if type(payload) is not bytes or not payload.startswith((PREFIX, FIXED_PREFIX)) or len(payload) < len(PREFIX) + HEADER.size:
        raise ContractError("INVALID_ENCODING", "Envelope header is invalid")
    group, case, repeat, item, data_sha, config_sha, length = HEADER.unpack_from(payload, len(PREFIX))
    raw = payload[len(PREFIX) + HEADER.size :]
    if length != len(raw):
        raise ContractError("INVALID_ENCODING", "Envelope length does not match the received bytes")
    result = {
        "group_id": str(UUID(bytes=group)),
        "case_id": str(UUID(bytes=case)),
        "repeat_index": repeat,
        "item_index": item,
        "dataset_digest": data_sha.hex(),
        "config_digest": config_sha.hex(),
        "raw_payload": raw,
    }
    if payload.startswith(FIXED_PREFIX):
        result["spec_version"] = "bench-4"
    # One validation path for decoded and locally prepared envelopes.
    encode(**result)
    return result


def check_context(payload: bytes, context: dict, *, repeat_index: int, item_index: int) -> None:
    decoded = decode(payload)
    if bool(context.get("workload_profile_id")) != (decoded.get("spec_version") == "bench-4"):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Envelope version differs from its immutable context")
    expected = {key: context[key] for key in ("group_id", "case_id", "dataset_digest", "config_digest")}
    expected.update(repeat_index=repeat_index, item_index=item_index)
    if any(decoded[key] != value for key, value in expected.items()):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Received envelope identity differs from the registered case")
    if hashlib.sha256(decoded["raw_payload"]).hexdigest() != context["payload_digests"][item_index - 1]:
        raise ContractError("CONTENT_CONFLICT", "Received content differs from the registered dataset")
