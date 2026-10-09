"""Fixed ``--serve`` bootstrap for future ``python -B -m deploy.phase1.worker``."""

from __future__ import annotations

import sys

from .config import configure


def main() -> None:
    configure()
    if sys.argv[1:] not in ([], ["--serve"]):
        raise SystemExit("P10 worker accepts no mode override; it always runs the frozen continuous worker")

    # Import only after runtime.bank.APPLICATION, its profile Redis URL, app
    # settings, and runtime_files.RUNS have been bound by configure().
    from worker.pqc import engine

    original_argv = sys.argv[:]
    try:
        sys.argv[:] = [sys.argv[0], "--serve"]
        engine.main()
    finally:
        sys.argv[:] = original_argv


if __name__ == "__main__":
    main()

