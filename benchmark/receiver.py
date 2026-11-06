"""Verify the received envelope bytes, then confirm the complete registered set."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from typing import Any

from tools.contracts.errors import ContractError

from .dataset import decode_item
from .encoding import check_context
from .types import TLS_METHODS, exact, uuid_text

VerifyBatch = Callable[[list[bytes], list[bytes]], tuple[list[bool], str | None, str | None]]


def confirm_tls_packet(packet: dict, context: dict, trusted_profile_id: str) -> dict:
    """Confirm TLS-delivered bytes and experiment identity without message signatures."""
    packet = exact(packet, {"group_id", "case_id", "repeat_index", "request_id", "records"}, "packet")
    for key in ("group_id", "case_id", "request_id"):
        uuid_text(packet[key])
    if context.get("method") not in TLS_METHODS or trusted_profile_id != context["tls_profile_id"]:
        raise ContractError("PROFILE_MISMATCH", "TLS receiver profile or experiment method differs")
    if any(type(packet[key]) is not type(context[key]) or packet[key] != context[key] for key in ("group_id", "case_id", "repeat_index", "request_id")):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Packet is outside its registered repeat")
    rows = packet["records"]
    if not isinstance(rows, list) or len(rows) != 100:
        raise ContractError("RESULT_INCOMPLETE", "Exactly 100 unique messages are required")
    items = []
    seen = set()
    for row in rows:
        row = exact(row, {"item_index", "payload_b64"}, "records")
        index = row["item_index"]
        if type(index) is not int or not 1 <= index <= 100 or index in seen:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Duplicate or unknown message identity")
        seen.add(index)
        payload = decode_item(row["payload_b64"], maximum=4096)
        check_context(payload, context, repeat_index=packet["repeat_index"], item_index=index)
        items.append({"item_index": index, "confirmed": True, "payload_digest": hashlib.sha256(payload).hexdigest()})
    return {**{key: packet[key] for key in ("group_id", "case_id", "repeat_index", "request_id")}, "items": items}


def validate_tls_ack(packet: dict, response: dict) -> dict[str, Any]:
    response = exact(response, {"group_id", "case_id", "repeat_index", "request_id", "items"}, "confirmation")
    if any(type(response[key]) is not type(packet[key]) or response[key] != packet[key] for key in ("group_id", "case_id", "repeat_index", "request_id")):
        raise ContractError("RESULT_INCOMPLETE", "Confirmation belongs to a different request")
    rows = response["items"]
    if not isinstance(rows, list) or len(rows) != 100:
        raise ContractError("RESULT_INCOMPLETE", "Confirmation is missing messages")
    expected = {row["item_index"]: hashlib.sha256(decode_item(row["payload_b64"], maximum=4096)).hexdigest() for row in packet["records"]}
    seen = set()
    for row in rows:
        row = exact(row, {"item_index", "confirmed", "payload_digest"}, "confirmation.items")
        index = row["item_index"]
        if type(index) is not int or index not in expected or index in seen or row["payload_digest"] != expected[index] or row["confirmed"] is not True:
            raise ContractError("RESULT_INCOMPLETE", "Confirmation message identity or content differs")
        seen.add(index)
    return {"confirmed_count": 100, "unknown_count": 0, "success": True}


def verify_packet(packet: dict, context: dict, trusted_profile_id: str, verify: VerifyBatch) -> dict:
    packet = exact(packet, {"group_id", "case_id", "repeat_index", "request_id", "records"}, "packet")
    for key in ("group_id", "case_id", "request_id"):
        uuid_text(packet[key])
    if trusted_profile_id != context["tls_profile_id"]:
        raise ContractError("PROFILE_MISMATCH", "Trusted gateway profile differs from the registered case")
    if any(packet[key] != context[key] for key in ("group_id", "case_id", "repeat_index", "request_id")):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Packet is outside its registered repeat")
    if type(packet["repeat_index"]) is not int or not 1 <= packet["repeat_index"] <= context["repetitions"]:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Repeat is outside the registered range")
    rows = packet["records"]
    if not isinstance(rows, list) or len(rows) != 100:
        raise ContractError("RESULT_INCOMPLETE", "Exactly 100 unique items are required")
    indexed = {}
    for row in rows:
        row = exact(row, {"item_index", "payload_b64", "signature_b64"}, "records")
        index = row["item_index"]
        if type(index) is not int or not 1 <= index <= 100 or index in indexed:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Duplicate or unknown item identity")
        payload = decode_item(row["payload_b64"], maximum=4096)
        signature = decode_item(row["signature_b64"], maximum=65536)
        check_context(payload, context, repeat_index=packet["repeat_index"], item_index=index)
        indexed[index] = (payload, signature)
    payloads = [indexed[index][0] for index in range(1, 101)]
    signatures = [indexed[index][1] for index in range(1, 101)]
    valid, timing, reason = verify(payloads, signatures)
    if len(valid) != 100 or any(type(value) is not bool for value in valid):
        raise ContractError("NATIVE_FAILURE", "Verification did not return exactly 100 boolean decisions")
    return {
        **{key: packet[key] for key in ("group_id", "case_id", "repeat_index", "request_id")},
        "items": [
            {
                "item_index": index,
                "verified": decision,
                "confirmed": decision,
                "error_code": None if decision else "SIGNATURE_INVALID",
                "payload_digest": hashlib.sha256(payloads[index - 1]).hexdigest(),
            }
            for index, decision in enumerate(valid, 1)
        ],
        "verify_compute_ns": timing,
        "verify_compute_reason": reason,
    }


def validate_ack(packet: dict, response: dict) -> dict[str, Any]:
    response = exact(response, {"group_id", "case_id", "repeat_index", "request_id", "items", "verify_compute_ns", "verify_compute_reason"}, "confirmation")
    if any(type(response[key]) is not type(packet[key]) or response[key] != packet[key] for key in ("group_id", "case_id", "repeat_index", "request_id")):
        raise ContractError("RESULT_INCOMPLETE", "Confirmation belongs to a different request")
    rows = response["items"]
    if not isinstance(rows, list) or len(rows) != 100:
        raise ContractError("RESULT_INCOMPLETE", "Confirmation is missing items")
    expected = {row["item_index"]: hashlib.sha256(decode_item(row["payload_b64"], maximum=4096)).hexdigest() for row in packet["records"]}
    seen = set()
    verified = confirmed = 0
    for row in rows:
        row = exact(row, {"item_index", "verified", "confirmed", "error_code", "payload_digest"}, "confirmation.items")
        index = row["item_index"]
        if type(index) is not int or index not in expected or index in seen or row["payload_digest"] != expected[index]:
            raise ContractError("RESULT_INCOMPLETE", "Confirmation item identity or content differs")
        seen.add(index)
        if type(row["verified"]) is not bool or type(row["confirmed"]) is not bool or row["confirmed"] != row["verified"]:
            raise ContractError("RESULT_INCOMPLETE", "Confirmation has inconsistent verification decisions")
        if row["error_code"] != (None if row["verified"] else "SIGNATURE_INVALID"):
            raise ContractError("RESULT_INCOMPLETE", "Confirmation error does not match the verification decision")
        verified += row["verified"]
        confirmed += row["confirmed"]
    timing = response["verify_compute_ns"]
    reason = response["verify_compute_reason"]
    if timing is not None and (type(timing) is not str or not re.fullmatch(r"(?:0|[1-9][0-9]*)", timing) or reason is not None):
        raise ContractError("RESULT_INCOMPLETE", "Verification time is not measured integer text")
    if timing is None and (type(reason) is not str or not reason):
        raise ContractError("RESULT_INCOMPLETE", "Missing verification time must retain a reason")
    return {"verified_count": verified, "confirmed_count": confirmed, "unknown_count": 100 - confirmed, "success": confirmed == 100, "verify_compute_ns": timing, "verify_compute_reason": reason}
