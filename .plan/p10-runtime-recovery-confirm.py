"""Bounded live-service and archive verification; no experiments or business reads."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path

from deploy.phase1 import assets, lifecycle as life, manager
from profiles.tls import gateway

inspection_spec = importlib.util.spec_from_file_location("p10_recovery_inspection", gateway.ROOT / ".plan/p10-dead-state-inspect.py")
assert inspection_spec is not None and inspection_spec.loader is not None
inspection_module = importlib.util.module_from_spec(inspection_spec)
inspection_spec.loader.exec_module(inspection_module)
metadata = inspection_module.metadata

assert os.getuid() == os.geteuid() == 1000 and Path.cwd() == gateway.ROOT
proof_root = gateway.ROOT / ".plan/changes"
before = json.loads((proof_root / "P10-runtime-recovery-20261009-inspect.json").read_bytes())
retired = json.loads((proof_root / "P10-runtime-recovery-20261009-retired.json").read_bytes())
assert retired["status"] == "EXACT_DEAD_OWNER_RECORDS_RETAINED"
assert retired["retained"] == [item["path"] for item in before["records"]]
archive = gateway.RUNTIME / retired["archive_relative_to_runtime"]
assert archive.resolve() == archive and archive.is_relative_to(gateway.RUNTIME / "p10-recovery-private")
for item in before["records"]:
    target = archive / item["path"]
    assert metadata(target) == {key: item[key] for key in ("device", "inode", "size", "mode", "uid", "mtime_ns")}
    if "sha256" in item:
        assert hashlib.sha256(life._private_file(target)).hexdigest() == item["sha256"]
for item in before["locks"]:
    assert metadata(gateway.RUNTIME / item["path"]) == {key: item[key] for key in ("device", "inode", "size", "mode", "uid", "mtime_ns")}

manifest = assets._read_manifest()
lock = json.loads((gateway.ROOT / ".plan/environment.lock.json").read_bytes())
nginx = gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx"
config = life.InstanceConfig(
    repo_root=gateway.ROOT, data_root=gateway.RUNTIME.parent, runtime_root=gateway.RUNTIME,
    profile="main", instance_root=gateway.RUNTIME / "p10-main",
    dist_sha256=manifest["dist_sha256"], iconify_collections=assets.ICONS,
    nginx_binary=nginx, nginx_sha256=lock["native_artifact_sha256"][str(nginx)],
    python_binary=gateway.RUNTIME.parent / "framework/venv/bin/python",
)
state = manager.request("status")
assert state["status"] == "running" and state["profile_id"] == "main"
assert state["api"] == state["tls"] == "running"
api = manager.Api().status(config)
tls = life.require_owned_tls_ports(manager.Gateway(), config)
assert api["status"] == tls["status"] == "running" and set(tls["ports"]) == {20443, 21443}
identities = {"api": api["identity"]["pid"], "tls": tls["identity"]["pid"]}
for role in ("serial-worker", "static-ui"):
    _record, identity = life._verify_owned(config, role)
    identities[role] = identity.pid

http_checks = []
for port, path in ((20999, "/health"), (19528, "/login")):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(256 * 1024 + 1)
        assert response.status == 200 and len(body) <= 256 * 1024
        if port == 20999:
            assert json.loads(body) == {"status": "ok"}
        else:
            assert b'id="app"' in body
        http_checks.append(dict(port=port, path=path, status=200, expected_content=True))
    finally:
        connection.close()

proof = dict(
    schema="P10_RUNTIME_RECOVERY_1", verified_at_utc=datetime.now(timezone.utc).isoformat(),
    status="RECOVERED", profile_id="main", project_id=life.PROJECT_ID,
    inspect=".plan/changes/P10-runtime-recovery-20261009-inspect.json",
    archive_report=".plan/changes/P10-runtime-recovery-20261009-retired.json",
    retained_records_verified=len(before["records"]), original_lock_inodes_preserved=len(before["locks"]),
    framework_start=dict(exit_code=0, existing_database_initialization_skipped=True),
    provision_main=dict(exit_code=0, status="already_provisioned", actor_created=False),
    start_demo=dict(exit_code=0, status="running"), manager_state=state,
    live_owned_services=identities, owned_tls_ports=sorted(tls["ports"]), http_checks=http_checks,
    production_source_modified=False, business_data_read=False, new_experiments_created=False,
    full_acceptance_suite_rerun=False, recovery_signalled_processes=False,
)
destination = proof_root / "P10-runtime-recovery-20261009-completed.json"
with destination.open("x", encoding="utf-8") as output:
    output.write(json.dumps(proof, indent=2) + "\n")
print(json.dumps(proof))
