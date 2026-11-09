"""Immutable cycle manifests and atomic request acknowledgements for bench-4."""

from __future__ import annotations

import base64
import hashlib
from uuid import UUID, uuid5

from tools.contracts.errors import ContractError

from .dataset import decode_item
from .encoding import check_context, decode, encode
from .store import Store
from .types import digest, exact, uuid_text
from .workloads import get_profile

FIELDS = {"spec_version", "group_id", "case_id", "repeat_index", "business_cycle_index", "request_index", "request_id", "business", "records"}


def request_id(context: dict, index: int) -> str:
    return str(uuid5(UUID(context["cycle_id"]), str(index)))


def business(profile_id: str, dataset_digest: str, index: int, values: list[dict], cycle_id: str) -> dict:
    profile = get_profile(profile_id)
    value = {"workload_profile_id": profile.id, "content_digest": digest(values)}
    if profile.scene == "payment":
        value.update(batch_id=cycle_id, instruction_count=100, total_amount_minor=sum(row["instructions"][0]["amount_minor"] for row in values))
    elif profile.scene == "clearing":
        value.update(
            exchange_id=cycle_id,
            block_index=index,
            block_count=10,
            entry_count=100,
            total_debit_minor=sum(row["entries"][0]["debit_minor"] for row in values),
            total_credit_minor=sum(row["entries"][0]["credit_minor"] for row in values),
        )
    else:
        value["query_id"] = values[0]["query_id"]
    return value


def make_packet(context: dict, payloads: tuple[bytes, ...], parsed: tuple[dict, ...], index: int) -> dict:
    profile = get_profile(context["workload_profile_id"])
    indices = profile.indices(index)
    return {
        "spec_version": "bench-4",
        **{key: context[key] for key in ("group_id", "case_id", "repeat_index")},
        "business_cycle_index": context["repeat_index"],
        "request_index": index,
        "request_id": request_id(context, index),
        "business": business(profile.id, context["dataset_digest"], index, [parsed[i - 1] for i in indices], context["cycle_id"]),
        "records": [
            {
                "item_index": i,
                "payload_b64": base64.b64encode(
                    encode(context["group_id"], context["case_id"], context["repeat_index"], i, context["dataset_digest"], context["config_digest"], payloads[i - 1], "bench-4")
                ).decode("ascii"),
            }
            for i in indices
        ],
    }


def confirm(packet: dict, context: dict, trusted_profile_id: str) -> dict:
    from tools.contracts.canonical_encoding import load_json

    exact(packet, FIELDS, "packet")
    profile = get_profile(context["workload_profile_id"])
    if packet["spec_version"] != "bench-4" or trusted_profile_id != context["tls_profile_id"]:
        raise ContractError("PROFILE_MISMATCH", "Fixed workload TLS binding differs")
    for key in ("group_id", "case_id", "repeat_index"):
        if type(packet[key]) is not type(context[key]) or packet[key] != context[key]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Packet is outside the immutable cycle")
    if type(packet["business_cycle_index"]) is not int or packet["business_cycle_index"] != context["repeat_index"] or packet["request_id"] != request_id(context, packet["request_index"]):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Cycle or request identity differs")
    indices = list(profile.indices(packet["request_index"]))
    if not isinstance(packet["records"], list) or len(packet["records"]) != len(indices):
        raise ContractError("RESULT_INCOMPLETE", "Request size differs from its fixed grouping")
    items, values = [], []
    for row, expected in zip(packet["records"], indices):
        exact(row, {"item_index", "payload_b64"}, "records")
        if type(row["item_index"]) is not int or row["item_index"] != expected:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Record sequence differs from its planned request")
        payload = decode_item(row["payload_b64"], maximum=4096)
        check_context(payload, context, repeat_index=packet["repeat_index"], item_index=expected)
        values.append(load_json(decode(payload)["raw_payload"]))
        items.append({"item_index": expected, "confirmed": True, "payload_digest": hashlib.sha256(payload).hexdigest()})
    if packet["business"] != business(profile.id, context["dataset_digest"], packet["request_index"], values, context["cycle_id"]):
        raise ContractError("CONTENT_CONFLICT", "Business totals or identifiers differ from actual payloads")
    return {**{key: packet[key] for key in FIELDS - {"records", "business"}}, "item_count": len(items), "items": items}


def receive(store: Store, packet: dict, trusted_profile_id: str) -> dict:
    exact(packet, FIELDS, "packet")
    group_id, case_id = uuid_text(packet["group_id"]), uuid_text(packet["case_id"])
    cycle = packet["repeat_index"]
    if type(cycle) is not int or not 1 <= cycle <= 100:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Invalid business cycle")
    root = store.group_path(group_id) / "cases" / case_id / "cycles" / str(cycle)
    context = store.read_json(root / "context.json", 256 * 1024)
    result = confirm(packet, context, trusted_profile_id)
    with store.lock("cycle-" + context["cycle_id"]):
        ledger = store.read_json(root / "ledger.json")
        index = packet["request_index"]
        if ledger["closed"] or str(index) in ledger["accepted"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Closed cycle or already acknowledged request")
        profile = get_profile(context["workload_profile_id"])
        if profile.scene == "clearing" and index != len(ledger["accepted"]) + 1:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Clearing blocks must be acknowledged strictly in order")
        ledger["accepted"][str(index)] = packet["request_id"]
        ledger["confirmed_count"] += result["item_count"]
        store.write_json(root / "ledger.json", ledger)
    return result


def validate_ack(packet: dict, response: dict) -> dict:
    exact(response, FIELDS - {"records", "business"} | {"item_count", "items"}, "confirmation")
    for key in FIELDS - {"records", "business"}:
        if type(response[key]) is not type(packet[key]) or response[key] != packet[key]:
            raise ContractError("RESULT_INCOMPLETE", "ACK belongs to another planned request")
    expected = {row["item_index"]: hashlib.sha256(decode_item(row["payload_b64"], maximum=4096)).hexdigest() for row in packet["records"]}
    rows = response["items"]
    if type(response["item_count"]) is not int or response["item_count"] != len(expected) or not isinstance(rows, list) or len(rows) != len(expected):
        raise ContractError("RESULT_INCOMPLETE", "ACK is missing business items")
    seen = set()
    for row in rows:
        exact(row, {"item_index", "payload_digest", "confirmed"}, "confirmation.items")
        index = row["item_index"]
        if type(index) is not int or index not in expected or index in seen or row["payload_digest"] != expected[index] or row["confirmed"] is not True:
            raise ContractError("RESULT_INCOMPLETE", "ACK content differs from the sent request")
        seen.add(index)
    return {"confirmed_count": len(seen), "success": True}
