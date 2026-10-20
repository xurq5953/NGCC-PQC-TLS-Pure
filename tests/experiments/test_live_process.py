"""Real Group cancellation, native failure and accepted-work recovery on bound WSL."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from tests.runs import fixtures
from tests.runs import gates as runs


async def verify(checks: runs.Checks, artifacts: list[str]) -> None:
    import httpx

    from tests.ui.pqc.runtime import STAGE
    from tools.contracts.boundary import normalize_control

    settings, bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    from app.business.pqc.domain.models import Acceptance, AttemptRecord, ExperimentCase, RunMetadata
    from app.business.pqc.experiments import scheduler
    from app.business.pqc.orchestration import runtime_files
    from app.system.models import User
    from app.system.schemas.login import JWTPayload
    from app.system.security import create_access_token
    from worker.pqc.lease import SingleWorkerLease

    credentials = json.loads((STAGE / "actor.json").read_text())
    user = await User.get(id=credentials["user_id"], user_name=credentials["user_name"])
    token = fixtures._token_for(user, create_access_token, JWTPayload)
    actor = SimpleNamespace(user_id=user.id, user_name=user.user_name, request=lambda method, route, body=None: fixtures.control_request(method, route, token, body))
    groups = []
    runs._GATE_RUN_IDS.clear()
    await runs._assert_clean_gate_start(checks)
    await runs._assert_fault_wrapper(checks, bank)

    async with httpx.AsyncClient(base_url=fixtures.CONTROL_ORIGIN, headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=30) as client:

        async def api(method, route, body=None):
            response = await client.request(method, route, json=body)
            return normalize_control(response.status_code, response.json())

        async def datasets(counts):
            response = await api("POST", "/datasets", dict(control_contract_version="1.1.0", client_request_id=str(uuid4()), counts=counts))
            return response["datasets"]

        async def create_group(batches, algorithm="ecdsa", keys=None):
            options = await api("GET", "/experiment-options")
            leaf = next(item["selection"] for item in options["signatures"] if item["selection"]["algorithm_id"] == algorithm and item["capability"]["available"])
            selection = dict(
                control_contract_version="1.1.0", dataset_ids=[row["dataset_id"] for row in batches], signatures=[leaf], key_establishment_ids=keys or ["ke-classical-x25519"], scenarios=["normal"]
            )
            preview = await api("POST", "/experiments/preview", selection)
            checks.require(preview["can_execute"], "real authenticated Group preview is executable")
            group = await api("POST", "/experiments", dict(selection, client_request_id=str(uuid4()), preview_hash=preview["preview_hash"]))
            groups.append(group["experiment_id"])
            cases = await ExperimentCase.filter(group_id=UUID(group["experiment_id"])).order_by("ordinal")
            artifacts.append("group:" + group["experiment_id"])
            return group, cases

        async def materialize(case):
            with SingleWorkerLease() as lease:
                await scheduler.materialize(lease, case.case_id)
                await scheduler.repair_inputs(await ExperimentCase.get(case_id=case.case_id))
            runs._GATE_RUN_IDS.add(str(case.planned_run_id))

        try:
            # Single-child cancellation leaves the third Case schedulable.
            batches = [(await datasets([1]))[0] for _ in range(3)]
            group, cases = await create_group(batches)
            await runs._run_worker_once(checks)
            checks.equal((await RunMetadata.get(run_id=cases[0].planned_run_id)).state, "COMPLETED", "--once executes the first previously PLANNED Case")
            checks.equal((await ExperimentCase.get(case_id=cases[1].case_id)).phase, "PLANNED", "--once leaves the second Case unmaterialized")
            runs._GATE_RUN_IDS.add(str(cases[0].planned_run_id))
            await materialize(cases[1])
            await api("POST", f"/runs/{cases[1].planned_run_id}/cancel")
            await runs._run_worker_once(checks)
            runs._GATE_RUN_IDS.add(str(cases[2].planned_run_id))
            summary = await api("GET", "/experiments/" + group["experiment_id"])
            checks.equal(summary["status"], "PARTIAL_CANCELLED", "single Run cancellation does not cancel the Group or its other Cases")
            checks.equal((await RunMetadata.get(run_id=cases[2].planned_run_id)).state, "COMPLETED", "later real Case executes after another child was cancelled")
            checks.equal(summary["completed_count"], 2, "both other real child Runs completed")

            # Stop a real marked C sign_batch. The following Case still runs.
            group, cases = await create_group(await datasets([1000]), "ml-dsa", ["ke-classical-x25519", "ke-hybrid-x25519-mlkem768"])
            first = cases[0]
            await materialize(first)
            run_id = str(first.planned_run_id)
            runs._enable_native_stop(checks, run_id)
            worker = await runs._start_native_crash_worker(run_id, user.id)
            await runs._wait_state(checks, actor, run_id, {"RUNNING"}, timeout_seconds=90)
            algorithm = first.run_config_snapshot["algorithm"]
            binary = runs._algorithm_run_binary(algorithm)
            lease_record, child = await runs._wait_for_child(checks, run_id, executable=binary, timeout_seconds=90)
            checks.require(lease_record["worker"] == worker.identity and runs._proc_state(child["identity"]["pid"]) in {"T", "t"}, "the marked real sign child is paused under this exact worker lease")
            runs._signal_exact_child_group(checks, child, signal.SIGKILL, executable=binary)
            await runs._wait_worker(checks, worker, timeout_seconds=60)
            checks.equal((await RunMetadata.get(run_id=first.planned_run_id)).state, "FAILED", "a real native process death remains FAILED")
            marker = runtime_files.run_directory(run_id) / "gate-native-stop.json"
            if marker.exists():
                marker.unlink()
            await runs._run_worker_once(checks)
            runs._GATE_RUN_IDS.add(str(cases[1].planned_run_id))
            checks.equal((await api("GET", "/experiments/" + group["experiment_id"]))["status"], "PARTIAL_FAILED", "a failed real child does not prevent the later child completing")

            # In-flight Group cancellation and a second worker cannot erase
            # actual first-packet acceptances or start the remaining Case.
            for crash in (False, True):
                group, cases = await create_group(await datasets([100, 1000]), "ml-dsa")
                first = cases[0]
                await materialize(first)
                run_id = str(first.planned_run_id)
                runs._enable_first_response_hold(checks, run_id)
                worker = await runs._start_worker()
                _, packet = await runs._wait_packet_file(checks, actor, run_id)
                held = await runs._wait_first_response_held(checks, run_id, packet)
                checks.equal(await Acceptance.filter(run_id=first.planned_run_id, state="ACCEPTED").count(), 100, "real bank committed exactly the first 100 records before the interruption")
                competitor = await runs._start_worker(capture=True)
                await runs._wait_worker(checks, competitor, timeout_seconds=20, expect_code=1)
                checks.equal((await ExperimentCase.get(case_id=cases[1].case_id)).phase, "PLANNED", "a competing worker cannot execute another Case")
                if crash:
                    runs._signal_worker(worker, signal.SIGKILL)
                    await runs._wait_worker(checks, worker, timeout_seconds=15, expect_code=-signal.SIGKILL)
                    await runs._run_worker_once(checks)
                    result = await RunMetadata.get(run_id=first.planned_run_id)
                    checks.equal(result.state, "RECOVERY_REQUIRED", "real accepted-work crash closes without automatic resend")
                    checks.equal((await api("GET", "/experiments/" + group["experiment_id"]))["status"], "RECOVERY_REQUIRED", "Group pauses its remaining Case for recovery")
                    checks.equal((await ExperimentCase.get(case_id=cases[1].case_id)).phase, "PLANNED", "recovery does not start the next Case")
                    await api("POST", "/experiments/" + group["experiment_id"] + "/cancel")
                else:
                    await api("POST", "/experiments/" + group["experiment_id"] + "/cancel")
                    await runs._wait_worker(checks, worker, timeout_seconds=40)
                await runs._release_first_response(checks, run_id, held, confirm=True)
                final = await api("GET", "/experiments/" + group["experiment_id"])
                checks.equal(final["status"], "CANCELLED", "remaining Group combinations close without executing")
                checks.equal(await Acceptance.filter(run_id=first.planned_run_id, state="ACCEPTED").count(), 100, "all actual committed bank acceptances survive cancellation/recovery")
                checks.equal(await AttemptRecord.filter(run_id=first.planned_run_id).count(), 1, "interruption and recovery never send a second Attempt")
                checks.check((await ExperimentCase.get(case_id=cases[1].case_id)).run_id is None, "unstarted second Case has no Run")

            # Actual COMPLETED persistence before lease cleanup, then logical
            # Dataset removal and recovery, retains the one real acceptance.
            group, cases = await create_group(await datasets([1]))
            run_id = str(cases[0].planned_run_id)
            argv = [sys.executable, "-B", "-m", "tests.experiments.live_child"]
            process = await asyncio.create_subprocess_exec(
                *argv, cwd=fixtures.ROOT, env=os.environ.copy(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True
            )
            worker = await runs._register_launched_worker(process, argv)
            runs._GATE_RUN_IDS.add(run_id)
            await runs._wait_worker(checks, worker, timeout_seconds=90, expect_code=77)
            before = (await RunMetadata.get(run_id=cases[0].planned_run_id)).result_snapshot
            checks.equal(before["state"], "COMPLETED", "real one-record Run committed COMPLETED before lease cleanup crash")
            await api("DELETE", "/datasets/" + str(cases[0].dataset_id))
            await runs._run_worker_once(checks)
            checks.equal((await RunMetadata.get(run_id=cases[0].planned_run_id)).result_snapshot, before, "deleted historical Dataset and terminal lease recovery do not rewrite results")
            checks.equal(await Acceptance.filter(run_id=cases[0].planned_run_id, state="ACCEPTED").count(), 1, "terminal lease recovery preserves exactly one actual acceptance")
            checks.equal(await AttemptRecord.filter(run_id=cases[0].planned_run_id).count(), 1, "terminal lease recovery does not resend")
        finally:
            for group_id in groups:
                try:
                    await api("POST", "/experiments/" + group_id + "/cancel")
                    rows = await ExperimentCase.filter(group_id=UUID(group_id), run_id__isnull=False).limit(200).values("run_id")
                    runs._GATE_RUN_IDS.update(str(row["run_id"]) for row in rows)
                except Exception:
                    runs._cleanup_blocked(checks, "experiment-group-cleanup")
            for cleanup in (
                lambda: runs._release_registered_response_holds(checks),
                lambda: runs._cancel_registered_runs(checks, actor),
                lambda: runs._cleanup_owned_workers(checks),
                lambda: runs._close_registered_cancelled_runs(checks, actor),
            ):
                try:
                    await cleanup()
                except Exception:
                    runs._cleanup_blocked(checks, "experiment-owned-worker-cleanup")
            await fixtures.close_live_runtime(tortoise)


def main() -> int:
    from tests.experiments.evidence import ROOT, snapshot

    started_at = datetime.now(timezone.utc).isoformat()
    source_snapshot = snapshot()
    checks = runs.Checks("EXPERIMENT-G06-G07-LIVE")
    artifacts = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            asyncio.run(verify(checks, artifacts))
        except Exception as error:
            checks.failures.append(runs._safe_failure(error))
    value = dict(
        gate="G06/G07 actual Group process interruptions",
        status="PASS" if checks.assertions > 0 and not checks.failures else "FAIL",
        assertions=checks.assertions,
        failures=checks.failures,
        groups=artifacts,
        started_at=started_at,
        finished_at=datetime.now(timezone.utc).isoformat(),
        source_snapshot=source_snapshot,
        tested_head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
    )
    destination = ROOT / ".plan/evidence/raw/experiment-settings-01" / ("live-process-" + uuid4().hex + ".json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    value["artifact"] = destination.relative_to(ROOT).as_posix()
    destination.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    (ROOT / ".plan/evidence/experiment-settings-01-live-process.json").write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: item for key, item in value.items() if key != "source_snapshot"}))
    return int(value["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
