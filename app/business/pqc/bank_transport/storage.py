"""Immutable, server-registered verification contexts; no HTTP registration."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from profiles.tls.gateway import RUNTIME
from tools.contracts.canonical_encoding import dataset_digest, encode_record, load_json
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

BANK_ROOT = RUNTIME / "bank"


def private_dir(path: Path):
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(RUNTIME):
        raise ContractError("KEY_REF_INVALID", "Bank storage is outside the controlled root")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "Bank storage requires owned mode 0700")


def read_private(path: Path, maximum=16 * 1024 * 1024) -> bytes:
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(RUNTIME):
        raise ContractError("KEY_REF_INVALID", "Bank input is outside the controlled root")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise ContractError("KEY_REF_INVALID", "Bank input has invalid permissions or size")
        return source.read(maximum + 1)


def write_once(path: Path, value: bytes):
    private_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(value)
        output.flush()
        os.fsync(output.fileno())


def register_context(context: dict, triple: dict, records: list[dict], public_key: bytes, metadata: bytes):
    """Internal controller/fixture call after owned frozen dataset resolution."""
    validate("run_context", context)
    if set(triple) != {"algorithm_id", "parameter_set_id", "implementation_id"}:
        raise ContractError("UNKNOWN_IMPLEMENTATION", "An exact registered triple is required")
    if any(context[k] != triple[k] for k in ("algorithm_id", "parameter_set_id")):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Context and algorithm selection disagree")
    if hashlib.sha256(public_key).hexdigest() != context["public_key_digest"]:
        raise ContractError("KEY_REF_INVALID", "Public key differs from the registered digest")
    if dataset_digest(records) != context["dataset_digest"] or any(r["payer_id"] != context["payer_id"] for r in records):
        raise ContractError("DATASET_CONFLICT", "Registered records differ from the frozen dataset")
    allowed = [{"payment_id": r["payment_id"], "record_digest": hashlib.sha256(encode_record(r)).hexdigest()} for r in records]
    if sorted(allowed, key=lambda x: x["payment_id"]) != sorted(context["allowed_records"], key=lambda x: x["payment_id"]):
        raise ContractError("DATASET_CONFLICT", "Context allowed records differ from the frozen dataset")
    parts = metadata.decode("ascii", errors="strict").strip().split()
    expected = [
        "PQFINKEY1",
        triple["algorithm_id"],
        triple["parameter_set_id"],
        triple["implementation_id"],
        context["public_key_format"],
        "0",
        context["public_key_digest"],
        context["public_key_digest"],
    ]
    if parts != expected:
        raise ContractError("KEY_REF_INVALID", "Public key metadata differs from the registered selection")
    root = BANK_ROOT / "contexts" / context["run_id"]
    document = json.dumps({"context": context, "triple": triple, "records": records}, separators=(",", ":")).encode("utf-8")
    if (root / "registration.json").exists():
        if read_private(root / "registration.json") != document or read_private(root / "public-key") != public_key or read_private(root / "public-key.meta") != metadata:
            raise ContractError("CONTENT_CONFLICT", "Run registration is immutable")
        return
    private_dir(root)
    write_once(root / "public-key", public_key)
    write_once(root / "public-key.meta", metadata)
    # Publish the context only after both validated key files have been stored.
    write_once(root / "registration.json", document)


def resolve_context(run_id: str):
    validate("uuid", run_id)
    root = BANK_ROOT / "contexts" / run_id
    try:
        value = load_json(read_private(root / "registration.json"))
        public = read_private(root / "public-key")
        metadata = read_private(root / "public-key.meta")
    except FileNotFoundError as exc:
        raise ContractError("RUN_NOT_FOUND", "Run is not registered for bank verification") from exc
    context = value["context"]
    validate("run_context", context)
    if context["run_id"] != run_id or hashlib.sha256(public).hexdigest() != context["public_key_digest"]:
        raise ContractError("KEY_REF_INVALID", "Registered context integrity check failed")
    return value, public, metadata
