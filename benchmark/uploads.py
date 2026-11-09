"""Owner-scoped, ordered, idempotent uploads; metadata.json is the commit marker."""

from __future__ import annotations

import time
from uuid import uuid4

from tools.contracts.errors import ContractError

from .dataset import decode_item
from .store import Store
from .types import digest, uuid_text
from .workloads import get_profile

TTL = 3600
MAX_ACTIVE = 8


def begin(store: Store, owner: str, request_id: str, profile_id: str, name: str, application_metadata: dict | None = None) -> dict:
    uuid_text(request_id)
    profile = get_profile(profile_id)
    fingerprint = digest({"profile": profile.snapshot(), "name": name, "application_metadata": application_metadata})
    from .types import canonical

    if len(name) > 64 or len(canonical(application_metadata)) > 1024 * 1024:
        raise ContractError("LIMIT_EXCEEDED", "Upload display metadata exceeds its bound")
    # Validate the owner before constructing an index path.
    if not owner or len(owner) > 64 or not owner.replace("_", "").replace("-", "").isalnum():
        raise ContractError("UNAUTHORIZED", "Authenticated upload owner is required")
    path = store.path("uploads", owner, request_id, "upload.json")
    with store.lock("uploads-" + owner):
        if path.exists():
            state = store.read_json(path)
            if state["fingerprint"] != fingerprint:
                raise ContractError("IDEMPOTENCY_CONFLICT", "Upload ID already identifies different content")
            return state
        parent = store.path("uploads", owner)
        active = 0
        if parent.exists():
            entries = list(parent.iterdir())
            if len(entries) >= 256:
                raise ContractError("LIMIT_EXCEEDED", "Upload history reached its 256-session owner budget")
            # Expired state is retained only as a small tombstone; bounded chunk cleanup.
            for entry in entries:
                old = store.read_json(entry / "upload.json")
                if not old.get("committed") and old["expires_at"] <= time.time():
                    for index in range(old["next_chunk"]):
                        (entry / f"chunk-{index}.json").unlink(missing_ok=True)
                    if old["next_chunk"]:
                        old["next_chunk"] = 0
                        store.write_json(entry / "upload.json", old)
                elif not old.get("committed"):
                    active += 1
        if active >= MAX_ACTIVE:
            raise ContractError("LIMIT_EXCEEDED", "At most eight unfinished uploads per owner")
        state = {
            "upload_id": request_id,
            "owner_id": owner,
            "workload_profile_id": profile_id,
            "dataset_id": str(uuid4()),
            "name": name,
            "application_metadata": application_metadata,
            "fingerprint": fingerprint,
            "next_chunk": 0,
            "expires_at": time.time() + TTL,
            "committed": False,
        }
        store.write_json(path, state)
        return state


def _state(store: Store, owner: str, identity: str) -> tuple:
    path = store.path("uploads", owner, uuid_text(identity))
    try:
        value = store.read_json(path / "upload.json")
    except FileNotFoundError as error:
        raise ContractError("NOT_DECLARED", "Upload is unavailable to this owner") from error
    if value["owner_id"] != owner:
        raise ContractError("NOT_DECLARED", "Upload is unavailable to this owner")
    if not value["committed"] and value["expires_at"] <= time.time():
        raise ContractError("INVALID_STATE_TRANSITION", "Upload expired; start with a new upload ID")
    return path, value


def chunk(store: Store, owner: str, identity: str, index: int, items: list[str]) -> dict:
    with store.lock("upload-" + uuid_text(identity)):
        root, value = _state(store, owner, identity)
        profile = get_profile(value["workload_profile_id"])
        if type(index) is not int or not 0 <= index < profile.item_count // 100 or len(items) != 100:
            raise ContractError("LIMIT_EXCEEDED", "Uploads require exactly 100 items per ordered chunk")
        for item in items:
            if len(decode_item(item)) != profile.item_bytes:
                raise ContractError("CONTENT_CONFLICT", "Chunk item size differs from the fixed profile")
        row = {"items": items}
        path = root / f"chunk-{index}.json"
        if index < value["next_chunk"]:
            if store.read_json(path) != row:
                raise ContractError("IDEMPOTENCY_CONFLICT", "An accepted chunk cannot change")
            return {"next_chunk": value["next_chunk"]}
        if value["committed"] or index != value["next_chunk"]:
            raise ContractError("INVALID_STATE_TRANSITION", "Upload chunks must arrive in order")
        store.write_json(path, row)
        value["next_chunk"] += 1
        store.write_json(root / "upload.json", value)
        return {"next_chunk": value["next_chunk"]}


def commit(store: Store, owner: str, identity: str, expected_digest: str) -> dict:
    from .dataset import content_digest

    with store.lock("upload-" + uuid_text(identity)):
        root, value = _state(store, owner, identity)
        profile = get_profile(value["workload_profile_id"])
        if value["next_chunk"] != profile.item_count // 100:
            raise ContractError("RESULT_INCOMPLETE", "All chunks are required before committing")
        items = tuple(decode_item(item) for index in range(value["next_chunk"]) for item in store.read_json(root / f"chunk-{index}.json")["items"])
        if content_digest(items, profile.id) != expected_digest:
            raise ContractError("CONTENT_CONFLICT", "Upload digest does not match the exact immutable content")
        metadata = store.create_dataset(owner, items=items, name=value["name"], dataset_id=value["dataset_id"], application_metadata=value["application_metadata"], workload_profile_id=profile.id)
        value["committed"] = True
        store.write_json(root / "upload.json", value)
        return metadata
