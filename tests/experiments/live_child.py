"""Actual terminal persistence followed by a controlled worker process exit."""

from __future__ import annotations

import asyncio
import os

from worker.pqc import engine
from worker.pqc.lease import SingleWorkerLease


def crash_after_terminal(self) -> None:
    # The ordinary engine calls clear only after committing its terminal result.
    # No native output, bank record, timing or outcome is synthesized here.
    if self.record is not None:
        os._exit(77)
    raise RuntimeError("Terminal crash stimulus reached an unexpected recovery")


if __name__ == "__main__":
    SingleWorkerLease.clear = crash_after_terminal
    asyncio.run(engine.run(once=True))
