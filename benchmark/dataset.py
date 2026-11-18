"""Fixed data generation and the content-only dataset digest."""

from __future__ import annotations

import base64
import hashlib
import secrets
import struct
from collections.abc import Sequence
from typing import TYPE_CHECKING

from tools.contracts.errors import ContractError

if TYPE_CHECKING:
    from .workloads import Workload

COUNT = 100
RAW_SIZE = 256
MAX_ENCODED_ITEM = 3072
GENERATOR_VERSION = "shake256-ngcc-data-1"


def validate_items(items: Sequence[bytes], workload: Workload | None = None) -> tuple[bytes, ...]:
    from .workloads import validate_payloads

    payloads = tuple(items)
    if workload is not None:
        validate_payloads(payloads, workload)
    elif len(payloads) != COUNT or any(type(item) is not bytes or not 1 <= len(item) <= MAX_ENCODED_ITEM for item in payloads):
        raise ContractError("LIMIT_EXCEEDED", "A protocol dataset must contain exactly 100 nonempty items of at most 3072 bytes")
    return payloads


def generate(seed: int | None = None, workload: Workload | None = None) -> tuple[int, tuple[bytes, ...]]:
    seed = secrets.randbits(32) if seed is None else seed
    if type(seed) is not int or not 0 <= seed <= 0xFFFFFFFF:
        raise ContractError("SCHEMA_INVALID", "Generator seed must be uint32")
    if workload is not None:
        domain = b"NGCC-TRANSFER-DATA-1\0" + bytes.fromhex(workload.id.removeprefix("transfer-"))
        return seed, tuple(hashlib.shake_256(domain + struct.pack(">II", seed, index)).digest(workload.item_bytes) for index in range(1, workload.item_count + 1))
    return seed, tuple(hashlib.shake_256(b"NGCC-DATA-1\0" + struct.pack(">II", seed, index)).digest(RAW_SIZE) for index in range(1, COUNT + 1))


def content_digest(items: Sequence[bytes], workload: Workload | None = None) -> str:
    items = validate_items(items, workload)
    domain = b"NGCC-DATASET-1\0" if workload is None else b"NGCC-TRANSFER-DATASET-1\0" + workload.id.encode() + b"\0"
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
