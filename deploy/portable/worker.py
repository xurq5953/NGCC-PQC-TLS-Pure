"""Run the existing serial worker without invoking the historical WSL manager."""

import sys

from .runtime import configure

configure()

from worker.pqc.benchmark_worker import main  # noqa: E402

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--serve"]
    main()
