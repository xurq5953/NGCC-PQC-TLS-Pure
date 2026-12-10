"""Shared TLS experiment packet, cycle manifest and acknowledgement."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from tools.contracts.errors import ContractError

from .dataset import decode_item
from .encoding import check_context, encode
from .store import Store
from .types import BENCHMARK_VERSION, exact, uuid_text
from .workloads import Workload, from_snapshot

FIELDS = {"spec_version", "group_id", "case_id", "repeat_index", "cycle_index", "request_index", "request_id", "records"}


def open_cycle(store: Store, context: dict, repeat: int, profile: Workload) -> tuple[Path, dict]:
    cycle = {**context, "workload_profile": profile.snapshot(), "repeat_index": repeat, "cycle_id": str(uuid4())}
    root = store.group_path(cycle["group_id"]) / "cases" / cycle["case_id"] / "cycles" / str(repeat)
    store.write_json(root / "context.json", cycle)
    store.write_json(root / "ledger.json", {"closed": False, "accepted": {}, "confirmed_count": 0})
    return root, cycle


def close_cycle(store: Store, root: Path, cycle: dict) -> dict:
    with store.lock("cycle-" + cycle["cycle_id"]):
        ledger = store.read_json(root / "ledger.json")
        ledger["closed"] = True
        store.write_json(root / "ledger.json", ledger)
    return ledger


def request_id(context: dict, index: int) -> str:
    return str(uuid5(UUID(context["cycle_id"]), str(index)))


def make_packet(context: dict, payloads: tuple[bytes, ...], index: int) -> dict:
    profile = from_snapshot(context["workload_profile"])
    indices = profile.indices(index)
    return {
        "spec_version": BENCHMARK_VERSION,
        **{key: context[key] for key in ("group_id", "case_id", "repeat_index")},
        "cycle_index": context["repeat_index"],
        "request_index": index,
        "request_id": request_id(context, index),
        "records": [
            {
                "item_index": i,
                "payload_b64": base64.b64encode(
                    encode(context["group_id"], context["case_id"], context["repeat_index"], i, context["dataset_digest"], context["config_digest"], payloads[i - 1])
                ).decode("ascii"),
            }
            for i in indices
        ],
    }


def confirm(packet: dict, context: dict, trusted_profile_id: str) -> dict:
    exact(packet, FIELDS, "packet")
    profile = from_snapshot(context["workload_profile"])
    if packet["spec_version"] != BENCHMARK_VERSION or trusted_profile_id != context["tls_profile_id"]:
        raise ContractError("PROFILE_MISMATCH", "TLS experiment binding differs")
    for key in ("group_id", "case_id", "repeat_index"):
        if type(packet[key]) is not type(context[key]) or packet[key] != context[key]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Packet is outside the immutable cycle")
    if type(packet["cycle_index"]) is not int or packet["cycle_index"] != context["repeat_index"] or packet["request_id"] != request_id(context, packet["request_index"]):
        raise ContractError("RUN_CONTEXT_MISMATCH", "Cycle or request identity differs")
    indices = list(profile.indices(packet["request_index"]))
    if not isinstance(packet["records"], list) or len(packet["records"]) != len(indices):
        raise ContractError("RESULT_INCOMPLETE", "Request size differs from its fixed grouping")
    items = []
    for row, expected in zip(packet["records"], indices):
        exact(row, {"item_index", "payload_b64"}, "records")
        if type(row["item_index"]) is not int or row["item_index"] != expected:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Record sequence differs from its planned request")
        payload = decode_item(row["payload_b64"], maximum=4096)
        check_context(payload, context, repeat_index=packet["repeat_index"], item_index=expected)
        items.append({"item_index": expected, "confirmed": True, "payload_digest": hashlib.sha256(payload).hexdigest()})
    return {**{key: packet[key] for key in FIELDS - {"records"}}, "item_count": len(items), "items": items}


def receive(store: Store, packet: dict, trusted_profile_id: str) -> dict:
    exact(packet, FIELDS, "packet")
    group_id, case_id = uuid_text(packet["group_id"]), uuid_text(packet["case_id"])
    cycle = packet["repeat_index"]
    if type(cycle) is not int or not 1 <= cycle <= 200:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Invalid transfer cycle")
    root = store.group_path(group_id) / "cases" / case_id / "cycles" / str(cycle)
    context = store.read_json(root / "context.json", 256 * 1024)
    result = confirm(packet, context, trusted_profile_id)
    with store.lock("cycle-" + context["cycle_id"]):
        ledger = store.read_json(root / "ledger.json")
        index = packet["request_index"]
        if ledger["closed"] or str(index) in ledger["accepted"]:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Closed cycle or already acknowledged request")
        profile = from_snapshot(context["workload_profile"])
        if profile.connection_policy == "single_keepalive" and index != len(ledger["accepted"]) + 1:
            raise ContractError("RUN_CONTEXT_MISMATCH", "Single-connection requests must be acknowledged in order")
        ledger["accepted"][str(index)] = packet["request_id"]
        ledger["confirmed_count"] += result["item_count"]
        store.write_json(root / "ledger.json", ledger)
    return result


def validate_ack(packet: dict, response: dict) -> dict:
    exact(response, FIELDS - {"records"} | {"item_count", "items"}, "confirmation")
    for key in FIELDS - {"records"}:
        if type(response[key]) is not type(packet[key]) or response[key] != packet[key]:
            raise ContractError("RESULT_INCOMPLETE", "ACK belongs to another planned request")
    expected = {row["item_index"]: hashlib.sha256(decode_item(row["payload_b64"], maximum=4096)).hexdigest() for row in packet["records"]}
    rows = response["items"]
    if type(response["item_count"]) is not int or response["item_count"] != len(expected) or not isinstance(rows, list) or len(rows) != len(expected):
        raise ContractError("RESULT_INCOMPLETE", "ACK is missing transfer messages")
    seen = set()
    for row in rows:
        exact(row, {"item_index", "payload_digest", "confirmed"}, "confirmation.items")
        index = row["item_index"]
        if type(index) is not int or index not in expected or index in seen or row["payload_digest"] != expected[index] or row["confirmed"] is not True:
            raise ContractError("RESULT_INCOMPLETE", "ACK content differs from the sent request")
        seen.add(index)
    return {"confirmed_count": len(seen), "success": True}
