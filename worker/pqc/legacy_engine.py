"""Optional legacy recovery only; no new execution or task dispatch."""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path

from app.business.pqc.business import repository as business  # noqa: E402
from app.business.pqc.domain.models import RunMetadata  # noqa: E402
from app.business.pqc.orchestration import repository  # noqa: E402
from app.business.pqc.orchestration import runtime_files as files  # noqa: E402
from app.business.pqc.orchestration.artifacts import assemble_result, publish_result  # noqa: E402
from tools.contracts.errors import ContractError  # noqa: E402
from worker.pqc.lease import SingleWorkerLease  # noqa: E402

_NAMES = ("sign_compute_ns", "verify_compute_ns", "native_wall_ms", "batch_elapsed_ms", "tls_phase_observed_ms")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def plain(value):
    from collections.abc import Mapping

    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    return value


def missing_timings() -> dict:
    return {**{n: None for n in _NAMES}, "reason_codes": {n: "NOT_MEASURED" for n in _NAMES}}


async def close_pending(run_id: str, reason: str) -> None:
    """Read bank-persisted decisions first; never infer acceptance from upload."""
    snapshot = await repository.snapshot(run_id)
    sent = {p for a in snapshot["attempts"] for p in a["payment_ids"] if a["state"] != "TRANSPORT_FAILED"}
    for attempt in snapshot["attempts"]:
        if attempt["state"] == "SENT":
            final = dict(attempt, state="UNKNOWN", reason_code=reason, ended_at=now())
            await business.finish_attempt(run_id, attempt["attempt_id"], final)
    # Each update is a P06 PENDING CAS, so a confirmed acceptance cannot be overwritten.
    for item in (await repository.snapshot(run_id))["items"]:
        if item["state"] == "PENDING":
            outcome = dict(item, state="UNKNOWN" if item["payment_id"] in sent else "NOT_SENT", reason_code=reason)
            try:
                await business.record_outcome(run_id, outcome)
            except ContractError as error:
                if error.code != "CONTENT_CONFLICT":
                    raise


async def finish(lease: SingleWorkerLease, run_id: str, state: str, timings: dict, curve: list, build_ids: list, error: dict | None = None) -> dict:
    snapshot = await repository.snapshot(run_id)
    accepted = sum(item["state"] == "ACCEPTED" for item in snapshot["items"])
    if accepted and (not curve or curve[-1]["unique_accepted"] != accepted):
        if timings["batch_elapsed_ms"] is None:
            raise ContractError("RESULT_INCOMPLETE", "Accepted recovery requires a real persisted batch timer")
        # One newly observed bank snapshot closes the curve; no interpolation.
        curve = [*curve, dict(elapsed_ms=timings["batch_elapsed_ms"], unique_accepted=accepted)]
    lock = Path(__file__).resolve().parents[2] / ".plan/environment.lock.json"
    result = assemble_result(snapshot, state, timings=timings, curve=curve, environment_digest=hashlib.sha256(lock.read_bytes()).hexdigest(), build_ids=build_ids, error=error)
    publish_result(run_id, result)
    await repository.save_terminal(lease, run_id, result)
    return result


async def recover(lease: SingleWorkerLease) -> None:
    run_ids = []
    if lease.previous is not None:
        run_ids.append(lease.previous["run_id"])
    active = await RunMetadata.filter(state__in=["PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"]).all()
    run_ids.extend(str(row.run_id) for row in active if str(row.run_id) not in run_ids)
    for run_id in run_ids:
        current = await repository.snapshot(run_id)
        if current["state"] in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}:
            continue
        await close_pending(run_id, "RECOVERY_REQUIRED")
        timings = missing_timings()
        curve = []
        timer = files.run_directory(run_id) / "batch-clock.json"
        if timer.exists():
            from tools.contracts.canonical_encoding import load_json

            clock = load_json(files.read(timer, 4096))
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            if clock.get("run_id") != run_id or type(clock.get("started_monotonic_ns")) is not int:
                raise ContractError("CONTENT_CONFLICT", "Persisted batch timer is invalid")
            if clock.get("boot_id") == boot and 0 <= clock["started_monotonic_ns"] <= time.monotonic_ns():
                timings["batch_elapsed_ms"] = (time.monotonic_ns() - clock["started_monotonic_ns"]) / 1e6
                timings["reason_codes"]["batch_elapsed_ms"] = None
                # The original start and present bank snapshot are both real;
                # recovery time includes downtime and is explicit in the error.
        try:
            await finish(
                lease,
                run_id,
                "RECOVERY_REQUIRED",
                timings,
                curve,
                [],
                ContractError("RECOVERY_REQUIRED", "Previous worker exited; bank outcomes retained without automatic resend; recovered elapsed time includes downtime").as_dict(),
            )
        except ContractError as error:
            if error.code != "RESULT_INCOMPLETE":
                raise
            # A host reboot invalidates the old monotonic clock. Preserve the
            # bank partition and stop replay without inventing curve/timing.
            await repository.set_state(run_id, "RECOVERY_REQUIRED")
            await repository.append_event(run_id, repository.event("ERROR", state="RECOVERY_REQUIRED", reason_code="RESULT_INCOMPLETE"))
    if lease.previous is not None:
        lease.clear()
