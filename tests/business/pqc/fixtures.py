"""Test-only isolated runtime and sealed-verification fixture helpers."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import stat
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
_lock = json.loads((ROOT / ".plan/environment.lock.json").read_text(encoding="utf-8"))
if _lock.get("runtime_kind") != "wsl":
    raise RuntimeError("P06 tests require the P01-locked WSL runtime")
_runtime_data = Path(_lock["runtime_data_root"])
if not _runtime_data.is_absolute() or str(_runtime_data).startswith("/mnt/"):
    raise RuntimeError("P01 runtime_data_root must be private Linux storage")
if _runtime_data.is_symlink() or not _runtime_data.is_dir():
    raise RuntimeError("P01 runtime_data_root must exist and must not be a symlink")
if stat.S_IMODE(_runtime_data.stat().st_mode) != 0o700:
    raise RuntimeError("P01 runtime_data_root must retain mode 0700")


def _private_test_redis_url() -> str:
    """Read only REDIS_URL from the P01-owned private .env without sourcing it."""
    project = _runtime_data / "framework" / "project"
    env_path = project / ".env"
    if project.is_symlink() or not project.is_dir() or not project.resolve().is_relative_to(_runtime_data.resolve()):
        raise RuntimeError("P01 private framework project directory is unavailable")
    if env_path.is_symlink() or not env_path.is_file() or env_path.resolve() != env_path:
        raise RuntimeError("P01 private Redis credential file is unavailable")
    metadata = env_path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_nlink != 1:
        raise RuntimeError("P01 private Redis credential file must be owned mode 0600 with one hard link")

    descriptor = os.open(env_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    matches: list[str] = []
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino, opened.st_uid, opened.st_nlink, stat.S_IMODE(opened.st_mode)) != (
            metadata.st_dev,
            metadata.st_ino,
            os.getuid(),
            1,
            0o600,
        ):
            raise RuntimeError("P01 private Redis credential file changed during open")
        marker = b"REDIS_URL="
        prefix = bytearray()
        candidate = bytearray()
        matching = True

        def keep_line() -> None:
            if matching and len(prefix) == len(marker):
                matches.append(bytes(candidate).rstrip(b"\r").decode("utf-8"))

        while chunk := os.read(descriptor, 1):
            if chunk == b"\n":
                keep_line()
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
        keep_line()
    except (OSError, UnicodeError):
        raise RuntimeError("P01 private Redis credential file cannot be read") from None
    finally:
        os.close(descriptor)
    if len(matches) != 1 or not matches[0]:
        raise RuntimeError("P01 private Redis credential file must contain exactly one REDIS_URL line")
    try:
        parsed = urlsplit(matches[0])
        valid = parsed.scheme == "redis" and parsed.hostname == "127.0.0.1" and parsed.port == 16379 and bool(parsed.password)
        return urlunsplit(parsed._replace(path="/15")) if valid else _invalid_redis_url()
    except ValueError:
        return _invalid_redis_url()


def _invalid_redis_url() -> str:
    raise RuntimeError("P01 Redis URL must target authenticated localhost port 16379")


_REDIS_URL = _private_test_redis_url()

_runs_root = _runtime_data / "p06-test-runs"
_runs_root.mkdir(mode=0o700, exist_ok=True)
if _runs_root.is_symlink() or not _runs_root.resolve().is_relative_to(_runtime_data.resolve()):
    raise RuntimeError("P06 test run directory escaped its private runtime root")
TEST_ROOT = _runs_root / uuid4().hex
TEST_ROOT.mkdir(mode=0o700)
if TEST_ROOT.is_symlink() or not TEST_ROOT.resolve().is_relative_to(_runs_root.resolve()):
    raise RuntimeError("P06 test UUID directory escaped its private runtime root")

# APP_SETTINGS reads these before the production ORM module is imported. The
# working directory is an empty private UUID directory, so project .env files
# are not consulted by Pydantic settings.
_project_root = TEST_ROOT / "project"
_logs_root = TEST_ROOT / "logs"
_static_root = TEST_ROOT / "static"
for _path in (_project_root, _logs_root, _static_root):
    _path.mkdir(mode=0o700)

os.environ.update({
    "BASE_DIR": str(_project_root),
    "PROJECT_ROOT": str(ROOT / "app"),
    "LOGS_ROOT": str(_logs_root) + "/",
    "STATIC_ROOT": str(_static_root) + "/",
    "DB_URL": f"sqlite:///{(TEST_ROOT / 'application.sqlite3').as_posix()}?busy_timeout=5000&journal_mode=WAL",
    "REDIS_URL": _REDIS_URL,
    "SECRET_KEY": secrets.token_urlsafe(32),
    "APP_DEBUG": "false",
    "RADAR_ENABLED": "false",
})
os.chdir(TEST_ROOT)

_LAST_ORM_CONFIG: dict[str, Any] | None = None
_MIGRATION_PACKAGE: str | None = None


async def open_test_database(label: str, *, migration_target: str | None = None) -> Path:
    """Apply the frozen framework migration chain to a private SQLite file."""
    global _LAST_ORM_CONFIG, _MIGRATION_PACKAGE
    if not label or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in label):
        raise ValueError("test database label must be a safe filename token")
    database_path = TEST_ROOT / f"{label}.sqlite3"
    if database_path.exists():
        raise RuntimeError("test database path already exists; refusing to reuse state")
    from tortoise import Tortoise, connections
    from tortoise.migrations.executor import MigrationExecutor

    from app.business.pqc.business.migration_support import stage_migrations

    _MIGRATION_PACKAGE = stage_migrations(TEST_ROOT)
    _LAST_ORM_CONFIG = {
        "connections": {"conn_system": f"sqlite:///{database_path.as_posix()}?busy_timeout=5000&journal_mode=WAL"},
        "apps": {
            "app_system": {
                "models": ["app.system.models", "app.system.radar.models", "app.business.pqc.models"],
                "default_connection": "conn_system",
                "migrations": _MIGRATION_PACKAGE,
            }
        },
        "use_tz": False,
        "timezone": "Asia/Shanghai",
    }
    await Tortoise.init(config=_LAST_ORM_CONFIG)
    executor = MigrationExecutor(connections.get("conn_system"), _LAST_ORM_CONFIG["apps"])
    if migration_target is None:
        await executor.migrate()
    else:
        from tortoise.migrations.executor import MigrationTarget
        await executor.migrate([MigrationTarget("app_system", migration_target)], direction="forward")
    return database_path


async def close_test_database() -> None:
    from tortoise import Tortoise

    await Tortoise.close_connections()


async def migration_rollback_smoke(label: str) -> tuple[set[str], set[str]]:
    """Rollback/reapply P06's migration in a fresh, dedicated test database."""
    if _LAST_ORM_CONFIG is None or _MIGRATION_PACKAGE is None:
        raise RuntimeError("open_test_database must stage and apply the migration chain first")
    await close_test_database()
    database_path = await open_test_database(label)
    from tortoise import Tortoise, connections
    from tortoise.migrations.executor import MigrationExecutor, MigrationTarget

    config = _LAST_ORM_CONFIG
    executor = MigrationExecutor(connections.get("conn_system"), config["apps"])
    await executor.migrate([MigrationTarget("app_system", "0001_initial")])
    await Tortoise.close_connections()
    with sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True) as database:
        base_tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    await Tortoise.init(config=config)
    executor = MigrationExecutor(connections.get("conn_system"), config["apps"])
    await executor.migrate()
    await Tortoise.close_connections()
    with sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True) as database:
        latest_tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return base_tables, latest_tables


@asynccontextmanager
async def root_app_http_client() -> AsyncIterator[tuple[Any, Any]]:
    """Use the production FastAPI app, middleware, JWT dependency, and private Redis.

    ASGITransport deliberately avoids app lifespan startup: this gate has already
    applied the frozen migration chain to its UUID-scoped test DB, and the normal
    production startup would reinitialize its ORM and seed unrelated data.
    """
    from urllib.parse import urlsplit

    from httpx import ASGITransport, AsyncClient

    from app import fastapi_app
    from app.core.config import APP_SETTINGS
    from app.core.redis import close_redis, init_redis

    if urlsplit(APP_SETTINGS.REDIS_URL).path != "/15":
        raise RuntimeError("P06 HTTP integration requires the P01-bound private Redis database 15")
    redis = await init_redis()
    await redis.ping()
    missing = object()
    previous_redis = getattr(fastapi_app.state, "redis", missing)
    fastapi_app.state.redis = redis
    try:
        transport = ASGITransport(app=fastapi_app, client=("127.0.0.1", 54321), raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://p06.test") as client:
            yield client, redis
    finally:
        if previous_redis is missing:
            del fastapi_app.state.redis
        else:
            fastapi_app.state.redis = previous_redis
        await close_redis(redis)


def load_example(name: str) -> Any:
    path = ROOT / "contracts/v1/examples" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))
