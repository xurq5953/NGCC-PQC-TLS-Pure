"""Read-only live browser regression against one owned terminal Case."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from uuid import uuid4

from tests.experiments.checks import Checks
from tests.runs import fixtures
from tests.ui.pqc import runtime
from tests.ui.pqc.browser_runtime import observe


async def verify(checks: Checks) -> dict:
    settings, _, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    from app.business.pqc.domain.models import ExperimentCase, ExperimentGroup, RunMetadata
    from tests.ui.pqc.gates import wait_guard_window

    try:
        actor = json.loads((runtime.STAGE / "actor.json").read_text())
        group = await ExperimentGroup.filter(owner_id=str(actor["user_id"])).order_by("-created_at").limit(1).first()
        checks.check(group is not None)
        case = await ExperimentCase.filter(group_id=group.experiment_id, run_id__isnull=False).order_by("ordinal").limit(1).first()
        run = await RunMetadata.get(run_id=case.run_id, owner_id=str(actor["user_id"]))
        checks.check(run.state in {"COMPLETED", "COMPLETED_WITH_REJECTIONS"})
        before = run.result_snapshot
        await wait_guard_window(SimpleNamespace(require=checks.check))
        os.environ.update(
            PQFIN_EXPERIMENT_READERS="true",
            PQFIN_READ_GROUP=str(group.experiment_id),
            PQFIN_READ_RUN=str(run.run_id),
            PQFIN_READ_DATASET=str(run.dataset_id),
            PQFIN_READ_TLS_GROUP=run.config_snapshot["tls_profile"]["expected_group"],
        )
        output = runtime.ROOT / ".plan/evidence/raw/experiment-settings-01" / ("readers-" + uuid4().hex)
        observed = observe("fixed", output)
        checks.equal(observed["status"], "OBSERVED")
        checks.equal(observed["errors"], [])
        checks.check(all(row["passed"] for row in observed["assertions"]))
        checks.assertions += len(observed["assertions"])
        checks.equal((await RunMetadata.get(run_id=run.run_id)).result_snapshot, before)
        return dict(artifact=(output / "browser-observation.json").relative_to(runtime.ROOT).as_posix())
    finally:
        await fixtures.close_live_runtime(tortoise)


def main() -> int:
    checks = Checks()
    try:
        details = asyncio.run(verify(checks))
    except Exception as error:
        print(json.dumps(dict(status="FAIL", assertions=checks.assertions, error=str(error) if isinstance(error, fixtures.GateSetupError) else type(error).__name__)))
        return 1
    print(json.dumps(dict(status="PASS", assertions=checks.assertions, **details)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
