"""Fixed data generation and the content-only dataset digest."""

from __future__ import annotations

import base64
import hashlib
import secrets
import struct
from collections.abc import Sequence

from tools.contracts.errors import ContractError

COUNT = 100
RAW_SIZE = 256
MAX_ENCODED_ITEM = 3072
GENERATOR_VERSION = "shake256-ngcc-data-1"


def validate_items(items: Sequence[bytes], workload_profile_id: str | None = None) -> tuple[bytes, ...]:
    from .workloads import get_profile, validate_payloads

    count = COUNT if workload_profile_id is None else get_profile(workload_profile_id).item_count
    if len(items) != count or any(type(item) is not bytes or not 1 <= len(item) <= MAX_ENCODED_ITEM for item in items):
        raise ContractError("LIMIT_EXCEEDED", f"A dataset must contain exactly {count} nonempty items of at most 3072 bytes")
    if workload_profile_id is not None:
        validate_payloads(tuple(items), workload_profile_id)
    return tuple(items)


def generate(seed: int | None = None) -> tuple[int, tuple[bytes, ...]]:
    seed = secrets.randbits(32) if seed is None else seed
    if type(seed) is not int or not 0 <= seed <= 0xFFFFFFFF:
        raise ContractError("SCHEMA_INVALID", "Generator seed must be uint32")
    return seed, tuple(hashlib.shake_256(b"NGCC-DATA-1\0" + struct.pack(">II", seed, index)).digest(RAW_SIZE) for index in range(1, COUNT + 1))


def content_digest(items: Sequence[bytes], workload_profile_id: str | None = None) -> str:
    items = validate_items(items, workload_profile_id)
    domain = b"NGCC-DATASET-1\0" if workload_profile_id is None else b"NGCC-DATASET-2\0financial-fixed-1\0" + workload_profile_id.encode() + b"\0"
    checksum = hashlib.sha256(domain + struct.pack(">I", len(items)))
    for item in items:
        checksum.update(struct.pack(">I", len(item)))
        checksum.update(item)
    return checksum.hexdigest()


def decode_item(value: str, *, maximum: int = MAX_ENCODED_ITEM) -> bytes:
    if type(value) is not str or not 1 <= len(value) <= 4 * ((maximum + 2) // 3):
        raise ContractError("INVALID_BASE64", "Encoded item is empty or exceeds its bound")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, UnicodeError) as error:
        raise ContractError("INVALID_BASE64", "Item is not strict Base64") from error
    if not 1 <= len(raw) <= maximum or base64.b64encode(raw).decode("ascii") != value:
        raise ContractError("INVALID_BASE64", "Item is not canonical bounded Base64")
    return raw
