"""Owner-scoped file operations; no experiment work executes in HTTP requests."""

from __future__ import annotations

import base64
from typing import Any

from benchmark import menu, results
from benchmark.dataset import decode_item
from benchmark.store import Store
from benchmark.types import BENCHMARK_VERSION, parse_draft, uuid_text
from tools.contracts.errors import ContractError


def public_view(value: Any) -> Any:
    """Keep identity maps intact on disk; represent their keys as API values."""
    if isinstance(value, list):
        return [public_view(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in {"artifacts", "reports"} and isinstance(item, dict) and all(isinstance(checksum, str) for checksum in item.values()):
            item = [{"path": path, "sha256": checksum} for path, checksum in item.items()]
        if key == "ngcc_gateway_extension" and isinstance(item, dict):
            item = dict(item)
            if isinstance(item.get("artifacts"), dict):
                item["artifacts"] = [{"path": path, "sha256": checksum} for path, checksum in item["artifacts"].items()]
            if isinstance(item.get("modules"), dict):
                item["modules"] = [{"algorithm_id": algorithm, "sha256": checksum} for algorithm, checksum in item["modules"].items()]
        # Preserve raw tc JSON on disk while exposing a canonical API member.
        public_key = "loss_random" if key == "loss-random" else key
        result[public_key] = public_view(item)
    return result


def preview(owner: str, value: dict) -> dict:
    draft = parse_draft(value)
    if draft.dataset_source == "existing":
        assert draft.dataset_id is not None
        metadata = Store().dataset_summary(owner, draft.dataset_id)
        if metadata.get("workload_profile") != (draft.workload.snapshot() if draft.workload is not None else None):
            raise ContractError("CONTENT_CONFLICT", "所选数据集与传输配置不一致")
        Store().dataset_items(owner, draft.dataset_id)
    cases = menu.plan(draft)
    value = {"can_execute": True, "validation": "on_start", "case_count": len(cases), "planned_repeats": len(cases) * draft.repetitions, "planned_messages": len(cases) * draft.repetitions * 100}
    if draft.workload is not None:
        from benchmark.planning import workload_plan

        value.update(workload_plan(draft.workload, draft.repetitions, len(cases)))
    return value


def create(owner: str, client_request_id: str, value: dict) -> dict:
    draft = parse_draft(value)
    accepted = Store().previous_submission(owner, client_request_id, draft)
    if accepted is not None:
        return accepted
    cases = menu.plan(draft)
    environment = {
        "method": draft.method,
        "validation": "pending",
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
        "total": len(items),
        "items": [{"item_index": index, "raw_bytes": len(raw), "payload_b64": base64.b64encode(raw).decode("ascii")} for index, raw in enumerate(items, 1) if (page - 1) * 20 < index <= page * 20],
    }


def current_config(store: Store, owner: str, group_id: str) -> dict:
    config = store.group_config(owner, group_id)
    if config.get("draft", {}).get("spec_version") != BENCHMARK_VERSION:
        raise ContractError("EXPERIMENT_NOT_FOUND", "Experiment is unavailable to this owner")
    return config


def group_detail(owner: str, group_id: str, baseline_case_id: str | None = None) -> dict:
    store = Store()
    config = current_config(store, owner, group_id)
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
    choices = menu.options()
    for case in detail["cases"]:
        case.update(dataset_digest=config["dataset"]["dataset_digest"], method=config["method"], topology=case["network_profile"]["topology"], sampling_policy=config["draft"]["sampling_policy"])
        if config["draft"]["sampling_policy"] == "planned_cycles":
            case.update(
                workload_profile_id=config["workload_profile"]["id"],
                execution_version=config["workload_profile"].get("execution_version", "tls-transfer-cycle-1"),
                repetitions=config["draft"]["repetitions"],
            )
        case["signature_label"] = next((row["label"] for row in choices["signatures"] if row["id"] == case["tls_authentication_id"]), case["tls_authentication_id"])
        case["kem_label"] = next((row["label"] for row in choices["key_establishments"] if row["id"] == case["key_establishment_id"]), case["key_establishment_id"])
    for case in detail["cases"]:
        case["relative_elapsed"], case["relative_elapsed_reason"] = results.relative_p50(case, baseline)
    detail["baseline_case_id"] = baseline_case_id
    return detail


def export_group(owner: str, group_id: str, representation: str) -> dict:
    from benchmark.export import export

    store = Store()
    config = current_config(store, owner, group_id)
    return export(config, store.samples(group_id), representation)


def list_groups(owner: str, page: int) -> dict:
    store = Store()
    parent = store.path("groups")
    groups = []
    if parent.exists():
        for entry in parent.iterdir():
            try:
                value = current_config(store, owner, entry.name)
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
    config = current_config(store, owner, group_id)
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
