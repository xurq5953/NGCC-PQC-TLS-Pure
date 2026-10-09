"""Retain only root-generated P10 manifests before an explicit rebuild."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
PROJECT = "75254d37-4d73-4381-a770-e906c23fa76c"
RECORD = ROOT / ".plan/changes/P10-last-generated-manifests.json"
NAMES = ("source-files.json", "runtime-files.json")


def current() -> dict[str, dict]:
    owner = json.loads((ROOT / ".plan/claims/P10.lock/owner.json").read_text(encoding="utf-8"))
    assert owner["agent_session"] == OWNER and owner["plan_id"] == "P10"
    output = {}
    for name in NAMES:
        path = ROOT / "deploy/phase1" / name
        assert path.is_file() and not path.is_symlink() and path.resolve() == path
        raw = path.read_bytes()
        parsed = json.loads(raw)
        assert parsed["project_id"] == PROJECT and parsed["schema_version"] == "1.0.0"
        stat = path.stat()
        output[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "size": stat.st_size, "device": stat.st_dev, "inode": stat.st_ino}
    return output


def main() -> None:
    assert sys.argv[1:] in (["record"], ["retire"])
    actual = current()
    if sys.argv[1] == "record":
        RECORD.write_text(json.dumps({"owner": OWNER, "files": actual}, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "ROOT_GENERATED_MANIFEST_IDENTITIES_RECORDED", "files": actual}))
        return
    expected = json.loads(RECORD.read_text(encoding="utf-8"))
    assert expected["owner"] == OWNER and expected["files"] == actual
    parent = ROOT / ".plan/prep/p10-manifests-superseded"
    parent.mkdir(exist_ok=True)
    assert not parent.is_symlink() and parent.resolve().is_relative_to(ROOT)
    target = parent / uuid4().hex
    target.mkdir()
    assert target.resolve().is_relative_to(parent.resolve())
    assert current() == actual
    for name in NAMES:
        (ROOT / "deploy/phase1" / name).rename(target / name)
    (target / "identity.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "EXACT_OWNED_MANIFESTS_RETAINED", "directory": target.relative_to(ROOT).as_posix()}))


if __name__ == "__main__":
    main()
