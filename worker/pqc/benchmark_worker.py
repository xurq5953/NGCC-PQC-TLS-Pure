"""One existing worker lease; one group; sequential full-chain repeats."""

from __future__ import annotations

import argparse
import asyncio
import signal
import threading

from benchmark.engine import execute_group
from benchmark.results import summarize
from benchmark.store import Store
from benchmark.types import TERMINAL
from tools.contracts.errors import ContractError
from worker.pqc.lease import SingleWorkerLease


def interrupt_group(store: Store, group_id: str) -> None:
    root = store.group_path(group_id)
    status = store.read_json(root / "status.json")
    samples = store.samples(group_id)
    current = status.get("current")
    if current and not any(row["request_id"] == current["request_id"] for row in samples):
        sample = store.read_json(root / "current-sample.json")
        if sample["group_id"] != group_id or any(sample[key] != current[key] for key in ("case_id", "repeat_index", "request_id")):
            raise ContractError("RECOVERY_REQUIRED", "Interrupted repeat identity differs from its saved start")
        if sample.get("sampling_policy") == "planned_cycles":
            from benchmark.cycles import interrupted_cycle

            sample = interrupted_cycle(store, group_id, sample)
        else:
            sample.update(
                status="failed",
                error={"error_code": "RECOVERY_REQUIRED", "message": "Worker interrupted after this repeat started; timing and confirmation are unavailable", "field": None},
                online_elapsed_reason="INTERRUPTED",
            )
        store.append_sample(group_id, sample)
        samples.append(sample)
    store.update_status(
        group_id, status="interrupted", error={"error_code": "RECOVERY_REQUIRED", "message": "Previous worker exited; no automatic resend", "field": None}, current=None, started_repeats=len(samples)
    )
    config = store.read_json(root / "config.json")
    store.write_json(root / "summary.json", summarize(config, samples))


def recover(store: Store, lease: SingleWorkerLease) -> None:
    if lease.previous is not None:
        if lease.previous.get("kind") != "benchmark":
            raise ContractError("RECOVERY_REQUIRED", "A legacy execution requires its original safe recovery before the benchmark worker may start")
        group_id = lease.previous["run_id"]
        status = store.read_json(store.group_path(group_id) / "status.json")
        if status["status"] not in TERMINAL:
            interrupt_group(store, group_id)
        lease.clear()
    parent = store.path("groups")
    if parent.exists():
        for path in parent.iterdir():
            status_path = path / "status.json"
            if status_path.exists() and store.read_json(status_path)["status"] == "running":
                interrupt_group(store, path.name)


async def run(*, once: bool = False, stop: threading.Event | None = None) -> list[str]:
    stop = stop or threading.Event()
    store = Store()
    completed = []
    with SingleWorkerLease() as lease:
        recover(store, lease)
        # A stale file is rejected by comparing the complete process identity.
        store.write_json(store.path("worker-ready.json"), {"worker": lease.owner})
        while not stop.is_set():
            path = store.path("active.json")
            if path.exists():
                group_id = store.read_json(path)["group_id"]
                status = store.read_json(store.group_path(group_id) / "status.json")
                if status["status"] == "queued":
                    lease.begin(group_id, kind="benchmark")
                    await asyncio.to_thread(execute_group, group_id, stop.is_set, store=store, process_observer=lease.observe, managed_gateway=True)
                    lease.clear()
                    completed.append(group_id)
                    if once:
                        break
                    continue
            if once:
                break
            await asyncio.sleep(0.2)
        if stop.is_set():
            path = store.path("active.json")
            if path.exists():
                group_id = store.read_json(path)["group_id"]
                status = store.read_json(store.group_path(group_id) / "status.json")
                if status["status"] == "queued":
                    store.update_status(group_id, status="cancelled", cancel_requested=True)
    return completed


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    asyncio.run(run(once=args.once, stop=stop))
