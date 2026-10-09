"""Fresh P09 gate dispatcher with the original private runtime and cleanup."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import io
import json
import traceback
from pathlib import Path

from tests.phase1 import fixtures as shared
from tests.runs import fixtures
from tests.runs import gates as runs

GATE_IDS = tuple(f"P09-G0{index}" for index in range(1, 8))


def safe_failure(error: Exception) -> str:
    locations = []
    for frame, line in traceback.walk_tb(error.__traceback__):
        try:
            relative = Path(frame.f_code.co_filename).resolve().relative_to(fixtures.ROOT).as_posix()
        except (OSError, ValueError):
            continue
        if relative.startswith("tests/phase1/") and relative.endswith(".py"):
            locations.append(f"{relative}:{line}")
    return runs._safe_failure(error) + (" at " + ",".join(locations[-4:]) if locations else "")


async def dispatch(gate_id: str, checks: runs.Checks) -> None:
    checks.require(gate_id in GATE_IDS, "fixed fresh P09 gate selected")
    runs._GATE_RUN_IDS.clear()
    settings, bank_runtime, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    actor = None
    try:
        await runs._assert_clean_gate_start(checks)
        actor = await fixtures.create_live_actor(runs.API_NAMES)
        shared.install(shared.LiveContext(checks, actor, settings, tortoise, bank_runtime))
        number = int(gate_id[-1])
        lane = "a" if number in (1, 2, 6, 7) else "b"
        module = importlib.import_module(f"tests.phase1.cases_{lane}")
        await getattr(module, f"gate_g0{number}")(checks)
    finally:
        shared.install(None)
        for cleanup in (
            lambda: runs._discover_owned_created_runs(actor),
            lambda: runs._release_registered_response_holds(checks),
            lambda: runs._cancel_registered_runs(checks, actor),
            lambda: runs._cleanup_owned_workers(checks),
            lambda: runs._close_registered_cancelled_runs(checks, actor),
            lambda: runs._clear_ready_response_holds(checks, actor),
        ):
            try:
                await cleanup()
            except Exception as error:
                runs._cleanup_blocked(checks, "P09-cleanup-" + runs._safe_failure(error))
        try:
            runs._cleanup_gate_workdirs(checks)
        except Exception as error:
            runs._cleanup_blocked(checks, "P09-workspace-" + runs._safe_failure(error))
        preserve_actor = runs._persist_cleanup_blocked_marker(checks, actor)
        try:
            if actor is not None and not preserve_actor:
                await fixtures.cleanup_live_actor(actor, settings)
        except Exception as error:
            runs._cleanup_blocked(checks, "P09-actor-" + runs._safe_failure(error))
            runs._persist_cleanup_blocked_marker(checks, actor)
        finally:
            await fixtures.close_live_runtime(tortoise)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", choices=GATE_IDS, required=True)
    args = parser.parse_args()
    checks = runs.Checks(args.gate)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            asyncio.run(dispatch(args.gate, checks))
        except runs.GateStop:
            pass
        except Exception as error:
            checks.failures.append("P09 stopped safely: " + safe_failure(error))
    result = {"gate_id": args.gate, "status": "PASS" if checks.assertions > 0 and not checks.failures else "FAIL", "assertions": checks.assertions, "skipped": 0, "failures": checks.failures}
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
