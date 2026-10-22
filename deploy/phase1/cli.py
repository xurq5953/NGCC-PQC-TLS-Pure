"""Fixed release operations; dependencies are already prepared locally."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=(
            "rebuild-benchmark-assets",
            "refresh-benchmark-assets",
            "refresh-assets",
            "prepare-assets",
            "prepare-package",
            "provision-main",
            "provision-clean",
            "start-demo",
            "stop-demo",
            "health-check",
            "status",
            "reset-demo",
        ),
    )
    parser.add_argument("--yes-test-data", action="store_true")
    args = parser.parse_args()
    if args.yes_test_data != (args.action == "reset-demo"):
        parser.error("Only reset-demo requires --yes-test-data")
    from . import assets, manager

    if args.action in {"refresh-benchmark-assets", "rebuild-benchmark-assets"}:
        result = assets.refresh("benchmark-1", force=args.action == "rebuild-benchmark-assets")
        print(json.dumps({"status": result["status"], "release_id": "benchmark-1", "reused": result["reused"], "dist_sha256": result["manifest"]["dist_sha256"]}))
    elif args.action in {"prepare-assets", "refresh-assets"}:
        result = assets.refresh() if args.action == "refresh-assets" else assets.prepare()
        print(json.dumps({"status": result["status"], "reused": result["reused"], "dist_sha256": result["manifest"]["dist_sha256"]}))
    elif args.action == "prepare-package":
        from . import package_material

        print(json.dumps(package_material.materialize(), sort_keys=True))
    elif args.action in {"provision-main", "provision-clean"}:
        manager.serve("main" if args.action == "provision-main" else "clean", provision_only=True)
    elif args.action == "start-demo":
        print(json.dumps(manager.start("main")))
    else:
        print(json.dumps(manager.request(args.action, yes_test_data=args.yes_test_data)))


if __name__ == "__main__":
    main()
