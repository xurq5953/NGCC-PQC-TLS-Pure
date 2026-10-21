"""The managed worker dispatches only the bench-1 full-chain engine."""

from __future__ import annotations

from worker.pqc.benchmark_worker import main, run

__all__ = ["main", "run"]

if __name__ == "__main__":
    main()
