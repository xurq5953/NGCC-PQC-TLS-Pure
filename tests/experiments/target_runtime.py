"""Explicit approved target operations. Never reset, downgrade or overwrite a backup."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / ".plan/changes/experiment-settings-01-target.json"


def private_path(path: Path, *, directory: bool = False) -> None:
    info = path.stat(follow_symlinks=False)
    if path.is_symlink() or path.resolve() != path or info.st_uid != os.getuid() or info.st_nlink != 1 and not directory:
        raise RuntimeError("Target path is not canonical and owned")
    if stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600):
        raise RuntimeError("Target path has unexpected permissions")


def paths() -> tuple[Path, Path]:
    binding = json.loads((ROOT / ".plan/repo_binding.local.json").read_text())
    lock = json.loads((ROOT / ".plan/environment.lock.json").read_text())
    if binding["runtime_data_root"] != lock["runtime_data_root"] or binding["runtime_repo_root"] != str(ROOT):
        raise RuntimeError("Target runtime binding mismatch")
    base = Path(binding["runtime_data_root"])
    private_path(base, directory=True)
    application = base / "tls-payments/application"
    private_path(application, directory=True)
    database = application / "application.sqlite3"
    private_path(database)
    return base, database


def save(value: dict) -> None:
    RECORD.write_text(json.dumps(value, indent=2) + "\n")


def backup() -> dict:
    base, database = paths()
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 20999)) == 0:
            raise RuntimeError("Stop the bound API before this reviewed target migration")
    root = base / "experiment-settings-backups"
    root.mkdir(mode=0o700, exist_ok=True)
    private_path(root, directory=True)
    destination = root / ("application-pre-0003-" + uuid4().hex + ".sqlite3")
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as source, sqlite3.connect(destination) as target:
        source.backup(target)
        if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Backup consistency check failed; preserved for inspection")
    private_path(destination)
    value = dict(
        plan_id="EXPERIMENT-SETTINGS-01",
        authorized_action="User approved backup, 0003 forward migration and test service startup",
        backed_up_at=datetime.now(timezone.utc).isoformat(),
        target=str(database),
        backup=str(destination),
        backup_sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),
        backup_bytes=destination.stat().st_size,
        backup_quick_check="ok",
        migrated=False,
    )
    save(value)
    return value


def migrate() -> dict:
    _, database = paths()
    value = json.loads(RECORD.read_text())
    destination = Path(value["backup"])
    private_path(destination)
    if value["target"] != str(database) or hashlib.sha256(destination.read_bytes()).hexdigest() != value["backup_sha256"]:
        raise RuntimeError("Verified target backup is required")
    policy = json.loads((database.parent / "p07-policy.json").read_text())
    argv = [str(ROOT / ".runtime/tools/just"), "--justfile", str(ROOT / "worker/pqc/Justfile"), "init"]
    if policy == {"demo_mode": True}:
        argv.append("--demo-mode")
    elif policy != {"demo_mode": False}:
        raise RuntimeError("Existing demonstration policy is invalid")
    subprocess.run(argv, cwd=ROOT, check=True)
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = {row[1] for row in connection.execute("PRAGMA table_info(biz_pqc_dataset)")}
    if not {"biz_pqc_dataset_request", "biz_pqc_experiment_admission", "biz_pqc_experiment_group", "biz_pqc_experiment_case"} <= tables or not {"display_name", "deleted_at"} <= columns:
        raise RuntimeError("Expected additive migration schema is absent")
    value.update(migrated=True, migrated_at=datetime.now(timezone.utc).isoformat(), demo_mode=policy["demo_mode"])
    save(value)
    return value


def start() -> dict:
    value = json.loads(RECORD.read_text())
    if not value["migrated"]:
        raise RuntimeError("Apply and verify the reviewed migration before service startup")
    for justfile, target in (("scripts/bootstrap/framework/Justfile", "redis-start"), ("worker/pqc/Justfile", "bank-start")):
        subprocess.run([str(ROOT / ".runtime/tools/just"), "--justfile", justfile, target], cwd=ROOT, check=True)
    from profiles.tls import gateway

    owner = gateway.RUNTIME / "process.json"
    if owner.exists():
        private_path(owner)
        raw = owner.read_bytes()
        saved = json.loads(raw)
        if not Path("/proc", str(saved["pid"])).exists():
            from native.core.process_control import _live_group

            lock, _, _ = gateway._environment()
            binary = str(gateway._locked_binary("nginx", lock).resolve())
            expected = f"{binary} -p {gateway.RUNTIME}/ -c {gateway.RUNTIME / 'nginx.conf'}"
            if set(saved) != {"pid", "starttime", "pgid", "session", "exe", "command"} or saved["exe"] != binary or saved["command"].strip() != expected:
                raise RuntimeError("Stale TLS owner provenance cannot be established")
            if saved["pgid"] != saved["pid"] or saved["session"] != saved["pid"] or _live_group(saved["pgid"]):
                raise RuntimeError("A previous TLS process group remains active")
            pid_path = gateway.RUNTIME / "nginx.pid"
            private_path(pid_path)
            pid_raw = pid_path.read_bytes()
            if int(pid_raw.strip()) != saved["pid"]:
                raise RuntimeError("Stale TLS PID files disagree")
            for port in (20443, 21443):
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", port))
            for proc in Path("/proc").iterdir():
                if not proc.name.isdecimal():
                    continue
                try:
                    command = (proc / "cmdline").read_bytes()
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    continue
                if os.fsencode(binary) in command and os.fsencode(gateway.RUNTIME / "nginx.conf") in command:
                    raise RuntimeError("An unrecorded TLS process is still present")
            archive = gateway.RUNTIME / ("experiment-stale-tls-" + uuid4().hex)
            archive.mkdir(mode=0o700)
            if owner.read_bytes() != raw or pid_path.read_bytes() != pid_raw or Path("/proc", str(saved["pid"])).exists():
                raise RuntimeError("TLS identity changed during its audit")
            owner.rename(archive / owner.name)
            pid_path.rename(archive / pid_path.name)
            value["stale_tls_audit"] = dict(pid=saved["pid"], process_absent=True, group_absent=True, ports_available=True, archive=str(archive), owner_sha256=hashlib.sha256(raw).hexdigest())
            save(value)
    value.update(tls_status=gateway.start(), started_at=datetime.now(timezone.utc).isoformat())
    save(value)
    return value


def main() -> None:
    action = sys.argv[1]
    print(json.dumps({"backup": backup, "migrate": migrate, "start": start, "restart": restart, "progress": lambda: asyncio.run(progress()), "abort-browser": abort_browser}[action](), sort_keys=True))


def abort_browser() -> dict:
    from tests.runs.fixtures import safe_proc_identity
    from tests.ui.pqc.runtime import NODE, WEB

    expected = b"\0".join(os.fsencode(part) for part in (NODE, WEB / ".pqc-tooling/browser/driver.mjs")) + b"\0"
    matched = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if (proc / "cmdline").read_bytes() != expected or (proc / "cwd").resolve() != WEB:
                continue
            identity = safe_proc_identity(int(proc.name))
            if identity is None or identity["uid"] != os.getuid() or identity["pid"] != identity["pgid"]:
                raise RuntimeError("Browser test identity is not owned")
            matched.append(identity)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    if len(matched) > 1:
        raise RuntimeError("More than one matching browser test; refusing ambiguous cleanup")
    for identity in matched:
        if safe_proc_identity(identity["pid"]) != identity:
            raise RuntimeError("Browser test identity changed")
        os.kill(identity["pid"], signal.SIGTERM)
    return dict(stopped_browser_tests=len(matched), reason="Restart validation against the revised frozen source snapshot; no pass is inferred from this interrupted invocation")


async def progress() -> dict:
    from tests.runs import fixtures
    from tests.ui.pqc.runtime import STAGE

    settings, _, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    try:
        from app.business.pqc.domain.models import Acceptance, AttemptRecord, ExperimentCase, ExperimentGroup, RunMetadata

        actor = json.loads((STAGE / "actor.json").read_text())
        from urllib.error import HTTPError
        from urllib.request import Request

        from app.system.models import User
        from app.system.schemas.login import JWTPayload
        from app.system.security import create_access_token

        user = await User.get(id=actor["user_id"], user_name=actor["user_name"])
        token = fixtures._token_for(user, create_access_token, JWTPayload)
        groups = await ExperimentGroup.filter(owner_id=str(actor["user_id"])).order_by("-created_at").limit(3).values("experiment_id", "cancel_requested_at")
        for group in groups:
            cases = await ExperimentCase.filter(group_id=group["experiment_id"]).limit(201).values("phase", "run_id")
            runs = await RunMetadata.filter(run_id__in=[row["run_id"] for row in cases if row["run_id"]]).limit(200).values("state")
            group["phases"] = dict(Counter(row["phase"] for row in cases))
            group["run_states"] = dict(Counter(row["state"] for row in runs))
            run_ids = [row["run_id"] for row in cases if row["run_id"]]
            group["accepted_count"] = await Acceptance.filter(run_id__in=run_ids, state="ACCEPTED").count()
            group["attempt_count"] = await AttemptRecord.filter(run_id__in=run_ids).count()
            group["experiment_id"] = str(group["experiment_id"])
            group["cancel_requested_at"] = str(group["cancel_requested_at"]) if group["cancel_requested_at"] else None
            group["http"] = []
            for suffix in ("", "/results?page=1&page_size=20"):
                request = Request(fixtures.CONTROL_ORIGIN + "/experiments/" + group["experiment_id"] + suffix, headers={"Authorization": "Bearer " + token})
                try:
                    response = fixtures._OPENER.open(request, timeout=20)
                except HTTPError as error:
                    response = error
                with response:
                    body = json.loads(response.read(2 * 1024 * 1024))
                    group["http"].append(
                        dict(endpoint="results" if suffix else "summary", http_status=response.status, code=body.get("code"), message=body.get("msg"), status=(body.get("data") or {}).get("status"))
                    )
        owned_rows = await RunMetadata.filter(owner_id=str(actor["user_id"])).limit(101).values("run_id")
        return dict(metadata_only=True, owned_run_count_bounded_101=len(owned_rows), groups=groups)
    finally:
        await fixtures.close_live_runtime(tortoise)


def restart() -> dict:
    stop_api()
    return start()


def stop_api() -> dict:
    from native.core.process_control import _live_group
    from worker.pqc.runtime import bank, configure

    configure()
    record_path = bank.APPLICATION / "process.json"
    if record_path.exists() and bank.status()["status"] == "running":
        recorded = json.loads(bank.read(record_path))
        if recorded["uid"] != os.getuid() or recorded["pid"] != recorded["pgid"] or recorded["cwd"] != str(bank.APPLICATION):
            raise RuntimeError("Test API process identity is not owned")
        try:
            bank.stop()
        except RuntimeError:
            # A bounded graceful stop has already been attempted. Escalation
            # is restricted to the unchanged, explicitly owned test API group.
            if bank.identity(recorded["pid"]) != recorded:
                raise RuntimeError("API identity changed; refusing bounded force-stop") from None
            os.killpg(recorded["pgid"], signal.SIGKILL)
            deadline = time.monotonic() + 5
            while _live_group(recorded["pgid"]) and time.monotonic() < deadline:
                time.sleep(0.05)
            if _live_group(recorded["pgid"]):
                raise RuntimeError("Owned API group has not stopped") from None
            if json.loads(bank.read(record_path)) != recorded:
                raise RuntimeError("API record changed during stop") from None
            record_path.rename(record_path.with_name("process-stopped-" + uuid4().hex + ".json"))
    os.chdir(ROOT)
    return dict(status="stopped")


def start_fault_bank() -> dict:
    stop_api()
    from tests.runs import bank_fault_runtime

    # The strict existing startup probe does not enable SO_REUSEADDR. Allow
    # old local TCP connections to retire naturally; never replace a listener.
    deadline = time.monotonic() + 65
    while True:
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 20999))
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise RuntimeError("Test API port remains occupied; no unrelated process was signalled") from None
            time.sleep(0.25)
    bank_fault_runtime.READY_TIMEOUT_SECONDS = 60
    return bank_fault_runtime.start()


if __name__ == "__main__":
    main()
