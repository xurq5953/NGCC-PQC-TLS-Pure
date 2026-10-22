"""NGCC source collection, private TLS build, and evidence entry point."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from .registry import PILOT, ROOT, algorithms, digest


def fetch() -> None:
    """Redownload absent archives from the exact reviewed official URLs."""
    for row in algorithms():
        target = PILOT / row["archive"]
        expected = row["archive_sha256"]
        if target.exists():
            if digest(target) != expected:
                raise RuntimeError(f"Refusing changed archive: {target.name}")
            continue
        if not row["source_url"].startswith("https://www.niccs.org.cn/niccs/"):
            raise RuntimeError("Source is not the reviewed official host")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".part")
        subprocess.run(["curl", "--fail", "--location", "--retry", "2", "--max-time", "600", row["source_url"], "--output", str(temporary)], check=True)
        if digest(temporary) != expected:
            raise RuntimeError(f"Official archive changed: {target.name}")
        temporary.replace(target)


def adapters() -> None:
    recipes = dict.fromkeys(row["build_recipe"] for row in algorithms() if row.get("primitive_status") == "pass")
    for recipe in recipes:
        path = (PILOT / recipe).resolve()
        if not path.is_relative_to(PILOT / "adapters"):
            raise RuntimeError("Adapter recipe outside the reviewed directory")
        subprocess.run([sys.executable, str(path)], cwd=ROOT, check=True, timeout=600)


def collect() -> dict:
    from .catalog_registry import collect as collect_catalogue

    return collect_catalogue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "status", "fetch", "adapters", "build", "provider", "native", "native-test", "test", "all"), default="status", nargs="?")
    args = parser.parse_args()
    if args.action in {"fetch", "all"}:
        fetch()
    if args.action in {"adapters", "all"}:
        adapters()
    if args.action in {"collect", "adapters", "all"}:
        collect()
    if args.action in {"build", "all"}:
        from .build import build

        build()
    if args.action in {"native", "all"}:
        from .build_native import build as build_native

        build_native()
    if args.action == "provider":
        from .build import finish_provider

        finish_provider()
    if args.action in {"native-test", "all"}:
        from .runner import test as native_test

        native_test()
    if args.action in {"test", "all"}:
        from .test_tls import test

        test()
    print(json.dumps([{key: row.get(key) for key in ("id", "family", "primitive_status", "tls_eligible", "blocked_reason")} for row in algorithms()], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
