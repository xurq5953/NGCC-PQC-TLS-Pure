"""Root-owned mandatory P08 browser and presentation acceptance."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request
from uuid import UUID

from tests.runs import fixtures
from tests.runs import gates as runs
from tests.ui.pqc import runtime
from tests.ui.pqc.browser_runtime import observe

GATES = tuple(f"P08-G0{i}" for i in range(1, 7))


def safe_failure(error: Exception) -> str:
    category = runs._safe_failure(error)
    locations = []
    for frame, line in traceback.walk_tb(error.__traceback__):
        try:
            relative = Path(frame.f_code.co_filename).resolve().relative_to(runtime.ROOT).as_posix()
        except (OSError, ValueError):
            continue
        if relative.startswith("tests/ui/pqc/") and relative.endswith(".py"):
            locations.append(f"{relative}:{line}")
    return category + (" at " + ",".join(locations[-4:]) if locations else "")


def assert_ui_counts(checks: runs.Checks, visible: dict, result: dict) -> None:
    labels = {"指令已受理": "accepted", "验签拒绝": "rejected", "未发送": "not_sent", "结果待确认": "unknown", "尚待处理": "pending"}
    for label, key in labels.items():
        value = visible.get(label)
        checks.require(isinstance(value, str) and re.fullmatch(r"[0-9][0-9,]*", value) is not None, "actual UI " + label + " contains an integer observation")
        checks.equal(int(value.replace(",", "")), result["counts"][key], "actual UI " + label + " equals the committed Run result")


async def wait_guard_window(checks: runs.Checks) -> None:
    """Start independent browser scenarios after prior loopback traffic expires."""
    from redis.asyncio import Redis

    from app.core.config import APP_SETTINGS

    window = APP_SETTINGS.GUARD_RATE_LIMIT_WINDOW
    checks.require(window == 60 and APP_SETTINGS.GUARD_RATE_LIMIT == 100, "browser acceptance retains the original 100-request, 60-second Guard policy")
    keys = (
        "guard_core:rate_limit:rate:127.0.0.1",
        "guard_core:rate_limit:rate:127.0.0.1:/api/v1/auth/login",
        "guard_core:rate_limit:rate:127.0.0.1:/api/v1/auth/refresh-token",
    )
    client = Redis.from_url(APP_SETTINGS.REDIS_URL, decode_responses=False)
    deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + window + 3
    try:
        while True:
            remaining = 0.0
            for key in keys:
                # Only security timestamp metadata; never delete or reset keys.
                latest = await client.zrange(key, -1, -1, withscores=True)
                if latest:
                    remaining = max(remaining, float(latest[0][1]) + window + 0.25 - time.time())
            if remaining <= 0:
                break
            checks.require(remaining <= window + 1 and time.clock_gettime(time.CLOCK_MONOTONIC_RAW) < deadline, "prior Guard traffic retires within its unchanged bounded window")
            await asyncio.sleep(min(remaining, 1.0))
    finally:
        await fixtures._close_redis_client(client)
    checks.require(True, "independent browser case starts after previous Guard traffic naturally expires")


async def assert_unbuilt_preflight(checks: runs.Checks, actor, token: str, lifecycle: dict) -> None:
    from app.business.pqc.domain.models import RunMetadata

    dataset = await runs._new_dataset(checks, actor, 1, 0x5080003)
    triple = lifecycle["fixture_triple"]
    body = {
        "datasetId": dataset["dataset_id"],
        "algorithm": {"algorithmId": triple["algorithm_id"], "parameterSetId": triple["parameter_set_id"], "implementationId": triple["implementation_id"]},
        "tlsProfileId": "tls-classical-v1",
        "packetSize": 1,
    }
    before = await RunMetadata.filter(owner_id=str(actor.user_id)).count()
    request = Request(
        "http://127.0.0.1:21999/api/v1/business/pqc/v1/runs",
        data=json.dumps(body, separators=(",", ":")).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    )
    fixtures._CONTROL_REQUEST_BUDGET.acquire()
    try:
        with fixtures._OPENER.open(request, timeout=fixtures.CONTROL_TIMEOUT_SECONDS) as response:
            status, raw = response.status, response.read(fixtures.MAX_CONTROL_RESPONSE + 1)
    except HTTPError as error:
        status, raw = error.code, error.read(fixtures.MAX_CONTROL_RESPONSE + 1)
    checks.require(len(raw) <= fixtures.MAX_CONTROL_RESPONSE, "unavailable preflight response stays within the fixed limit")
    reply = fixtures.Reply(status, fixtures._strict_json(raw))
    code, reason = fixtures.gate_error(reply)
    checks.require(status == 200 and code == "4400" and reason == "NATIVE_UNAVAILABLE", "actual authenticated HTTP Run request is refused by unavailable native preflight")
    checks.equal(await RunMetadata.filter(owner_id=str(actor.user_id)).count(), before, "unavailable HTTP Run request creates no owned Run metadata row")


def evidence_root(gate: str) -> Path:
    run_id = os.environ.get("PLAN_GATE_RUN_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9-]+", run_id) or os.environ.get("PLAN_GATE_ID") != gate:
        raise RuntimeError("P08 requires the registered immutable gate invocation")
    root = runtime.ROOT / ".plan/evidence/raw/P08" / run_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def checked_frontend(action: str, output: Path) -> None:
    result = subprocess.run([str(runtime.TOOLS / "just"), action, "frontend"], cwd=runtime.PROJECT, env=runtime.environment(), capture_output=True, timeout=900)
    output.write_bytes(result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError("Original frontend " + action + " failed; diagnostic retained")


async def dispatch(gate: str, checks: runs.Checks, artifacts: list[str]) -> None:
    root = evidence_root(gate)
    if gate == "P08-G04":
        report = root / "P08-G04-unit-results.json"
        runtime.unit(report)
        value = json.loads(report.read_text())
        checks.require(value["numFailedTests"] == 0 and value["numPendingTests"] == 0, "all targeted boundary/race/presentation checks pass without skips")
        checks.require(value["numPassedTests"] >= 22, "actual null/error/UNKNOWN panel checks and store boundaries executed")
        expected_files = {"api-boundary.test.ts": 4, "observations-projection.test.ts": 6, "store-projection.test.ts": 10, "panel-display.test.ts": 2}
        reports = {Path(row["name"]).name: row for row in value["testResults"]}
        for name, minimum in expected_files.items():
            row = reports.get(name, {})
            cases = row.get("assertionResults", [])
            checks.require(
                row.get("status") == "passed" and len(cases) >= minimum and all(case.get("status") == "passed" for case in cases),
                "mandatory boundary/presentation file executed without skips: " + name,
            )
        checks.assertions += value["numPassedTests"]
        artifacts.append(report.relative_to(runtime.ROOT).as_posix())
        return
    if gate == "P08-G06":
        runtime.sync_sources()
        for action in ("typecheck", "build"):
            log = root / f"P08-G06-{action}.txt"
            checked_frontend(action, log)
            artifacts.append(log.relative_to(runtime.ROOT).as_posix())
            checks.check(True, "original project " + action + " passes with both actual route entries")
    settings, bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    worker = None
    actor = None
    observed = None
    output = root / (gate + "-browser")
    before = set()
    try:
        from app.business.pqc.domain.models import Acceptance, RunMetadata
        from app.system.models import User
        from app.system.schemas.login import JWTPayload
        from app.system.security import create_access_token

        credentials = json.loads((runtime.STAGE / "actor.json").read_text())
        user = await User.get(id=credentials["user_id"], user_name=credentials["user_name"])
        token = fixtures._token_for(user, create_access_token, JWTPayload)
        actor = SimpleNamespace(
            user_id=user.id, user_name=credentials["user_name"], token_path=runtime.STAGE / "actor.json", request=lambda method, route, body=None: fixtures.control_request(method, route, token, body)
        )
        initial_rows = await RunMetadata.filter(owner_id=str(user.id)).limit(101).values("run_id")
        before = set(str(row["run_id"]) for row in initial_rows)
        checks.require(len(initial_rows) <= 100, "owned UI history remains within the finite gate-entry bound")
        runs._GATE_RUN_IDS.clear()
        await runs._assert_clean_gate_start(checks)
        await wait_guard_window(checks)
        if gate in ("P08-G01", "P08-G02", "P08-G05"):
            worker = await runs._start_worker(serve=True)
            # Wait until the original engine has installed its signal handlers
            # and acquired its real lease before browser startup may fail.
            from app.business.pqc.orchestration import runtime_files

            deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + 30
            ready = False
            while time.clock_gettime(time.CLOCK_MONOTONIC_RAW) < deadline:
                process_root = Path("/proc") / str(worker.process.pid)
                if fixtures.safe_proc_identity(worker.process.pid) == worker.identity:
                    status = (process_root / "status").read_text()
                    caught = int(next(line for line in status.splitlines() if line.startswith("SigCgt:")).split()[1], 16)
                    handlers_ready = all(caught & (1 << (number - 1)) for number in (signal.SIGTERM, signal.SIGINT))
                    lock_ready = False
                    for descriptor in (process_root / "fd").iterdir():
                        try:
                            if descriptor.resolve() == runtime_files.RUNS / "worker.lock":
                                lock_ready = "FLOCK" in (process_root / "fdinfo" / descriptor.name).read_text()
                        except FileNotFoundError:
                            continue
                    ready = handlers_ready and lock_ready
                    if ready:
                        break
                if worker.process.returncode is not None:
                    break
                await asyncio.sleep(0.05)
            checks.require(ready, "original serving engine has signal handlers and holds its actual global flock before browser startup")
        if gate == "P08-G03":
            from tests.ui.pqc.capability_runtime import service

            with service(bank) as (report, identity):
                observed = observe(gate, output)
                lifecycle = json.loads(bank.read(report))
                checks.equal(observed["g03"]["capability"], lifecycle["fixture_triple"]["algorithm_id"], "browser discovered the exact new isolated registration without a frontend change")
                for key in ("parameter_set_id", "implementation_id"):
                    checks.equal(observed["g03"][key], lifecycle["fixture_triple"][key], "browser unavailable registration matches exact " + key)
                await assert_unbuilt_preflight(checks, actor, token, lifecycle)
                lifecycle = json.loads(bank.read(report))
                checks.equal(lifecycle.get("create_run_boundary_calls"), 0, "unavailable registry never reaches business persistence")
                checks.equal(lifecycle.get("capability_reason_code"), "NATIVE_UNAVAILABLE", "actual isolated registry preserves the production unavailable reason")
                lifecycle["parent_identity"] = identity
                saved = root / "P08-G03-real-registry-lifecycle.json"
                saved.write_text(json.dumps(lifecycle, indent=2) + "\n")
                artifacts.append(saved.relative_to(runtime.ROOT).as_posix())
        else:
            observed = observe(gate, output, seed=0x5080000 + int(gate[-1]))
        checks.require(observed["driver_exit_code"] == 0 and observed["status"] == "OBSERVED", "original login and actual browser interactions succeed")
        checks.require(bool(observed["assertions"]) and all(a["passed"] for a in observed["assertions"]), "all real browser assertions succeed")
        checks.assertions += len(observed["assertions"])
        checks.equal(observed["errors"], [], "no browser console/page/control error was silently ignored")
        if gate == "P08-G05":
            expected_cases = sum(group["case_count"] for group in observed["g05"]["groups"])
            checks.equal(len(set(observed["run_ids"])), expected_cases, "complete matrices have distinct independent Runs")
            from app.business.pqc.domain.models import ExperimentCase, ExperimentGroup
            associated = set()
            for entry in observed["g05"]["groups"]:
                group = await ExperimentGroup.get(experiment_id=UUID(entry["experiment_id"]), owner_id=str(user.id))
                cases = await ExperimentCase.filter(group_id=group.experiment_id).order_by("ordinal")
                associated.update(str(case.run_id) for case in cases)
                checks.equal(len(cases), entry["case_count"], "no combination is omitted")
            checks.equal(associated, set(observed["run_ids"]), "browser and persistent Case identities match exactly")
        for run_id in observed["run_ids"]:
            run = await RunMetadata.get(run_id=UUID(run_id), owner_id=str(user.id))
            runs._GATE_RUN_IDS.add(run_id)
            checks.require(run.state in runs.TERMINAL and isinstance(run.result_snapshot, dict), "browser Run has a durable terminal database result")
            result = run.result_snapshot
            runs._assert_partition(checks, result)
            if gate in ("P08-G01", "P08-G02"):
                record = observed["g01" if gate == "P08-G01" else "g02"]
                visible, algorithm, profile = record["ui_counts"], record["algorithm"], record["tls_profile_id"]
                checks.equal(record["state"], run.state, "browser terminal state equals durable Run state")
            else:
                record = next(item for item in observed["g05"]["rows"] if item["run_id"] == run_id)
                visible, algorithm, profile = record["ui_counts"], record["algorithm"], record["tls_profile_id"]
                checks.equal(record["state"], run.state, "combination browser state equals durable Run state")
            checks.equal(str(run.dataset_id), record["dataset_id"], "browser Run references the exact observed Dataset")
            checks.equal(run.config_snapshot["dataset_digest"], record["dataset_digest"], "browser frozen digest equals immutable Run config")
            checks.equal(run.config_snapshot["algorithm"], algorithm, "browser selected exact native triple equals immutable Run config")
            checks.equal(run.config_snapshot["tls_profile_id"], profile, "browser selected TLS profile equals immutable Run config")
            assert_ui_counts(checks, visible, result)
            accepted = await Acceptance.filter(run_id=UUID(run_id), state="ACCEPTED").count()
            rejected = await Acceptance.filter(run_id=UUID(run_id), state="REJECTED").count()
            checks.equal(accepted, result["counts"]["accepted"], "database accepted rows equal the actual published Run counts")
            checks.equal(rejected, result["counts"]["rejected"], "database rejected rows equal the actual published Run counts")
            if gate == "P08-G05":
                expected_rejected = 1 if record["scenario"] == "first-amount-plus-one" else 0
                checks.equal(result["counts"]["rejected"], expected_rejected, "only the selected fixed first-record fault is rejected")
                checks.equal(result["counts"]["accepted"], result["counts"]["total"] - expected_rejected, "all other records are actually accepted")
                checks.equal(result["counts"]["unknown"] + result["counts"]["not_sent"], 0, "no unconfirmed or unexpectedly unsent records")
            for state, key in (("NOT_SENT", "not_sent"), ("UNKNOWN", "unknown"), ("PENDING", "pending")):
                checks.equal(await Acceptance.filter(run_id=UUID(run_id), state=state).count(), result["counts"][key], "database " + state + " rows equal the actual published Run counts")
            if gate == "P08-G01":
                checks.equal(result["counts"]["total"], 100, "browser generated and executed 100 real instructions")
                checks.equal(accepted, 100, "browser success corresponds to 100 actual C-verified unique acceptances")
            if gate == "P08-G02":
                checks.equal(result["counts"]["total"], 1000, "refresh/page/cancel scenario uses the real 1000-item Dataset")
                checks.equal(run.state, "CANCELLED", "same browser Run was genuinely cancelled without duplicate creation")
        expected_runs = sum(group["case_count"] for group in observed["g05"]["groups"]) if gate == "P08-G05" else {"P08-G01": 1, "P08-G02": 1, "P08-G03": 0, "P08-G06": 0}[gate]
        checks.equal(len(observed["run_ids"]), expected_runs, "browser creates exactly the mandatory number of Runs")
    finally:
        try:
            from app.business.pqc.domain.models import RunMetadata

            if actor is not None:
                rows = await RunMetadata.filter(owner_id=str(actor.user_id)).limit(101).values("run_id")
                if len(rows) > 100:
                    runs._cleanup_blocked(checks, "P08-owned-history-bound")
                runs._GATE_RUN_IDS.update(str(row["run_id"]) for row in rows if str(row["run_id"]) not in before)
        except Exception as error:
            runs._cleanup_blocked(checks, "P08-discovery-" + safe_failure(error))

        async def stop_serving_worker() -> None:
            if worker is not None and worker.process.returncode is None:
                runs._signal_worker(worker, signal.SIGTERM)
                await runs._wait_worker(checks, worker, timeout_seconds=90)

        try:
            for cleanup in (
                lambda: runs._cancel_registered_runs(checks, actor),
                stop_serving_worker,
                lambda: runs._cleanup_owned_workers(checks),
                lambda: runs._close_registered_cancelled_runs(checks, actor),
            ):
                try:
                    await cleanup()
                except Exception as error:
                    runs._cleanup_blocked(checks, "P08-owned-cleanup-" + safe_failure(error))
            runs._persist_cleanup_blocked_marker(checks, actor)
        finally:
            await fixtures.close_live_runtime(tortoise)
            if output.exists():
                artifacts.extend(p.relative_to(runtime.ROOT).as_posix() for p in output.iterdir() if p.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", required=True, choices=GATES)
    gate = parser.parse_args().gate
    checks = runs.Checks(gate)
    artifacts: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            asyncio.run(dispatch(gate, checks, artifacts))
        except Exception as error:
            checks.failures.append("P08 stopped safely: " + safe_failure(error))
    value = {
        "gate_id": gate,
        "status": "PASS" if checks.assertions > 0 and not checks.failures else "FAIL",
        "assertions": checks.assertions,
        "skipped": 0,
        "failures": checks.failures,
        "artifacts": sorted(set(artifacts)),
        "known_limits": [
            "Dataset generate/freeze/restore returns one bounded full DTO; high-frequency item rendering is paginated at 50.",
            "Browser controls experiments; actual payment TLS is performed by fixed OQS curl, with ECDSA certificates.",
        ],
    }
    print(json.dumps(value, separators=(",", ":"), sort_keys=True))
    return 0 if value["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
