"""Explicit P07 lifecycle on the existing private application, without resets."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import socket
import subprocess
import time
from pathlib import Path

from native.core.process_control import stop_group

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("p07_bank_runtime", ROOT / "deploy/pqfin-tls/bank_runtime.py")
if spec is None or spec.loader is None:
    raise RuntimeError("The bound application runtime loader is unavailable")
bank = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bank)


def configure() -> None:
    bank.configure()
    policy = bank.APPLICATION / "p07-policy.json"
    if policy.exists():
        document = json.loads(bank.read(policy))
        if set(document) != {"demo_mode"} or type(document["demo_mode"]) is not bool:
            raise RuntimeError("P07 runtime policy is invalid")
        os.environ["DEMO_MODE"] = "true" if document["demo_mode"] else "false"
    else:
        os.environ["DEMO_MODE"] = "false"


def initialize(*, demo_mode: bool = False) -> dict:
    configure()
    if bank.status()["status"] == "running":
        raise RuntimeError("Stop the owned application before applying the reviewed P06 business migration")
    policy = bank.APPLICATION / "p07-policy.json"
    content = json.dumps({"demo_mode": demo_mode}).encode()
    if not policy.exists():
        bank.write(policy, content)
    elif bank.read(policy) != content:
        raise RuntimeError("Existing P07 runtime policy differs; refusing an implicit overwrite")
    for source in sorted((ROOT / "app/business/pqc/business/migrations").glob("[0-9][0-9][0-9][0-9]_*.py")):
        target = bank.APPLICATION / "migrations/app_system" / source.name
        content = source.read_bytes()
        if not target.exists():
            bank.write(target, content)
        elif bank.read(target, 1024 * 1024) != content:
            raise RuntimeError("Reviewed business migration differs from the staged copy")
    configure()
    asyncio.run(bank.initialize_database())
    return {"status": "initialized", "demo_mode": demo_mode}


def start() -> dict:
    configure()
    recovery_path = bank.APPLICATION / "p07-bank-startup-recovery.json"
    if recovery_path.exists() or recovery_path.is_symlink():
        raise RuntimeError("P07 bank startup requires an explicit recovery audit")
    if bank.status()["status"] == "running":
        recorded = json.loads(bank.read(bank.APPLICATION / "process.json"))
        cmd = Path("/proc", str(recorded["pid"]), "cmdline").read_bytes()
        if b"worker.pqc.entrypoint:app" not in cmd:
            raise RuntimeError("Existing bank entrypoint is P05; stop it explicitly before P07 startup")
        return bank.status()
    if not (bank.APPLICATION / "migrations/app_system/0003_experiment_settings.py").exists():
        raise RuntimeError("Initialize the reviewed experiment settings migration before startup")
    path = bank.APPLICATION / "process.json"
    if path.exists():
        old = json.loads(bank.read(path))
        if Path("/proc", str(old["pid"])).exists():
            raise RuntimeError("Old bank PID is still present; refusing a new startup")
        if json.loads(bank.read(path)) != old:
            raise RuntimeError("Bank process identity changed during the stale check")
        path.unlink()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 20999))
    log = bank.APPLICATION / "backend.log"
    bank.read(log, 16 * 1024 * 1024)
    process = None
    recorded = None
    try:
        with log.open("ab") as output:
            process = subprocess.Popen(
                [str(bank.FRAMEWORK / "venv/bin/python"), "-B", "-m", "granian", "--interface", "asgi", "--host", "127.0.0.1", "--port", "20999", "--workers", "1", "worker.pqc.entrypoint:app"],
                cwd=bank.APPLICATION,
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )
        recorded = bank.identity(process.pid)
        if recorded["pgid"] != process.pid or recorded["uid"] != os.getuid() or recorded["cwd"] != str(bank.APPLICATION):
            raise RuntimeError("New P07 bank does not have the expected owned session identity")
        bank.write(path, json.dumps(recorded).encode())
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("P07 application exited before readiness; inspect its private log")
            if bank.identity(process.pid) != recorded:
                raise RuntimeError("P07 bank process identity changed before readiness")
            try:
                with socket.create_connection(("127.0.0.1", 20999), timeout=0.2):
                    status = bank.status()
                    if status.get("status") != "running" or status.get("pid") != process.pid:
                        raise RuntimeError("P07 bank stopped before readiness was confirmed")
                    return status
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("P07 startup exceeded readiness timeout")
    except BaseException:
        if process is not None:
            try:
                stop_group(process, kind="p07_bank")
            except BaseException as error:
                recovery = dict(manual_recovery_required=True, pid=process.pid, pgid=process.pid, identity=recorded, error_type=type(error).__name__)
                if not recovery_path.exists():
                    bank.write(recovery_path, json.dumps(recovery).encode())
                raise RuntimeError("P07 bank startup cleanup requires an explicit recovery audit") from error
            if recorded is not None and path.exists():
                if json.loads(bank.read(path)) != recorded:
                    raise RuntimeError("Bank process record changed; refusing to remove another identity")
                path.unlink()
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "start", "stop", "status"])
    parser.add_argument("--demo-mode", action="store_true")
    args = parser.parse_args()
    if args.demo_mode and args.action != "init":
        parser.error("--demo-mode is an init-only fixed runtime policy")
    print(json.dumps(initialize(demo_mode=args.demo_mode) if args.action == "init" else {"start": start, "stop": bank.stop, "status": bank.status}[args.action]()))


if __name__ == "__main__":
    main()
