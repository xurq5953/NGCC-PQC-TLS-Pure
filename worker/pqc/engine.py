"""One real sign_batch, sequential OQS curl packets, immutable results."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import signal
import threading
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from worker.pqc.runtime import configure

configure()

from tortoise import Tortoise  # noqa: E402

from app.business.pqc.business import repository as business  # noqa: E402
from app.business.pqc.domain.models import RunMetadata  # noqa: E402
from app.business.pqc.orchestration import repository, service  # noqa: E402
from app.business.pqc.orchestration import runtime_files as files  # noqa: E402
from app.business.pqc.orchestration.artifacts import assemble_result, publish_result  # noqa: E402
from app.business.pqc.orchestration.observations import compute_sign_timings, observe_packet  # noqa: E402
from app.business.pqc.transport.client import run_packet  # noqa: E402
from app.utils import APP_SETTINGS  # noqa: E402
from tools.contracts.canonical_encoding import CONTEXT_FIELDS, encode_payload  # noqa: E402
from tools.contracts.errors import ContractError  # noqa: E402
from tools.contracts.validate import validate  # noqa: E402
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


async def finish(lease, run_id, state, timings, curve, build_ids, error=None):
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


async def recover(lease) -> None:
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


async def execute(lease, run_id: str, stop: threading.Event) -> dict:
    lease.begin(run_id)
    root = files.run_directory(run_id)
    run_started = time.monotonic()
    start = None
    curve = []
    timings = missing_timings()
    build_ids = []
    sign_result = None
    cancel_signal = threading.Event()
    monitor_errors = []

    async def monitor_cancellation():
        try:
            while True:
                if await repository.cancellation_requested(run_id):
                    cancel_signal.set()
                    return
                await asyncio.sleep(0.1)
        except Exception:
            monitor_errors.append(ContractError("DB_UNAVAILABLE", "Durable cancellation observation failed"))

    def cancelled():
        if monitor_errors:
            raise monitor_errors[0]
        if stop.is_set() or cancel_signal.is_set() or files.cancelled(run_id):
            return True
        if time.monotonic() - run_started > 600:
            raise ContractError("TLS_TRANSPORT_ERROR", "Run exceeded the frozen 600-second deadline")
        return False

    def elapsed():
        return None if start is None else (time.monotonic_ns() - start) / 1e6

    monitor = asyncio.create_task(monitor_cancellation())
    try:
        if cancelled():
            raise ContractError("CANCELLED", "Run cancelled before preparation")
        await repository.set_state(run_id, "PREPARING")
        prepared = await service.prepare(run_id, cancellation_check=cancelled, process_observer=lease.observe)
        config = (await repository.snapshot(run_id))["config"]
        context, records, payloads = prepared["context"], prepared["records"], prepared["payloads"]
        build_ids = [prepared["capability"]["build_id"], config["tls_profile"]["source_build_evidence"]["build_id"]]
        if cancelled():
            raise ContractError("CANCELLED", "Run cancelled before signing")
        await repository.set_state(run_id, "RUNNING")
        # Preparation and keygen excluded. All signing, per-packet process
        # launch, protocol and response persistence overhead included.
        start = time.monotonic_ns()
        files.write_once(root / "batch-clock.json", files.json_bytes(dict(run_id=run_id, started_monotonic_ns=start, boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip())))
        inputs = {"private-key": files.read(root / "secrets/private-key", 64 * 1024 * 1024), "private-key.meta": files.read(root / "secrets/private-key.meta", 4096)}
        messages = [f"message-{i}" for i in range(len(payloads))]
        signatures = [f"signature-{i}" for i in range(len(payloads))]
        inputs.update(zip(messages, payloads))

        def sign_batch():
            try:
                with prepared["native_runner"].execute(
                    config["algorithm"], "sign_batch", key_ref="private-key", message_refs=messages, output_refs=signatures, inputs=inputs, cancellation_check=cancelled, process_observer=lease.observe
                ) as signed:
                    return [signed.read(ref) for ref in signatures], deepcopy(signed.result)
            finally:
                inputs.clear()

        signature_bytes, sign_result = await asyncio.to_thread(sign_batch)
        files.write_once(root / "sign.json", files.json_bytes(sign_result))
        sign_times = compute_sign_timings(sign_result)
        timings["sign_compute_ns"] = sign_times["sign_compute_ns"]
        native_wall = sign_times["native_wall_ms"]
        verify_times = []
        verify_walls = []
        tls_times = []
        policy = files.policy(run_id)
        if policy["fault_plan"] == service.FAULT:
            changed = dict(records[0], amount_fen=records[0]["amount_fen"] + 1)
            payloads[0] = encode_payload({k: context[k] for k in CONTEXT_FIELDS}, changed)
        for offset in range(0, len(records), config["packet_size"]):
            if cancelled():
                raise ContractError("CANCELLED", "Run cancelled before the next packet")
            batch = records[offset : offset + config["packet_size"]]
            packet = dict(
                run_id=run_id,
                packet_id=str(uuid4()),
                request_id=str(uuid4()),
                records=[
                    dict(payment_id=r["payment_id"], payload_b64=base64.b64encode(payloads[i]).decode("ascii"), signature_b64=base64.b64encode(signature_bytes[i]).decode("ascii"))
                    for i, r in enumerate(batch, start=offset)
                ],
            )
            validate("payment_packet", packet, manifest=prepared["manifest"])
            path = root / ("packet-" + packet["packet_id"] + ".json")
            files.write_once(path, files.json_bytes(packet))
            attempt = dict(
                attempt_id=str(uuid4()),
                run_id=run_id,
                packet_id=packet["packet_id"],
                request_id=packet["request_id"],
                state="SENT",
                duplicate=False,
                payment_ids=[r["payment_id"] for r in batch],
                started_at=now(),
                ended_at=None,
                reason_code=None,
                http_status=None,
            )
            await business.record_attempt(run_id, attempt)
            await repository.append_event(run_id, repository.event("PACKET_SENT", state="RUNNING", elapsed_ms=elapsed(), packet_id=packet["packet_id"]))
            call = await asyncio.to_thread(
                run_packet,
                config["tls_profile_id"],
                path,
                context,
                operation="packets",
                cancellation_check=cancelled,
                process_observer=lease.observe,
                fixed_demo_fault=policy["fault_plan"] == service.FAULT and offset == 0,
                expected_profile=config["tls_profile"],
            )
            observed = observe_packet(run_id, call)
            for key, target in (("verify_compute_ns", verify_times), ("verify_native_wall_ms", verify_walls), ("tls_phase_observed_ms", tls_times)):
                target.append(observed.get(key))
            response = plain(call.verification_result)
            final = dict(
                attempt,
                state=call.outcome,
                ended_at=now(),
                http_status=call.http_status,
                reason_code=None if call.outcome == "CONFIRMED" and call.error is None else (call.error or {"error_code": "TLS_TRANSPORT_ERROR"})["error_code"],
                duplicate=call.outcome == "CONFIRMED" and response is not None and response.get("duplicate_count", 0) > 0,
            )
            await business.finish_attempt(run_id, attempt["attempt_id"], final)
            # A confirmed HTTP error is not a per-payment rejection. The bank
            # may have committed a prefix before failing; close_pending will
            # preserve those decisions and mark only undecided sent items UNKNOWN.
            await repository.append_event(run_id, repository.event("ATTEMPT_RESULT", state="RUNNING", elapsed_ms=elapsed(), packet_id=packet["packet_id"], reason_code=final["reason_code"]))
            actual = await repository.snapshot(run_id)
            accepted = sum(i["state"] == "ACCEPTED" for i in actual["items"])
            if accepted and (not curve or curve[-1]["unique_accepted"] != accepted):
                curve.append(dict(elapsed_ms=elapsed(), unique_accepted=accepted))
            if response is not None:
                for item in response["items"]:
                    await repository.append_event(
                        run_id, repository.event("ITEM_RESULT", state="RUNNING", elapsed_ms=elapsed(), packet_id=packet["packet_id"], payment_id=item["payment_id"], item_result=item)
                    )
            if call.outcome != "CONFIRMED" or call.http_status != 200 or response is None:
                raise ContractError(
                    "CANCELLED" if cancelled() else (call.error or {"error_code": "TLS_TRANSPORT_ERROR"})["error_code"],
                    "Packet lacks a confirmed successful bank response; saved outcomes will be queried without resending",
                )
        timings.update(
            verify_compute_ns=None if any(t is None for t in verify_times) else sum(verify_times),
            tls_phase_observed_ms=None if any(t is None for t in tls_times) else sum(tls_times),
            native_wall_ms=None if native_wall is None or any(t is None for t in verify_walls) else native_wall + sum(verify_walls),
            batch_elapsed_ms=elapsed(),
        )
        timings["reason_codes"] = {n: "NOT_MEASURED" if timings[n] is None else None for n in _NAMES}
        if cancelled():
            raise ContractError("CANCELLED", "Run cancelled before finalization")
        await repository.set_state(run_id, "FINALIZING")
        actual = await repository.snapshot(run_id)
        state = "COMPLETED_WITH_REJECTIONS" if any(i["state"] == "REJECTED" for i in actual["items"]) else "COMPLETED"
        result = await finish(lease, run_id, state, timings, curve, build_ids)
        lease.clear()
        return result
    except Exception as error:
        current = await repository.snapshot(run_id)
        if current["state"] in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}:
            # A cleanup failure cannot rewrite an already committed result.
            # Keep the protected lease record for the next recovery audit.
            raise
        reason = error.code if isinstance(error, ContractError) else "INTERNAL_ERROR"
        await close_pending(run_id, reason)
        if start is not None:
            timings["batch_elapsed_ms"] = elapsed()
        timings["reason_codes"] = {n: "NOT_MEASURED" if timings[n] is None else None for n in _NAMES}
        state = "CANCELLED" if reason == "CANCELLED" else "RECOVERY_REQUIRED" if reason == "RECOVERY_REQUIRED" else "FAILED"
        result = await finish(lease, run_id, state, timings, curve, build_ids, ContractError(reason, "Controlled Run ended before all responses were confirmed").as_dict())
        lease.clear()
        return result
    finally:
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass


async def run(*, once: bool = False, stop: threading.Event | None = None) -> list[str]:
    stop = stop or threading.Event()
    completed = []
    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
    try:
        with SingleWorkerLease() as lease:
            await recover(lease)
            from app.business.pqc.experiments import scheduler

            while not stop.is_set():
                await scheduler.tick(lease)
                run_id = await repository.claim_next(lease)
                if run_id is None and await scheduler.materialize_next(lease):
                    await scheduler.tick(lease)
                    run_id = await repository.claim_next(lease)
                if run_id is None:
                    if once:
                        break
                    await asyncio.sleep(0.2)
                    continue
                await execute(lease, run_id, stop)
                completed.append(run_id)
                if once:
                    break
            if stop.is_set():
                await scheduler.cancel_all_pending()
                await scheduler.tick(lease)
    finally:
        await Tortoise.close_connections()
    return completed


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        print(json.dumps({"processed_run_ids": asyncio.run(run(once=args.once, stop=stop))}))
    except ContractError as error:
        print(json.dumps(error.as_dict()))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
