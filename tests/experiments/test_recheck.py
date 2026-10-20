"""Resume G10 after a GET-only fix; never manufacture or rerun crypto outcomes."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import UUID

from tests.experiments.evidence import ROOT, snapshot
from tests.runs import fixtures
from tests.runs import gates as runs

ANCHOR = ROOT / ".plan/evidence/experiment-settings-01-execution-stage.json"


def execution_anchor(checks):
    if not ANCHOR.exists():
        prior = json.loads((ROOT / ".plan/evidence/experiment-settings-01.json").read_text())
        command = next(row for row in prior["commands"] if row["id"] == "e2e")
        paths = [path for report in command["reports"] for path in report.get("artifacts", []) if path.endswith("/browser-observation.json")]
        checks.equal(len(paths), 1, "one original real browser invocation anchors the execution stage")
        source = ROOT / paths[0]
        trace = json.loads(source.read_text())
        checks.equal(len(trace["g05"]["rows"]), 32, "all 32 real Runs were inspected before the browser-only failure")
        value = dict(
            created_at=datetime.now(timezone.utc).isoformat(),
            status="EXECUTED_WITH_BROWSER_FAILURE",
            original_command=command,
            source_snapshot=prior["source_snapshot"],
            browser_artifact=paths[0],
            browser_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        )
        with ANCHOR.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    value = json.loads(ANCHOR.read_text())
    source = ROOT / value["browser_artifact"]
    checks.equal(hashlib.sha256(source.read_bytes()).hexdigest(), value["browser_sha256"], "failed original observation remains unchanged")
    return value, json.loads(source.read_text())


def verify_sources(checks, anchor):
    old = {row["path"]: row["sha256"] for row in anchor["source_snapshot"]["files"]}
    new = {row["path"]: row["sha256"] for row in snapshot()["files"]}
    scopes = ("app/", "worker/", "profiles/", "contracts/", "tools/contracts/", "web/")
    changed = sorted(name for name in old.keys() | new.keys() if name.startswith(scopes) and old.get(name) != new.get(name))
    checks.equal(changed, ["web/src/service/pqc/api.ts"], "only the front-end GET queue changed after the actual execution stage")
    api_path = "web/src/service/pqc/api.ts"
    api = (ROOT / api_path).read_text()
    start = api.index("const pendingReads =")
    end = api.index("export function createManagedDatasets", start)
    restored = (api[:start] + api[end:]).replace("async function executeControl<T>", "async function control<T>", 1)
    checks.equal(hashlib.sha256(restored.encode()).hexdigest(), old[api_path], "removing the GET queue exactly restores the executed API bytes; write transport is unchanged")
    from tests.ui.pqc.runtime import WEB

    for scope in ("web/src/service/pqc", "web/src/views/pqc"):
        for path in (ROOT / scope).rglob("*"):
            if path.is_file():
                staged = WEB / path.relative_to(ROOT / "web")
                checks.equal(
                    hashlib.sha256(staged.read_bytes()).digest(),
                    hashlib.sha256(path.read_bytes()).digest(),
                    "reader regression used the current front-end source: " + path.relative_to(ROOT).as_posix(),
                )


def secret_paths(value, path="$"):
    if isinstance(value, dict):
        paths = []
        for key, child in value.items():
            public_encoding = path.endswith(".key_format") and key == "private_key" and child in ("ecdsa-p256-pkcs8-der", "liboqs-raw")
            if key.lower() in {"private_key", "secret_key", "shared_secret", "access_token", "refresh_token", "authorization", "password"} and not public_encoding:
                paths.append(path + "." + key)
            paths.extend(secret_paths(child, path + "." + key))
        return paths
    if isinstance(value, list):
        return [entry for index, child in enumerate(value) for entry in secret_paths(child, path + "[" + str(index) + "]")]
    if isinstance(value, str):
        return [path] if "PRIVATE KEY-----" in value or re.search(r"[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{16,}", value) else []
    return []


def no_secrets(checks, value):
    found = secret_paths(value)
    checks.require(not found, "public object contains no secret material; offending field paths: " + ",".join(found))


async def verify(checks):
    checks.equal(secret_paths({"manifest": {"key_format": {"private_key": "liboqs-raw"}}}), [], "declared public encoding label is not key material")
    checks.require(secret_paths({"manifest": {"key_format": {"private_key": "actual-key-material"}}}), "encoding metadata cannot hide key material")
    checks.require(secret_paths({"private_key": "liboqs-raw"}), "public encoding exception is limited to the manifest key_format field")
    anchor, trace = execution_anchor(checks)
    verify_sources(checks, anchor)
    checks.equal([row["case_count"] for row in trace["g05"]["groups"]], [8, 8, 16], "real normal, reuse and fault matrices are complete")
    checks.equal([row["planned_item_executions"] for row in trace["g05"]["groups"]], [404, 404, 808], "actual execution sizes match G10")
    required = {
        "G05_eight_real_Run_404_records",
        "G07_close_and_reopen_reads_the_same_persistent_group",
        "G08_old_run_only_link_restores_without_creation",
        "G05_refresh_is_read_only",
        "G10_reuse_creates_new_group",
        "G10_reuse_keeps_exact_dataset_and_parameters",
        "G10_fault_matrix_has_sixteen_cases_808_records",
        "G10_no_Run_identity_reused",
    }
    passed = {row["name"] for row in trace["assertions"] if row["passed"]}
    checks.require(required <= passed, "all real UI creation/reuse/refresh/fault workflow assertions passed in the original execution stage")
    checks.equal(
        [row["name"] for row in trace["assertions"] if not row["passed"]],
        ["same_control_interface_has_at_most_one_uncompleted_request"],
        "no business or matrix assertion failed in the execution stage",
    )
    from tests.ui.pqc.runtime import STAGE

    readers = sorted((ROOT / ".plan/evidence/raw/experiment-settings-01").glob("readers-*/browser-observation.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    reader_path = readers[0]
    reader = json.loads(reader_path.read_text())
    checks.equal(reader["status"], "OBSERVED", "fresh reader regression passed")
    checks.equal(reader["driver_exit_code"], 0, "fresh browser exited successfully")
    checks.equal(reader["errors"], [], "fresh current-source browser has no page, API or network errors")
    checks.require(all(row["passed"] for row in reader["assertions"]), "all fresh reader assertions passed")
    checks.require(reader["network_transport"]["browser_loopback_namespace"] and not reader["network_transport"]["traffic_modified"], "browser uses a byte-preserving isolated loopback transport")
    settings, _, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    import httpx

    from app.business.pqc.domain.models import Acceptance, AttemptRecord, ExperimentCase, ExperimentGroup, RunMetadata
    from app.business.pqc.experiments import catalog
    from app.business.pqc.orchestration.artifacts import read_public_artifact_bytes
    from app.system.models import User
    from app.system.schemas.login import JWTPayload
    from app.system.security import create_access_token
    from tests.ui.pqc.gates import wait_guard_window
    from tools.contracts.boundary import normalize_control

    client = None
    try:
        credentials = json.loads((STAGE / "actor.json").read_text())
        user = await User.get(id=credentials["user_id"], user_name=credentials["user_name"])
        checks.equal([role.role_code for role in await user.by_user_roles.all()], ["R_PQC_OPERATOR"], "the actual reader is an operator, not a superuser")
        token = fixtures._token_for(user, create_access_token, JWTPayload)
        await wait_guard_window(checks)
        current_options = catalog.options()
        client = httpx.Client(base_url=fixtures.CONTROL_ORIGIN, headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=30)
        allowed = {"/experiments/" + item["experiment_id"] + suffix for item in trace["g05"]["groups"] for suffix in ("", "/results?page=1&page_size=20")}
        allowed.update("/runs/" + run_id + suffix for run_id in trace["run_ids"] for suffix in ("/result", "/artifacts/observations"))

        def get(path):
            checks.require(path in allowed, "read-only HTTP route is bound to this execution's exact Group/Run IDs")
            fixtures._CONTROL_REQUEST_BUDGET.acquire()
            response = client.get(path)
            return normalize_control(response.status_code, response.json())

        all_ids = set()
        totals = []
        artifact_hashes = []
        for entry in trace["g05"]["groups"]:
            group = await ExperimentGroup.get(experiment_id=UUID(entry["experiment_id"]), owner_id=str(user.id))
            cases = await ExperimentCase.filter(group_id=group.experiment_id).order_by("ordinal").limit(201)
            checks.equal(len(cases), entry["case_count"], "all persisted Cases belong to the exact observed Group")
            summary = get("/experiments/" + str(group.experiment_id))
            no_secrets(checks, summary)
            page = get("/experiments/" + str(group.experiment_id) + "/results?page=1&page_size=20")
            checks.equal(len(page["items"]), len(cases), "current public Group API returns every Case")
            no_secrets(checks, page)
            total = dict(accepted=0, rejected=0, unknown=0, not_sent=0, total=0)
            for case in cases:
                run_id = str(case.planned_run_id)
                all_ids.add(run_id)
                row = next(item for item in trace["g05"]["rows"] if item["run_id"] == run_id)
                run = await RunMetadata.get(run_id=case.run_id, owner_id=str(user.id))
                current_signature = next(item for item in current_options["signatures"] if item["selection"] == row["algorithm"])
                checks.equal(current_signature["manifest"], case.execution_metadata_snapshot["manifest"], "current native manifest equals the executed snapshot")
                checks.equal(
                    {key: current_signature["capability"].get(key) for key in catalog.STABLE_CAPABILITY_FIELDS},
                    {key: case.execution_metadata_snapshot["capability"].get(key) for key in catalog.STABLE_CAPABILITY_FIELDS},
                    "current native availability, implementation and binary hash still match the actual execution",
                )
                current_binding = next(item for item in current_options["key_establishments"] if item["tls_profile_id"] == row["tls_profile_id"])
                checks.require(current_binding["available"], "the actual TLS binding is still available")
                checks.equal(current_binding["tls_profile"], case.run_config_snapshot["tls_profile"], "complete current TLS binding still equals the real executed snapshot")
                result = get("/runs/" + run_id + "/result")
                checks.equal(result, run.result_snapshot, "current protected RunResult equals the immutable committed real outcome")
                runs._assert_partition(checks, result)
                checks.equal(result["config"], case.run_config_snapshot, "public result preserves the exact Case config")
                checks.equal(result["config"]["algorithm"], row["algorithm"], "actual Run signature equals the UI observation")
                checks.equal(result["config"]["dataset_digest"], row["dataset_digest"], "actual Run digest equals the UI observation")
                checks.equal(result["config"]["tls_profile_id"], row["tls_profile_id"], "actual Run TLS binding equals the UI observation")
                fault = row["scenario"] == "first-amount-plus-one"
                checks.equal(result["state"], "COMPLETED_WITH_REJECTIONS" if fault else "COMPLETED", "actual terminal state matches the selected scenario")
                checks.equal(result["counts"]["rejected"], int(fault), "exactly the specified first record is rejected")
                checks.equal(result["counts"]["accepted"], result["counts"]["total"] - int(fault), "all remaining records are actually accepted")
                for state, name in (("ACCEPTED", "accepted"), ("REJECTED", "rejected"), ("UNKNOWN", "unknown"), ("NOT_SENT", "not_sent"), ("PENDING", "pending")):
                    checks.equal(await Acceptance.filter(run_id=run.run_id, state=state).count(), result["counts"][name], "actual database outcome partition matches " + name)
                checks.equal(await AttemptRecord.filter(run_id=run.run_id).count(), 1, "each <=100-record Run has one real packet Attempt")
                checks.equal(result["counts"]["unknown"] + result["counts"]["not_sent"], 0, "no unknown or unexpectedly unsent record")
                artifact = get("/runs/" + run_id + "/artifacts/observations")
                raw = base64.b64decode(artifact["content_b64"], validate=True)
                checks.equal(hashlib.sha256(raw).hexdigest(), artifact["sha256"], "protected observation download retains its committed digest")
                observations = json.loads(raw)
                checks.equal(len(observations), 1, "each real packet has one immutable TLS observation")
                observation = observations[0]
                actual = observation["transport"]["tls"]["observed"]
                expected_group = case.run_config_snapshot["tls_profile"]["expected_group"]
                checks.equal(actual["group"], expected_group, "real Nginx-observed group matches the submitted binding")
                checks.equal(actual["profile_id"], row["tls_profile_id"], "real TLS profile matches the UI and Case")
                checks.equal(actual["protocol"], "TLSv1.3", "real negotiated protocol is retained")
                checks.equal(observation["transport"]["tls"]["certificate_public_facts"]["public_key_type"], "ECDSA P-256", "classical certificate evidence remains separate from PQ key establishment")
                checks.equal(observation["run_id"], run_id, "TLS evidence belongs to this exact Run")
                checks.equal(observation["packet_id"], result["attempts"][0]["packet_id"], "TLS evidence binds the exact actual packet")
                checks.equal(observation["request_id"], result["attempts"][0]["request_id"], "TLS evidence binds the exact actual request")
                no_secrets(checks, result)
                no_secrets(checks, observations)
                inputs = {}
                for name in ("config.json", "experiment.json"):
                    public_raw = read_public_artifact_bytes(run_id, name)
                    no_secrets(checks, json.loads(public_raw))
                    inputs[name] = hashlib.sha256(public_raw).hexdigest()
                artifact_hashes.append(dict(run_id=run_id, observation_sha256=artifact["sha256"], public_input_sha256=inputs))
                for name in total:
                    total[name] += result["counts"][name]
            totals.append(total)
        checks.equal(len(all_ids), 32, "all 32 Runs are distinct")
        checks.equal(all_ids, set(trace["run_ids"]), "browser and durable Case Run identities match exactly")
        checks.equal(
            totals,
            [
                dict(accepted=404, rejected=0, unknown=0, not_sent=0, total=404),
                dict(accepted=404, rejected=0, unknown=0, not_sent=0, total=404),
                dict(accepted=800, rejected=8, unknown=0, not_sent=0, total=808),
            ],
            "all G10 totals come from actual committed bank outcomes",
        )
        return dict(
            strategy="Retain the real 32-Run execution; verify the GET-only patch, fresh browser reads, live operator APIs, database counts and packet TLS evidence without recomputing crypto",
            execution_stage=str(ANCHOR.relative_to(ROOT)),
            execution_stage_sha256=hashlib.sha256(ANCHOR.read_bytes()).hexdigest(),
            original_browser_status=trace["status"],
            original_workflow_passed_assertions=len([row for row in trace["assertions"] if row["passed"]]),
            reader_artifact=reader_path.relative_to(ROOT).as_posix(),
            reader_sha256=hashlib.sha256(reader_path.read_bytes()).hexdigest(),
            groups=trace["g05"]["groups"],
            totals=totals,
            observations=artifact_hashes,
            native_workloads_repeated=0,
        )
    finally:
        if client is not None:
            client.close()
        await fixtures.close_live_runtime(tortoise)


def main():
    checks = runs.Checks("G10-RESUMED-VALIDATION")
    try:
        value = asyncio.run(verify(checks))
        checks.require(not checks.failures, "no resumed validation failure is ignored")
    except Exception as error:
        print(json.dumps(dict(status="FAIL", assertions=checks.assertions, failures=checks.failures, failure=str(error) if isinstance(error, AssertionError) else runs._safe_failure(error))))
        return 1
    print(json.dumps(dict(status="PASS", assertions=checks.assertions, **value)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
