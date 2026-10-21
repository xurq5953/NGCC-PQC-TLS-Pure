"""Owner-scoped file operations; no experiment work executes in HTTP requests."""

from __future__ import annotations

import base64

from benchmark import catalog, results
from benchmark.dataset import decode_item
from benchmark.store import Store
from benchmark.types import parse_draft, uuid_text
from tools.contracts.errors import ContractError


def preview(owner: str, value: dict) -> dict:
    draft = parse_draft(value)
    if draft.dataset_source == "existing":
        assert draft.dataset_id is not None
        Store().dataset_summary(owner, draft.dataset_id)
    return catalog.preview(draft, catalog.options())


def create(owner: str, client_request_id: str, value: dict) -> dict:
    draft = parse_draft(value)
    accepted = Store().previous_submission(owner, client_request_id, draft)
    if accepted is not None:
        return accepted
    current = catalog.options()
    cases = catalog.expand(draft, current)
    environment = {
        "method": "fullchain-curl-v1",
        "topologies": sorted({case["network_profile"]["topology"] for case in cases}),
        "runtime_ids": sorted({case["tls_profile"]["runtime_id"] for case in cases}),
    }
    return Store().submit(owner, client_request_id, draft, cases, environment)


def create_dataset(owner: str, source: str, name: str, items: list[str] | None, application_metadata: dict | None) -> dict:
    if source == "auto":
        if items is not None or application_metadata is not None:
            raise ContractError("UNKNOWN_FIELD", "Automatic data does not accept encoded items or application metadata")
        return Store().create_dataset(owner, name=name)
    if source != "encoded" or not isinstance(items, list) or len(items) != 100:
        raise ContractError("LIMIT_EXCEEDED", "Encoded data must contain exactly 100 items")
    return Store().create_dataset(owner, items=[decode_item(item) for item in items], name=name, application_metadata=application_metadata)


def dataset_detail(owner: str, dataset_id: str, page: int) -> dict:
    store = Store()
    metadata = store.dataset_summary(owner, dataset_id)
    items = store.dataset_items(owner, dataset_id)
    return {
        "metadata": metadata,
        "page": page,
        "page_size": 20,
        "total": 100,
        "items": [{"item_index": index, "raw_bytes": len(raw), "payload_b64": base64.b64encode(raw).decode("ascii")} for index, raw in enumerate(items, 1) if (page - 1) * 20 < index <= page * 20],
    }


def group_detail(owner: str, group_id: str, baseline_case_id: str | None = None) -> dict:
    store = Store()
    config = store.group_config(owner, group_id)
    status = store.read_json(store.group_path(group_id) / "status.json")
    samples = store.samples(group_id)
    detail = {
        "config": config,
        **status,
        "summary": results.summarize(config, samples),
        "cases": [
            {**case, "summary": results.summarize({**config, "planned_repeats": config["draft"]["repetitions"]}, [sample for sample in samples if sample["case_id"] == case["case_id"]])}
            for case in config["cases"]
        ],
    }
    baseline = next((case for case in detail["cases"] if case["case_id"] == baseline_case_id), None)
    if baseline_case_id and baseline is None:
        raise ContractError("NOT_DECLARED", "Baseline case is outside this experiment")
    for case in detail["cases"]:
        case.update(dataset_digest=config["dataset"]["dataset_digest"], method=config["method"], topology=case["network_profile"]["topology"])
    for case in detail["cases"]:
        case["relative_elapsed"], case["relative_elapsed_reason"] = results.relative_p50(case, baseline)
    detail["baseline_case_id"] = baseline_case_id
    return detail


def export_group(owner: str, group_id: str, representation: str) -> dict:
    from benchmark.export import export

    store = Store()
    config = store.group_config(owner, group_id)
    return export(config, store.samples(group_id), representation)


def list_groups(owner: str, page: int) -> dict:
    store = Store()
    parent = store.path("groups")
    groups = []
    if parent.exists():
        for entry in parent.iterdir():
            try:
                value = store.group_config(owner, entry.name)
            except ContractError as error:
                if error.code == "EXPERIMENT_NOT_FOUND":
                    continue
                raise
            status = store.read_json(entry / "status.json")
            groups.append({"group_id": entry.name, "created_at": value["created_at"], "status": status["status"], "case_count": len(value["cases"]), "planned_repeats": value["planned_repeats"]})
    groups.sort(key=lambda row: (row["created_at"], row["group_id"]), reverse=True)
    return {"items": groups[(page - 1) * 20 : page * 20], "page": page, "page_size": 20, "total": len(groups)}


def list_samples(owner: str, group_id: str, page: int, page_size: int, case_id: str | None) -> dict:
    store = Store()
    config = store.group_config(owner, group_id)
    if case_id is not None:
        uuid_text(case_id)
        if not any(case["case_id"] == case_id for case in config["cases"]):
            raise ContractError("NOT_DECLARED", "Case is not part of this experiment")
    samples = [sample for sample in store.samples(group_id) if case_id is None or sample["case_id"] == case_id]
    # tc uses a hyphenated JSON member; expose its canonical API spelling.
    # The persisted observation and raw JSON export retain tc's original data.
    for sample in samples:
        for queue in sample.get("network_observation", {}).get("qdiscs", []):
            options = queue.get("options", {})
            if "loss-random" in options:
                if "loss_random" in options:
                    raise ContractError("CONTENT_CONFLICT", "Network observation aliases collide")
                options["loss_random"] = options.pop("loss-random")
    return {"items": samples[(page - 1) * page_size : page * page_size], "page": page, "page_size": page_size, "total": len(samples)}
