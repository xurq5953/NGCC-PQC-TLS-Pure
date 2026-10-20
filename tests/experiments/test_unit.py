"""Pure matrix, schema and state regression assertions."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

from app.business.pqc.experiments.matrix import expand, normalize, preview_digest
from tests.experiments.checks import Checks
from tools.contracts.validate import validate


def main():
    c = Checks()
    root = Path(__file__).resolve().parents[2]

    def example(name: str) -> dict:
        return json.loads((root / f"contracts/v1/examples/{name}.json").read_text())

    options = example("experiment_options")
    options["signatures"][0]["capability"].update(available=True, reason_code=None)
    options["signatures"].append(deepcopy(options["signatures"][0]))
    options["signatures"][1]["selection"]["parameter_set_id"] = "test-second"
    options["key_establishments"].append(deepcopy(options["key_establishments"][0]))
    options["key_establishments"][1]["key_establishment_id"] = "test-second"
    options["scenarios"].append(dict(id="first-amount-plus-one", available=True, reason=None))
    a = example("dataset_summary")
    b = dict(a, dataset_id=str(UUID(int=2)))
    selected = dict(
        control_contract_version="1.1.0",
        dataset_ids=[b["dataset_id"], a["dataset_id"], a["dataset_id"]],
        signatures=[value["selection"] for value in options["signatures"]],
        key_establishment_ids=[value["key_establishment_id"] for value in options["key_establishments"]],
        scenarios=["first-amount-plus-one", "normal"],
    )
    value = expand(selected, {a["dataset_id"]: a, b["dataset_id"]: b}, options)
    c.equal(value["case_count"], 16)
    c.equal(len(value["cases"]), 16)
    c.equal(len({item["combination_hash"] for item in value["cases"]}), 16)
    reversed_selection = {key: (list(reversed(item)) if isinstance(item, list) else item) for key, item in selected.items()}
    c.equal(normalize(selected), normalize(reversed_selection))
    c.equal(preview_digest(value), preview_digest(expand(reversed_selection, {a["dataset_id"]: a, b["dataset_id"]: b}, options)))
    for key in ("dataset_ids", "signatures", "key_establishment_ids", "scenarios"):
        invalid = expand(dict(selected, **{key: []}), {a["dataset_id"]: a, b["dataset_id"]: b}, options)
        c.check(not invalid["can_execute"] and not invalid["cases"])
    for name in json.loads((root / "contracts/v1/schema.json").read_text())["x-formal-objects"]:
        validate(name, example(name))
        c.check(True, name)
    body = example("managed_dataset_create_request")
    for bad in (dict(body, seed=42), dict(body, counts=[True]), dict(body, control_contract_version="1.0.0")):
        c.rejects(lambda: validate("managed_dataset_create_request", bad))
    sc = example("security_classification")
    c.rejects(lambda: validate("security_classification", dict(sc, scheme="nist_category", value=6, source_ref="fips-204-2024")))
    c.rejects(lambda: validate("experiment_group_summary", dict(example("experiment_group_summary"), pending_count=2)))
    limit_options = deepcopy(options)
    limit_options["key_establishments"] = limit_options["key_establishments"][:1]
    limit_options["scenarios"] = limit_options["scenarios"][:1]
    limit_options["signatures"] = []
    for index in range(201):
        leaf = deepcopy(options["signatures"][0])
        leaf["selection"]["parameter_set_id"] = f"fixture-{index:03d}"
        limit_options["signatures"].append(leaf)
    limit_selection = dict(
        selected,
        dataset_ids=[a["dataset_id"]],
        signatures=[item["selection"] for item in limit_options["signatures"][:200]],
        key_establishment_ids=[limit_options["key_establishments"][0]["key_establishment_id"]],
        scenarios=["normal"],
    )
    workload = {a["dataset_id"]: dict(a, item_count=500)}
    boundary = expand(limit_selection, workload, limit_options)
    c.check(boundary["can_execute"])
    c.equal(len(boundary["cases"]), 200)
    c.equal(boundary["planned_item_executions"], 100000)
    overflow = expand(dict(limit_selection, signatures=[item["selection"] for item in limit_options["signatures"]]), workload, limit_options)
    c.equal(overflow["case_count"], 201)
    c.check(not overflow["can_execute"] and not overflow["cases"], "Never truncate an excessive selection")
    c.check(not expand(limit_selection, {a["dataset_id"]: dict(a, item_count=501)}, limit_options)["can_execute"])
    bad = dict(limit_selection, signatures=[dict(algorithm_id="ml-kem", parameter_set_id="768", implementation_id="liboqs-auto")])
    c.check(not expand(bad, workload, limit_options)["can_execute"])
    bad = dict(limit_selection, scenarios=["first-amount-plus-one"])
    c.check(not expand(bad, workload, limit_options)["can_execute"])
    entry = example("experiment_result_entry")
    result = example("run_result")
    entry.update(
        planned_run_id=result["run_id"],
        phase="READY",
        run_materialized=True,
        run_state=result["state"],
        counts=result["counts"],
        result=result,
        result_reason_code=None,
        observed_groups=[result["config"]["tls_profile"]["expected_group"]],
        observations_reason_code=None,
    )
    entry["dataset"].update(dataset_id=result["config"]["dataset_id"], dataset_digest=result["config"]["dataset_digest"])
    entry["signature"]["selection"] = result["config"]["algorithm"]
    entry["key_establishment"].update(tls_profile_id=result["config"]["tls_profile_id"], expected_group=result["config"]["tls_profile"]["expected_group"])
    validate("experiment_result_entry", entry)
    c.check(True)
    for field, value in (("run_id", str(UUID(int=90))), ("algorithm", dict(result["config"]["algorithm"], parameter_set_id="other")), ("tls_profile_id", "tls-hybrid-v1")):
        invalid = deepcopy(entry)
        if field == "run_id":
            invalid["result"][field] = value
        else:
            invalid["result"]["config"][field] = value
        page = example("experiment_result_page")
        page["items"] = [invalid]
        c.rejects(lambda: validate("experiment_result_page", page))
    invalid = deepcopy(entry)
    invalid["observed_groups"] = ["X25519MLKEM768"]
    c.rejects(lambda: validate("experiment_result_entry", invalid))
    invalid["observations_reason_code"] = "PROFILE_MISMATCH"
    validate("experiment_result_entry", invalid)
    c.check(True)
    c.report("G01/G04 pure subset")


if __name__ == "__main__":
    main()
