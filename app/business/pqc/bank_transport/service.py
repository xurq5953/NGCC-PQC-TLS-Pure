"""Verify original payload bytes in C, then mint sealed instructions."""

from __future__ import annotations

import hashlib
import json
import threading
from functools import lru_cache
from typing import cast

from native.external.registry import RegistryRunner
from tools.contracts.canonical_encoding import (
    CONTEXT_FIELDS,
    MAX_PAYLOAD,
    MAX_SIGNATURE,
    decode_base64,
    decode_payload,
    encode_record,
)
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate
from tools.contracts.verified import _mint_from_verified_payload, _mint_packet_from_verified

from .auth import TrustedGateway
from .storage import BANK_ROOT, resolve_context, write_once

_NATIVE_LOCK = threading.RLock()


@lru_cache(maxsize=1)
def runner():
    return RegistryRunner()


def verify_packet(packet: dict, trusted_gateway_context: TrustedGateway, registered_run_context=None):
    if type(trusted_gateway_context) is not TrustedGateway:
        raise ContractError("UNAUTHORIZED", "Unsealed gateway metadata cannot authorize verification")
    validate("payment_packet", packet)
    registered, public, metadata = resolve_context(packet["run_id"])
    context = registered["context"]
    if registered_run_context is not None and dict(registered_run_context) != context:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Supplied context differs from server registration")
    gateway = trusted_gateway_context.context(packet["request_id"])
    if context["tls_profile_id"] != gateway["tls_profile_id"]:
        raise ContractError("PROFILE_MISMATCH", "Run and gateway profile differ")
    expected = {name: context[name] for name in CONTEXT_FIELDS}
    allowed = {item["payment_id"]: item["record_digest"] for item in context["allowed_records"]}
    payloads, signatures, records = [], [], []
    for wire in packet["records"]:
        payload = decode_base64(wire["payload_b64"], MAX_PAYLOAD)
        signature = decode_base64(wire["signature_b64"], MAX_SIGNATURE)
        signed_context, record = decode_payload(payload)
        if signed_context["key_id"] != context["key_id"]:
            raise ContractError("UNAUTHORIZED", "Signing key is not registered for this Run")
        if signed_context != expected:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Signed payload belongs to a different Run context")
        if record["payment_id"] != wire["payment_id"] or wire["payment_id"] not in allowed:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Packet payment is outside the registered dataset")
        payloads.append(payload)
        signatures.append(signature)
        records.append(record)
    inputs = {"registered-public-key": public, "registered-public-key.meta": metadata}
    messages, signature_refs = [], []
    for index, (payload, signature) in enumerate(zip(payloads, signatures)):
        message_ref, signature_ref = f"message-{index}", f"signature-{index}"
        inputs[message_ref], inputs[signature_ref] = payload, signature
        messages.append(message_ref)
        signature_refs.append(signature_ref)
    with _NATIVE_LOCK:
        with runner().execute(registered["triple"], "verify_batch", key_ref="registered-public-key", message_refs=messages, signature_refs=signature_refs, inputs=inputs) as execution:
            result = execution.result
            decisions = []
            instructions, rejections = [], []
            for record, payload, native in zip(records, payloads, result["items"]):
                digest = hashlib.sha256(payload).hexdigest()
                valid = native["valid"]
                if valid:
                    record_digest = hashlib.sha256(encode_record(record)).hexdigest()
                    if record["payer_id"] != context["payer_id"] or record_digest != allowed[record["payment_id"]]:
                        raise ContractError("CONTENT_CONFLICT", "Verified bytes differ from the frozen payment record")
                    instructions.append(_mint_from_verified_payload(**expected, payment=record, payload_digest=digest))
                else:
                    rejections.append({"payment_id": record["payment_id"], "reason_code": "SIGNATURE_INVALID"})
                decisions.append({"payment_id": record["payment_id"], "valid": valid, "reason_code": None if valid else "SIGNATURE_INVALID", "payload_digest": digest})
            # Preserve public native evidence before the private workspace is
            # removed. Key bytes, credentials and full payloads are excluded.
            journal = {
                "schema_version": "1.0.0",
                "run_id": packet["run_id"],
                "packet_id": packet["packet_id"],
                "request_id": packet["request_id"],
                "gateway_context": gateway,
                "native_result": result,
                "native_events": list(execution.events),
                "decisions": decisions,
            }
            # TrustedGateway.context validates this field against the schema.
            journal_ref = "bank-verify-" + cast(str, gateway["nginx_request_id"])
            write_once(BANK_ROOT / "evidence" / (journal_ref + ".json"), json.dumps(journal, separators=(",", ":")).encode("ascii"))
    return _mint_packet_from_verified(
        run_id=packet["run_id"], packet_id=packet["packet_id"], request_id=packet["request_id"], instructions=tuple(instructions), rejections=tuple(rejections), gateway_context=gateway
    )


def verification_response(packet: dict, verified):
    valid_ids = {item.payment["payment_id"] for item in verified.instructions}
    items = [
        {
            "payment_id": wire["payment_id"],
            "valid": wire["payment_id"] in valid_ids,
            "reason_code": None if wire["payment_id"] in valid_ids else "SIGNATURE_INVALID",
            "payload_digest": hashlib.sha256(decode_base64(wire["payload_b64"], MAX_PAYLOAD)).hexdigest(),
        }
        for wire in packet["records"]
    ]
    response = {
        "schema_version": "1.0.0",
        "run_id": packet["run_id"],
        "packet_id": packet["packet_id"],
        "request_id": packet["request_id"],
        "items": items,
        "verified_count": len(verified.instructions),
        "rejected_count": len(verified.rejections),
    }
    validate("verification_result", response)
    return response
