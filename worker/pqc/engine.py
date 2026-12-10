"""Entry point for the managed TLS benchmark worker."""

from __future__ import annotations

from worker.pqc.benchmark_worker import main, run

__all__ = ["main", "run"]

if __name__ == "__main__":
    main()
