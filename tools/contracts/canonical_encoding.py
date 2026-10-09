"""Contract 1.0.0 B04/B05 reference bytes; no JSON serialization is signed."""
from __future__ import annotations
import base64
import hashlib
import json
import math
import re
import struct
import unicodedata
from .errors import ContractError

MAX_PAYLOAD = 4096
MAX_SIGNATURE = 1024 * 1024
PAY_MAGIC = b"PQFIN-PAY-V1\0"
DATA_MAGIC = b"PQFIN-DATASET-V1\0"
PAYMENT_FIELDS = ("payment_id", "payer_id", "payee_id", "amount_fen", "currency", "purpose")
CONTEXT_FIELDS = ("run_id", "dataset_id", "dataset_digest", "algorithm_id", "parameter_set_id", "key_id", "tls_profile_id")
ID = re.compile(r"^[\x21-\x7e]{1,64}$")
ALGORITHM_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")


def fail(code, message, field=None):
    raise ContractError(code, message, field)


def load_json(value: str | bytes):
    def pairs(items):
        result = {}
        for key, val in items:
            if key in result:
                fail("DUPLICATE_JSON_KEY", "duplicate JSON member", key)
            result[key] = val
        return result
    def constant(_):
        fail("INVALID_JSON", "non-finite JSON number")
    def finite_float(text):
        number = float(text)
        if not math.isfinite(number):
            fail("INVALID_JSON", "non-finite JSON number")
        return number
    try:
        if not isinstance(value, (str, bytes)):
            fail("INVALID_JSON", "JSON input must be UTF-8 bytes or text")
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="strict")
        if value.startswith("\ufeff"):
            fail("INVALID_JSON", "JSON BOM is forbidden")
        return json.loads(value, object_pairs_hook=pairs, parse_constant=constant, parse_float=finite_float)
    except ContractError:
        raise
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ContractError("INVALID_JSON", "invalid UTF-8 JSON") from error


def require_id(value, field, pattern=ID):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        fail("INVALID_ID", "invalid identifier", field)
    return value


def validate_payment(record):
    if not isinstance(record, dict) or set(record) != set(PAYMENT_FIELDS):
        fail("SCHEMA_INVALID", "payment requires exactly the canonical fields")
    for field in PAYMENT_FIELDS[:3]:
        require_id(record[field], field)
    amount = record["amount_fen"]
    if type(amount) is not int or not 1 <= amount <= 10**12:
        fail("INVALID_AMOUNT", "amount must be integer fen in range", "amount_fen")
    if record["currency"] != "CNY":
        fail("SCHEMA_INVALID", "currency must be CNY", "currency")
    purpose = record["purpose"]
    if not isinstance(purpose, str) or any(c in purpose for c in "\0\r\n") or unicodedata.normalize("NFC", purpose) != purpose:
        fail("INVALID_PURPOSE", "purpose must be NFC without NUL/CR/LF", "purpose")
    try:
        size = len(purpose.encode("utf-8", errors="strict"))
    except UnicodeError as error:
        raise ContractError("INVALID_PURPOSE", "purpose is not encodable as UTF-8") from error
    if not 1 <= size <= 256:
        fail("LIMIT_EXCEEDED", "purpose UTF-8 byte length out of range", "purpose")
    return record


def lp(value: str):
    data = value.encode("utf-8", errors="strict")
    return struct.pack(">I", len(data)) + data


def encode_record(record):
    validate_payment(record)
    return b"".join(lp(record[f]) for f in PAYMENT_FIELDS[:3]) + struct.pack(">Q", record["amount_fen"]) + lp(record["currency"]) + lp(record["purpose"])


def sorted_payments(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 1000:
        fail("LIMIT_EXCEEDED", "dataset record count out of range")
    for record in items:
        validate_payment(record)
    ordered = sorted(items, key=lambda item: item["payment_id"].encode("ascii"))
    if len({record["payment_id"] for record in ordered}) != len(ordered):
        fail("CONTENT_CONFLICT", "dataset contains duplicate payment_id")
    if sum(record["amount_fen"] for record in ordered) > 10**15:
        fail("LIMIT_EXCEEDED", "dataset total exceeds integer fen limit")
    return ordered


def encode_dataset(items):
    ordered = sorted_payments(items)
    return DATA_MAGIC + struct.pack(">I", len(ordered)) + b"".join(encode_record(record) for record in ordered)


def dataset_digest(items):
    return hashlib.sha256(encode_dataset(items)).hexdigest()


def validate_context(context):
    if not isinstance(context, dict) or set(context) != set(CONTEXT_FIELDS):
        fail("SCHEMA_INVALID", "signing context requires exactly seven canonical fields")
    for field in ("run_id", "dataset_id"):
        require_id(context[field], field, UUID)
    require_id(context["dataset_digest"], "dataset_digest", DIGEST)
    for field in ("algorithm_id", "parameter_set_id", "tls_profile_id"):
        require_id(context[field], field, ALGORITHM_ID)
    require_id(context["key_id"], "key_id")


def encode_payload(context, record):
    validate_context(context)
    result = PAY_MAGIC + b"".join(lp(context[field]) for field in CONTEXT_FIELDS) + encode_record(record)
    if len(result) > MAX_PAYLOAD:
        fail("LIMIT_EXCEEDED", "payload exceeds 4096 bytes")
    return result


class Reader:
    def __init__(self, value, limit):
        if not isinstance(value, bytes) or len(value) > limit:
            fail("LIMIT_EXCEEDED", "binary input out of bounds")
        self.data = value
        self.offset = 0

    def take(self, count):
        if count < 0 or count > len(self.data) - self.offset:
            fail("INVALID_ENCODING", "truncated binary field")
        start = self.offset
        self.offset += count
        return self.data[start:self.offset]

    def text(self, maximum):
        length = struct.unpack(">I", self.take(4))[0]
        if not 1 <= length <= maximum:
            fail("LIMIT_EXCEEDED", "length-prefixed field exceeds bounds")
        try:
            return self.take(length).decode("utf-8", errors="strict")
        except UnicodeError as error:
            raise ContractError("INVALID_ENCODING", "invalid UTF-8 binary field") from error

    def record(self):
        value = {field: self.text(64) for field in PAYMENT_FIELDS[:3]}
        value["amount_fen"] = struct.unpack(">Q", self.take(8))[0]
        value["currency"] = self.text(3)
        value["purpose"] = self.text(256)
        return validate_payment(value)

    def end(self):
        if self.offset != len(self.data):
            fail("TRAILING_BYTES", "canonical object has trailing bytes")


def decode_payload(value):
    reader = Reader(value, MAX_PAYLOAD)
    if reader.take(len(PAY_MAGIC)) != PAY_MAGIC:
        fail("INVALID_ENCODING", "incorrect payload domain prefix")
    context = {field: reader.text(64 if field == "dataset_digest" else 64) for field in CONTEXT_FIELDS}
    validate_context(context)
    record = reader.record()
    reader.end()
    return context, record


def decode_dataset(value):
    reader = Reader(value, 1024 * 1024)
    if reader.take(len(DATA_MAGIC)) != DATA_MAGIC:
        fail("INVALID_ENCODING", "incorrect dataset domain prefix")
    count = struct.unpack(">I", reader.take(4))[0]
    if not 1 <= count <= 1000:
        fail("LIMIT_EXCEEDED", "dataset count out of range")
    items = [reader.record() for _ in range(count)]
    reader.end()
    if items != sorted_payments(items):
        fail("INVALID_ENCODING", "dataset records are not in canonical ASCII order")
    return items


def decode_base64(value, max_bytes):
    if not isinstance(value, str) or len(value) > 4 * ((max_bytes + 2) // 3):
        fail("LIMIT_EXCEEDED", "base64 input exceeds bounds")
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, UnicodeError) as error:
        raise ContractError("INVALID_BASE64", "invalid standard base64") from error
    if not result or len(result) > max_bytes:
        fail("LIMIT_EXCEEDED", "decoded bytes out of bounds")
    if base64.b64encode(result).decode("ascii") != value:
        fail("INVALID_BASE64", "base64 encoding is not canonical padded RFC4648")
    return result
