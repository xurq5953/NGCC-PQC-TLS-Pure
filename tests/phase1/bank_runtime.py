"""Fixed P09 ASGI wrapper using the reviewed owned-bank lifecycle."""

from __future__ import annotations

import argparse
import json

from tests.runs import bank_fault_runtime as lifecycle


def start() -> dict:
    original = lifecycle._argv
    argv = original()
    if argv[-1] != "tests.runs.bank_fault_entrypoint:app":
        raise RuntimeError("P09 lifecycle base entrypoint changed")
    argv[-1] = "tests.phase1.fixtures_b:app"
    lifecycle._argv = lambda: list(argv)
    try:
        return lifecycle.start()
    finally:
        lifecycle._argv = original


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "restore", "status"))
    args = parser.parse_args()
    print(json.dumps({"start": start, "restore": lifecycle.restore, "status": lifecycle.status}[args.action]()))


if __name__ == "__main__":
    main()
