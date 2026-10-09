"""Create/check the versioned contract digest, separate from runtime reports."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "contracts/v1"
LOCK = DIRECTORY / "contract.lock.json"


def expected():
    files = []
    for path in sorted(DIRECTORY.rglob("*"), key=lambda item: item.relative_to(ROOT).as_posix()):
        if path == LOCK or "__pycache__" in path.parts or not path.is_file():
            continue
        if path.is_symlink():
            raise ValueError("contract source must not be a symlink")
        files.append({"path": path.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    required = {"schema.json", "errors.json", "control-api-map.json", "generated/models.py", "generated/contracts.ts"}
    actual = {path.relative_to(DIRECTORY).as_posix() for path in DIRECTORY.rglob("*") if path.is_file()}
    if not required <= actual:
        raise ValueError("cannot freeze incomplete contract outputs")
    digest = hashlib.sha256(json.dumps(files, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return {"schema_version": "1.0.0", "status": "FROZEN", "files": files, "contract_sha256": digest,
            "runtime_capabilities_included": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = (json.dumps(expected(), indent=2) + "\n").encode()
    if args.check:
        if LOCK.read_bytes() != content:
            raise ValueError("frozen contract digest differs; explicit version review is required")
    else:
        LOCK.write_bytes(content)
    print("contract digest verified" if args.check else "contract 1.0.0 digest frozen")


if __name__ == "__main__":
    main()
