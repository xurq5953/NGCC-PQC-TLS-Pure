"""Fixed test-only worker that stops before recording a prepared child as started."""

from __future__ import annotations

import asyncio
import os
import signal
import sys

from worker.pqc.engine import run
from worker.pqc.lease import SingleWorkerLease

_reached_window = False
_original_observe = SingleWorkerLease.observe


def _stop_before_started(self: SingleWorkerLease, event: dict) -> None:
    global _reached_window
    if event.get("phase") == "started" and not _reached_window:
        _reached_window = True
        os.kill(os.getpid(), signal.SIGSTOP)
    _original_observe(self, event)


async def _run_once() -> None:
    await run(once=True)


def main() -> int:
    if len(sys.argv) != 1:
        return 2
    SingleWorkerLease.observe = _stop_before_started
    asyncio.run(_run_once())
    return 0 if _reached_window else 3


if __name__ == "__main__":
    raise SystemExit(main())
