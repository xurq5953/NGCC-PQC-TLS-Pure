"""Fresh-instance provisioning and foreground supervision for the Linux appliance."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from native.platform_support import IS_MACOS, LOCAL, data_root, loader_environment, require_native_host
from native.platform_support import ROOT as SOURCE_ROOT

from .bundle import APP, DATA, HOME, PROJECT_ID

if IS_MACOS:
    APP, DATA, HOME = str(SOURCE_ROOT), str(data_root()), str(Path.home())

ROOT = Path(APP)
STATE = Path(DATA)
PRIVATE = STATE / "portable"


def private_directory(path: Path) -> None:
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.is_symlink() or path.resolve() != path or path.stat().st_uid != os.getuid():
        raise RuntimeError(f"Expected an owned private directory: {path}")
    path.chmod(0o700)


def write_once(path: Path, data: str) -> None:
    private_directory(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as target:
        target.write(data)


def read_private(path: Path) -> str:
    if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise RuntimeError(f"Private configuration has incorrect ownership or permissions: {path}")
    return path.read_text()


def initialize_files() -> None:
    if IS_MACOS:
        require_native_host()
    elif sys.platform != "linux" or os.getuid() != 1000 or Path(__file__).resolve().parents[2] != ROOT:
        raise RuntimeError("Run this entrypoint inside the linux/amd64 appliance as UID 1000")
    private_directory(STATE)
    private_directory(PRIVATE)
    config = PRIVATE / "settings.json"
    if not config.exists():
        if (PRIVATE / "app.sqlite3").exists():
            raise RuntimeError("Existing database has no settings; restore its original settings instead of replacing secrets")
        write_once(config, json.dumps({"secret_key": secrets.token_urlsafe(48), "redis_password": secrets.token_urlsafe(40)}, indent=2) + "\n")
    for name, content in {
        "client.headers": "Authorization: Bearer " + secrets.token_urlsafe(40) + "\n",
        "internal.token": secrets.token_urlsafe(40),
    }.items():
        path = STATE / "tls-payments/credentials" / name
        if not path.exists():
            write_once(path, content)
    private_directory(STATE / "tls-payments")
    private_directory(STATE / "tls-payments/runs")
    # This is an ABI compatibility binding for the bundled build, not a new
    # claim that the destination machine passed the historical WSL evidence.
    binding = LOCAL / "repo_binding.local.json" if IS_MACOS else ROOT / ".plan/repo_binding.local.json"
    if not binding.exists():
        if IS_MACOS:
            raise RuntimeError("Run the native macOS prepare/build steps before initializing this instance")
        write_once(binding, json.dumps({"project_id": PROJECT_ID, "runtime_repo_root": APP, "runtime_data_root": DATA, "runtime_kind": "wsl", "wsl_distro": "Ubuntu-24.04"}) + "\n")


def configure() -> None:
    os.umask(0o077)
    settings = json.loads(read_private(PRIVATE / "settings.json"))
    for name in ("logs", "static", "redis"):
        private_directory(PRIVATE / name)
    os.environ.update({
        "HOME": HOME,
        "BASE_DIR": str(PRIVATE),
        "PROJECT_ROOT": str(ROOT / "app"),
        "LOGS_ROOT": str(PRIVATE / "logs"),
        "STATIC_ROOT": str(PRIVATE / "static"),
        "DB_URL": f"sqlite:///{PRIVATE / 'app.sqlite3'}?busy_timeout=5000&journal_mode=WAL",
        "REDIS_URL": "redis://:" + settings["redis_password"] + "@127.0.0.1:16379/0",
        "SECRET_KEY": settings["secret_key"],
        "APP_DEBUG": "false",
        "RADAR_ENABLED": "false",
        "PQC_PAYMENT_ENABLED": "true",
        "PQC_LEGACY_HISTORY_ENABLED": "false",
        "DEMO_MODE": "true",
        "PYTHONPATH": APP,
    })


async def provision() -> None:
    """Generate the current ORM schema on a new, empty instance only."""
    configure()
    from tortoise import Tortoise

    from app import fastapi_app
    from app.business.pqc import init_data
    from app.business.pqc.entrypoint import app  # noqa: F401 — mount the actual API registry before seeding
    from app.core.cache import refresh_all_cache
    from app.core.config import APP_SETTINGS
    from app.core.redis import close_redis, init_redis
    from app.system.api.utils import refresh_api_list
    from app.system.init_data import SYSTEM_INIT_DATA, init_menus, init_users
    from app.system.services.init_helper import ensure_user

    database = PRIVATE / "app.sqlite3"
    marker = PRIVATE / "initialized.json"
    source_manifest = json.loads((LOCAL / "source-manifest.json" if IS_MACOS else ROOT / "portable-manifest.json").read_text())
    revision = source_manifest["source_sha256"]
    if marker.exists():
        saved = json.loads(read_private(marker))
        if saved["source_sha256"] != revision:
            raise RuntimeError("This data volume belongs to another source version. Keep its backup and perform an explicit migration; startup never rewrites existing schema")
        if not database.is_file() or not (PRIVATE / "login.json").is_file():
            raise RuntimeError("Existing instance is incomplete; restore its database/login backup")
        return
    if database.exists():
        raise RuntimeError("Uninitialized database already exists; refusing implicit schema creation over existing data")
    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
    redis = await init_redis()
    fastapi_app.state.redis = redis
    try:
        await Tortoise.generate_schemas(safe=True)
        await init_menus()
        await refresh_api_list()
        await init_users()
        await init_data.init()
        for seed in SYSTEM_INIT_DATA["users"]:
            await ensure_user(user_name=seed["user_name"], password=secrets.token_urlsafe(36), role_codes=list(seed["role_codes"]), reset_password=True)
        login = {"username": "ngcc", "password": secrets.token_urlsafe(36)}
        await ensure_user(user_name=login["username"], password=login["password"], role_codes=["R_PQC_OPERATOR"], nick_name="NGCC Local Operator", must_change_password=False, reset_password=True)
        await refresh_all_cache(redis)
        write_once(PRIVATE / "login.json", json.dumps(login, indent=2) + "\n")
        write_once(marker, json.dumps({"schema": "ngcc-portable-data-1", "source_sha256": revision}) + "\n")
    finally:
        await close_redis(redis)
        await Tortoise.close_connections()


def wait_port(port: int, child: subprocess.Popen, timeout: int = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Service exited before listening on {port}; exit={child.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for port {port}")


def nginx_configuration() -> str:
    return f'''daemon off;
worker_processes 1;
pid "{PRIVATE}/web.pid";
error_log stderr warn;
events {{ worker_connections 1024; }}
http {{
    include "{ROOT}/.runtime/crypto/install/nginx/conf/mime.types";
    default_type application/octet-stream;
    access_log off;
    client_body_temp_path "{PRIVATE}/client-body";
    client_max_body_size 16m;
    server {{
        listen 0.0.0.0:19528;
        root "{ROOT}/web/dist";
        location / {{ try_files $uri $uri/ /index.html; }}
        location /api/ {{ proxy_pass http://127.0.0.1:20999; proxy_read_timeout 120s; }}
    }}
}}
'''


def serve() -> None:
    initialize_files()
    configure()
    children: list[subprocess.Popen] = []
    stopping = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True

    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, stop)

    def spawn(argv: list[str], **kwargs: object) -> subprocess.Popen:
        child = subprocess.Popen(argv, cwd=ROOT, start_new_session=True, **kwargs)
        children.append(child)
        return child

    relay_started = False
    store = None
    try:
        settings = json.loads(read_private(PRIVATE / "settings.json"))
        redis_config = PRIVATE / "redis.conf"
        redis_config.write_text(f"bind 127.0.0.1\nport 16379\nrequirepass {settings['redis_password']}\ndir {PRIVATE / 'redis'}\nsave 60 1\nappendonly yes\n")
        redis_config.chmod(0o600)
        redis = spawn([os.environ.get("NGCC_REDIS_BINARY", "/usr/bin/redis-server"), str(redis_config)])
        wait_port(16379, redis, 20)
        subprocess.run([sys.executable, "-m", "deploy.portable.runtime", "provision"], cwd=ROOT, check=True)
        from benchmark.store import Store
        from profiles.tls import benchmark_gateway

        store = Store()
        store.write_json(store.path("admission.json"), {"accepting": False})
        if not IS_MACOS:
            subprocess.run(["/usr/local/libexec/ngcc-network-lab/enter", "prepare-runtime"], check=True)
        from .qualify import ensure

        ensure()
        benchmark_gateway.start(relay_only=True)
        relay_started = True
        api = spawn([str(Path(sys.prefix) / "bin/granian"), "--interface", "asgi", "--host", "127.0.0.1", "--port", "20999", "--workers", "1", "deploy.portable.application:app"])
        wait_port(20999, api)
        worker = spawn([sys.executable, "-m", "deploy.portable.worker"])
        ready = store.path("worker-ready.json")
        from tools.transport.process import identity

        deadline = time.monotonic() + 30
        while not stopping:
            if worker.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Benchmark worker did not become ready")
            if ready.exists() and store.read_json(ready)["worker"] == identity(worker.pid):
                break
            time.sleep(0.2)
        store.write_json(store.path("admission.json"), {"accepting": True})
        private_directory(PRIVATE / "client-body")
        web_config = PRIVATE / "web.conf"
        web_config.write_text(nginx_configuration())
        environment = os.environ.copy()
        environment = loader_environment(environment, ROOT / ".runtime/crypto/install/lib")
        web = spawn([str(ROOT / ".runtime/crypto/install/nginx/sbin/nginx"), "-p", str(PRIVATE), "-c", str(web_config)], env=environment)
        wait_port(19528, web, 20)
        print("NGCC ready: http://127.0.0.1:19528 ; credentials: portable/login.json in the data volume", flush=True)
        while not stopping:
            if any(child.poll() is not None for child in children):
                raise RuntimeError("A required service exited; stopping this instance")
            time.sleep(0.5)
    finally:
        if store is not None:
            store.write_json(store.path("admission.json"), {"accepting": False})
        # Stop dependants before Redis. Only child process groups created by
        # this supervisor may be signalled; no host PID records are imported.
        for child in reversed(children):
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
        if relay_started:
            benchmark_gateway.stop()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("serve", "provision"))
    args = parser.parse_args()
    if args.action == "provision":
        asyncio.run(provision())
    else:
        serve()


if __name__ == "__main__":
    main()
