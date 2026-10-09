"""Retain exact generated P10 configurations while both profiles are stopped."""
from pathlib import Path
import hashlib
import json
import os
from uuid import uuid4

from deploy.phase1 import assets, lifecycle as life, manager
from profiles.tls import gateway


claim = json.loads((gateway.ROOT / ".plan/claims/P10.lock/owner.json").read_text())
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P10"
assert not manager.MARKER.exists() and not manager.SOCKET.exists()
life._assert_port_free(19528)
life._assert_port_free(20999)
configs = []
for profile in ("main", "clean"):
    config = assets.instance_config(profile)
    assert not (config.application_root / "process.json").exists()
    assert not (config.runs_root / "active-worker.json").exists()
    for name in ("static-ui.owner.json", "serial-worker.owner.json", "p07-api.owner.json"):
        assert not (config.service_root / name).exists()
    raw = life._private_file(config.nginx_conf, maximum=1024 * 1024)
    info = config.nginx_conf.lstat()
    configs.append((profile, config.nginx_conf, raw, info))
history = gateway.RUNTIME / "p10-config-history"
life._private_tree(history, boundary=gateway.RUNTIME)
directory = history / uuid4().hex
life._private_tree(directory, boundary=history)
rows = []
for profile, path, raw, info in configs:
    current = path.lstat()
    assert (current.st_dev, current.st_ino, current.st_size) == (info.st_dev, info.st_ino, len(raw))
    assert life._private_file(path, maximum=1024 * 1024) == raw
    target = directory / (profile + ".conf")
    assert not target.exists() and target.parent.resolve() == directory.resolve()
    os.rename(path, target)
    assert life._private_file(target, maximum=1024 * 1024) == raw
    rows.append({"profile": profile, "sha256": hashlib.sha256(raw).hexdigest(), "retained_path": target.relative_to(gateway.RUNTIME).as_posix()})
record = {"status": "EXACT_OWNED_RENDERED_CONFIGS_RETAINED", "profiles_stopped": True, "files": rows}
(gateway.ROOT / ".plan/changes/P10-retired-rendered-configs.json").write_text(json.dumps(record, indent=2) + "\n")
print(json.dumps(record))
