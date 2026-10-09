"""Private bank process lifecycle; reuse FastSoyAdmin and its migrations."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from profiles.tls.gateway import RUNTIME  # noqa: E402
from profiles.tls.gateway import init as gateway_init  # noqa: E402

APPLICATION = RUNTIME / "application"
FRAMEWORK = RUNTIME.parent / "framework"


def directory(path):
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(RUNTIME):
        raise RuntimeError("Application storage escaped its private runtime")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_uid != os.getuid() or stat.S_IMODE(path.stat().st_mode) != 0o700:
        raise RuntimeError("Application storage must be owned mode 0700")


def read(path, maximum=65536):
    if path.is_symlink() or path.resolve() != path:
        raise RuntimeError("Private application file is symlinked")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise RuntimeError("Private application file has invalid owner, mode, link count or size")
        return source.read(maximum + 1)


def write(path, data):
    directory(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def redis_url():
    path = FRAMEWORK / "project/.env"
    info = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("Frozen Redis credential file is not an owned private regular file")
    marker = b"REDIS_URL="
    matches = []
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb", buffering=0) as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise RuntimeError("Frozen Redis credential file changed during open")
        prefix, candidate, matching = bytearray(), bytearray(), True
        while chunk := source.read(1):
            if chunk == b"\n":
                if matching and len(prefix) == len(marker):
                    matches.append(bytes(candidate).rstrip(b"\r").decode())
                prefix.clear()
                candidate.clear()
                matching = True
            elif matching and len(prefix) < len(marker):
                if chunk == marker[len(prefix) : len(prefix) + 1]:
                    prefix.extend(chunk)
                else:
                    matching = False
                    prefix.clear()
            elif matching:
                candidate.extend(chunk)
        if matching and len(prefix) == len(marker):
            matches.append(bytes(candidate).rstrip(b"\r").decode())
    if len(matches) != 1:
        raise RuntimeError("Frozen Redis URL is unavailable")
    value = urlsplit(matches[0])
    if value.scheme != "redis" or value.hostname != "127.0.0.1" or value.port != 16379 or not value.password:
        raise RuntimeError("Redis URL differs from the frozen local service")
    return urlunsplit(value._replace(path="/14"))


def configure():
    gateway_init()
    for path in (APPLICATION, APPLICATION / "logs", APPLICATION / "static", APPLICATION / "migrations", APPLICATION / "migrations/app_system"):
        directory(path)
    env_path = APPLICATION / "settings.json"
    if not env_path.exists():
        value = dict(
            BASE_DIR=str(APPLICATION),
            PROJECT_ROOT=str(REPO / "app"),
            LOGS_ROOT=str(APPLICATION / "logs") + "/",
            STATIC_ROOT=str(APPLICATION / "static") + "/",
            DB_URL="sqlite:///" + str(APPLICATION / "application.sqlite3") + "?busy_timeout=5000&journal_mode=WAL",
            SECRET_KEY=secrets.token_urlsafe(48),
            REDIS_URL=redis_url(),
            APP_DEBUG="false",
            RADAR_ENABLED="false",
            GUARD_ENABLED="true",
            PROXY_HEADERS_ENABLED="false",
        )
        write(env_path, json.dumps(value).encode())
    value = json.loads(read(env_path))
    if (
        value.get("BASE_DIR") != str(APPLICATION)
        or value.get("PROJECT_ROOT") != str(REPO / "app")
        or value.get("GUARD_ENABLED") != "true"
        or value.get("PROXY_HEADERS_ENABLED") != "false"
        or value.get("REDIS_URL") != redis_url()
    ):
        raise RuntimeError("Application configuration differs from its frozen private boundary")
    os.environ.update(value)
    os.environ.update(PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(REPO) + os.pathsep + str(APPLICATION))
    os.chdir(APPLICATION)
    sys.path.insert(0, str(APPLICATION))
    for path in (APPLICATION / "migrations/__init__.py", APPLICATION / "migrations/app_system/__init__.py"):
        if not path.exists():
            write(path, b"")
    initial = FRAMEWORK / "project/migrations/app_system/0001_initial.py"
    target = APPLICATION / "migrations/app_system/0001_initial.py"
    content = read(initial, 1024 * 1024)
    if not target.exists():
        write(target, content)
    elif read(target, 1024 * 1024) != content:
        raise RuntimeError("Frozen initial migration changed")


async def initialize_database():
    from tortoise import Tortoise, connections
    from tortoise.migrations.executor import MigrationExecutor

    from app.utils import APP_SETTINGS

    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
    try:
        await MigrationExecutor(connections.get("conn_system"), APP_SETTINGS.TORTOISE_ORM["apps"]).migrate()
    finally:
        await Tortoise.close_connections()
    database = APPLICATION / "application.sqlite3"
    database.chmod(0o600)


def identity(pid):
    root = Path("/proc") / str(pid)
    stat_text = (root / "stat").read_text()
    fields = stat_text[stat_text.rfind(")") + 2 :].split()
    return dict(
        pid=pid,
        start_time=fields[19],
        pgid=int(fields[2]),
        command_sha256=hashlib.sha256((root / "cmdline").read_bytes()).hexdigest(),
        executable=str((root / "exe").resolve()),
        cwd=str((root / "cwd").resolve()),
        uid=root.stat().st_uid,
    )


def status():
    path = APPLICATION / "process.json"
    if not path.exists():
        return {"status": "stopped"}
    recorded = json.loads(read(path))
    try:
        actual = identity(recorded["pid"])
    except FileNotFoundError:
        return {"status": "stopped", "stale_identity": True}
    if actual != recorded:
        raise RuntimeError("Bank process identity changed; refusing ownership")
    return {"status": "running", "pid": actual["pid"]}


def start():
    configure()
    if status()["status"] == "running":
        return status()
    asyncio.run(initialize_database())
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 20999))
    log_path = APPLICATION / "backend.log"
    if not log_path.exists():
        write(log_path, b"")
    read(log_path, 16 * 1024 * 1024)
    environment = os.environ.copy()
    binary = FRAMEWORK / "venv/bin/granian"
    with log_path.open("ab") as output:
        process = subprocess.Popen(
            [str(binary), "--interface", "asgi", "--host", "127.0.0.1", "--port", "20999", "--workers", "1", "app.business.pqc.entrypoint:app"],
            cwd=APPLICATION,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            umask=0o077,
        )
    time.sleep(0.2)
    if process.poll() is not None:
        raise RuntimeError("Private bank process exited during startup")
    path = APPLICATION / "process.json"
    if path.exists():
        recorded = json.loads(read(path))
        if Path("/proc").joinpath(str(recorded["pid"])).exists():
            raise RuntimeError("Old bank process is still present")
        path.unlink()
    write(path, json.dumps(identity(process.pid)).encode())
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Private bank process exited before readiness")
        try:
            with socket.create_connection(("127.0.0.1", 20999), timeout=0.2):
                return status()
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Private bank startup exceeded readiness timeout; inspect its owned private log")


def stop():
    if status()["status"] != "running":
        return {"status": "stopped"}
    path = APPLICATION / "process.json"
    recorded = json.loads(read(path))
    if recorded["uid"] != os.getuid() or recorded["pgid"] != recorded["pid"] or recorded["cwd"] != str(APPLICATION):
        raise RuntimeError("Bank process is not owned by this private application")
    os.killpg(recorded["pgid"], signal.SIGTERM)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            actual = identity(recorded["pid"])
        except FileNotFoundError:
            path.unlink()
            return {"status": "stopped"}
        if actual != recorded:
            raise RuntimeError("Bank process identity changed while stopping")
        time.sleep(0.1)
    raise RuntimeError("Private bank process did not stop; no broader signal sent")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "start", "stop", "status"))
    action = parser.parse_args().action
    if action == "init":
        configure()
        asyncio.run(initialize_database())
        value = {"status": "initialized"}
    else:
        value = {"start": start, "stop": stop, "status": status}[action]()
    print(json.dumps(value))


if __name__ == "__main__":
    main()
