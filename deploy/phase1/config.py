"""Closed P10 profile adapter with isolated settings and exact manager ownership."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

PROFILE_ENV = "PQFIN_DEMO_PROFILE"
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
MARKER_NAME = "p10-active-profile.json"
_PROFILE_IDS = {"main": 12, "clean": 13}
_CONFIGURED_PROFILE: str | None = None
_RUNTIME_MODULE: Any = None
_ORIGINAL_REDIS_URL: str | None = None


def _pairs_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RuntimeError("private P10 JSON has duplicate keys")
        result[key] = value
    return result


def _gateway():
    if os.name != "posix":
        raise RuntimeError("P10 profiles are supported only in the bound WSL/Linux runtime")
    from profiles.tls import gateway

    lock, _, project = gateway._environment()
    repo = Path(gateway.ROOT).resolve(strict=True)
    if (
        gateway._PROJECT_ID != PROJECT_ID
        or project.get("project_id") != PROJECT_ID
        or lock.get("project_id") != PROJECT_ID
        or Path(lock.get("runtime_repo_root", "")).resolve(strict=True) != repo
        or gateway.RUNTIME != Path.home() / ".local/state/ngcc-pqfin" / PROJECT_ID / "tls-payments"
    ):
        raise RuntimeError("P10 project or frozen runtime binding does not match the reviewed project")
    return gateway


def _selected_profile(profile: str | None) -> str:
    configured = os.environ.get(PROFILE_ENV)
    if configured not in _PROFILE_IDS:
        raise RuntimeError(f"{PROFILE_ENV} must be exactly main or clean")
    if profile is not None and profile != configured:
        raise RuntimeError("P10 profile argument differs from the fixed process environment")
    return configured


def profile_paths(profile: str | None = None) -> dict[str, Any]:
    """Return only the closed profile mapping; callers cannot supply paths."""
    selected = _selected_profile(profile)
    gateway = _gateway()
    runtime_root = gateway.RUNTIME
    application_name = "application-p10-main" if selected == "main" else "application-p10-clean"
    runs_name = "runs-p10-main" if selected == "main" else "runs-p10-clean"
    application = runtime_root / application_name
    runs = runtime_root / runs_name
    database = application / "application.sqlite3"
    if application.parent != runtime_root or runs.parent != runtime_root:
        raise RuntimeError("P10 profile paths escaped the frozen P05 runtime")
    return {
        "profile_id": selected,
        "project_id": PROJECT_ID,
        "runtime_root": runtime_root,
        "framework_root": runtime_root.parent / "framework",
        "application": application,
        "database": database,
        "runs": runs,
        "redis_database": _PROFILE_IDS[selected],
    }


def _read_private_json(path: Path, *, boundary: Path, maximum: int = 4096) -> dict[str, Any]:
    if path.is_symlink() or path.resolve(strict=True) != path or path.parent != boundary:
        raise RuntimeError("P10 owner marker path is not a direct private child")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise RuntimeError("P10 owner marker must be an owned mode-0600 single-link regular file")
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise RuntimeError("P10 owner marker exceeds its fixed size limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("P10 owner marker is malformed") from exc
    if not isinstance(value, dict):
        raise RuntimeError("P10 owner marker must be a JSON object")
    return value


def _verify_owner(gateway, bank, profile: str) -> dict[str, Any]:
    runtime_root = gateway.RUNTIME
    gateway._private_dir(runtime_root, boundary=runtime_root.parent)
    marker_path = runtime_root / MARKER_NAME
    marker = _read_private_json(marker_path, boundary=runtime_root)
    if set(marker) != {"schema_version", "project_id", "profile_id", "owner_identity"}:
        raise RuntimeError("P10 owner marker has an unexpected schema")
    if marker.get("schema_version") != "1.0.0" or marker.get("project_id") != PROJECT_ID or marker.get("profile_id") != profile:
        raise RuntimeError("P10 owner marker is absent, stale, or names another profile")
    owner = marker.get("owner_identity")
    identity_fields = {"pid", "start_time", "pgid", "command_sha256", "executable", "cwd", "uid"}
    if not isinstance(owner, dict) or set(owner) != identity_fields:
        raise RuntimeError("P10 owner marker lacks the full process identity")
    if (
        type(owner.get("pid")) is not int
        or owner["pid"] <= 1
        or type(owner.get("pgid")) is not int
        or owner["pgid"] <= 1
        or type(owner.get("uid")) is not int
        or owner["uid"] != os.getuid()
        or not isinstance(owner.get("start_time"), str)
        or not owner["start_time"].isdigit()
        or not isinstance(owner.get("command_sha256"), str)
        or len(owner["command_sha256"]) != 64
        or any(char not in "0123456789abcdef" for char in owner["command_sha256"])
        or owner.get("cwd") != str(gateway.ROOT)
        or not isinstance(owner.get("executable"), str)
        or not Path(owner["executable"]).is_absolute()
    ):
        raise RuntimeError("P10 owner marker process identity is invalid")
    if bank.identity(owner["pid"]) != owner:
        raise RuntimeError("P10 owner process identity changed or is no longer live")

    # Require the API/worker process to remain below the lifecycle owner.  A
    # stale marker cannot authorize an unrelated process in the same profile.
    current_pid = os.getpid()
    visited: set[int] = set()
    found_owner = False
    for _ in range(128):
        if current_pid == owner["pid"]:
            found_owner = True
            break
        if current_pid <= 1 or current_pid in visited:
            break
        visited.add(current_pid)
        stat_text = Path("/proc", str(current_pid), "stat").read_text(encoding="ascii")
        fields = stat_text[stat_text.rfind(")") + 2 :].split()
        if len(fields) < 2:
            break
        current_pid = int(fields[1])  # ppid follows the process state field.
    if not found_owner:
        raise RuntimeError("P10 process is not a descendant of its live lifecycle owner")
    owner_netns = Path("/proc", str(owner["pid"]), "ns/net").stat().st_ino
    process_netns = Path("/proc/self/ns/net").stat().st_ino
    if owner_netns != process_netns:
        raise RuntimeError("P10 process and its lifecycle owner are in different network namespaces")
    if bank.identity(owner["pid"]) != owner:
        raise RuntimeError("P10 lifecycle owner identity changed during process validation")
    return owner


def _preflight_tls(gateway, *, for_stop: bool = False) -> None:
    """Prove the frozen gateway exists before bank.configure can call init()."""
    state = gateway.status().get("status")
    if state == "stopped" and for_stop:
        from .lifecycle import _assert_port_free

        for port in (20443, 21443):
            _assert_port_free(port)
    elif state != "running":
        raise RuntimeError("The frozen P05 TLS gateway must already be running")
    gateway.credential_files()
    gateway.ca_certificate_file()
    gateway._tls_base_certificate("server.pem")
    gateway._private_file(gateway._TLS_BASE / "server.key.pem", 0o600, boundary=gateway._TLS_BASE)
    gateway._private_file(gateway.RUNTIME / "nginx.conf", 0o600, boundary=gateway.RUNTIME)
    for name in ("access.jsonl", "error.txt", "startup.txt"):
        gateway._private_file(gateway.RUNTIME / name, 0o600, boundary=gateway.RUNTIME)
    gateway._private_dir(gateway.RUNTIME / "client_body_temp", boundary=gateway.RUNTIME)
    gateway.resolve_profile("tls-classical-v1")
    gateway.resolve_profile("tls-hybrid-v1")


def _profile_redis_url(source_url: str, database: int) -> str:
    parsed = urlsplit(source_url)
    if parsed.scheme != "redis" or parsed.hostname != "127.0.0.1" or parsed.port != 16379 or not parsed.password or parsed.path != "/14" or parsed.query or parsed.fragment:
        raise RuntimeError("P10 requires the frozen local Redis credential and service")
    return urlunsplit(parsed._replace(path=f"/{database}"))


def _validate_settings(paths: dict[str, Any], bank, expected_redis: str) -> dict[str, Any]:
    settings_path = paths["application"] / "settings.json"
    env_path = paths["application"] / ".env"
    if env_path.exists() or env_path.is_symlink():
        raise RuntimeError("P10 does not permit an ambient per-profile .env override")
    settings = json.loads(bank.read(settings_path, 65536).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    expected_db = f"sqlite:///{paths['database']}?busy_timeout=5000&journal_mode=WAL"
    expected = {
        "BASE_DIR": str(paths["application"]),
        "PROJECT_ROOT": str(Path(bank.REPO) / "app"),
        "LOGS_ROOT": str(paths["application"] / "logs") + "/",
        "STATIC_ROOT": str(paths["application"] / "static") + "/",
        "DB_URL": expected_db,
        "REDIS_URL": expected_redis,
        "APP_DEBUG": "false",
        "RADAR_ENABLED": "false",
        "GUARD_ENABLED": "true",
        "PROXY_HEADERS_ENABLED": "false",
    }
    if not isinstance(settings, dict) or set(settings) != set(expected) | {"SECRET_KEY"}:
        raise RuntimeError("P10 settings contain missing or unexpected configuration fields")
    if not isinstance(settings, dict) or any(settings.get(key) != value for key, value in expected.items()):
        raise RuntimeError("P10 settings do not match the fixed profile paths and service boundaries")
    secret = settings.get("SECRET_KEY")
    if not isinstance(secret, str) or len(secret) < 48:
        raise RuntimeError("P10 application SECRET_KEY is missing or too short")
    if hashlib.sha256(secret.encode("utf-8")).hexdigest() == "ecfb28f315153d64211eec9c95d1995b038aa195d6784b16ef99c48cd6a655ab":
        raise RuntimeError("P10 application SECRET_KEY must not use the public upstream source default")
    other_profile = "clean" if paths["profile_id"] == "main" else "main"
    peer_settings_paths = (
        paths["runtime_root"] / "application" / "settings.json",
        paths["runtime_root"] / f"application-p10-{other_profile}" / "settings.json",
    )
    for peer_path in peer_settings_paths:
        if peer_path == settings_path:
            continue
        if peer_path.is_symlink():
            raise RuntimeError("P10 peer application settings must not be symlinked")
        if peer_path.exists():
            peer = json.loads(bank.read(peer_path, 65536).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
            if not isinstance(peer, dict) or not isinstance(peer.get("SECRET_KEY"), str) or peer["SECRET_KEY"] == secret:
                raise RuntimeError("P10 profile SECRET_KEY is missing, invalid, or shared with another application")
    database = paths["database"]
    if database.is_symlink() or (
        database.exists() and (not database.is_file() or database.stat().st_nlink != 1 or database.stat().st_uid != os.getuid() or stat.S_IMODE(database.stat().st_mode) != 0o600)
    ):
        raise RuntimeError("P10 SQLite database is not an owned mode-0600 single-link regular file")
    return settings


def _check_provisioned(paths: dict[str, Any]) -> None:
    application = paths["application"]
    policy_path = application / "p07-policy.json"
    migration_path = application / "migrations/app_system/0002_pqc_business.py"
    completion_path = application / "p10-provisioned.json"
    from worker.pqc import runtime as p07_runtime

    bank = p07_runtime.bank
    try:
        policy = json.loads(bank.read(policy_path, 4096).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (FileNotFoundError, RuntimeError, json.JSONDecodeError) as exc:
        raise RuntimeError("P10 profile requires explicit provision with demo_mode enabled") from exc
    if policy != {"demo_mode": True} or os.environ.get("DEMO_MODE") != "true":
        raise RuntimeError("P10 profile is not initialized for the reviewed demo mode")
    if not migration_path.is_file() or migration_path.is_symlink():
        raise RuntimeError("P10 reviewed P06 business migration has not been provisioned")
    source_migration = Path(p07_runtime.ROOT) / "app/business/pqc/business/migrations/0002_pqc_business.py"
    if bank.read(migration_path, 1024 * 1024) != source_migration.read_bytes():
        raise RuntimeError("P10 staged P06 migration differs from the reviewed source")
    for source in sorted(source_migration.parent.glob("[0-9][0-9][0-9][0-9]_*.py")):
        staged = migration_path.parent / source.name
        if not staged.is_file() or staged.is_symlink() or bank.read(staged, 1024 * 1024) != source.read_bytes():
            raise RuntimeError("Experiment settings migration must be explicitly provisioned before startup")
    try:
        completion = json.loads(bank.read(completion_path, 4096).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (FileNotFoundError, RuntimeError, json.JSONDecodeError) as exc:
        raise RuntimeError("P10 profile provisioning did not complete") from exc
    expected_completion = {
        "schema_version": "1.0.0",
        "project_id": PROJECT_ID,
        "profile_id": paths["profile_id"],
        "application": str(paths["application"]),
        "database": str(paths["database"]),
        "runs": str(paths["runs"]),
        "actor_file": str(application / "actor.json"),
        "seed_passwords": "randomized",
    }
    if completion != expected_completion:
        raise RuntimeError("P10 completion marker differs from the selected profile")
    actor_path = application / "actor.json"
    try:
        actor = json.loads(bank.read(actor_path, 4096).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (FileNotFoundError, RuntimeError, json.JSONDecodeError) as exc:
        raise RuntimeError("P10 private actor credential file is unavailable") from exc
    username_alphabet = set("abcdefghijklmnopqrstuvwxyz0123456789")
    if (
        not isinstance(actor, dict)
        or set(actor) != {"schema_version", "project_id", "profile_id", "username", "password"}
        or actor.get("schema_version") != "1.0.0"
        or actor.get("project_id") != PROJECT_ID
        or actor.get("profile_id") != paths["profile_id"]
        or not isinstance(actor.get("username"), str)
        or len(actor["username"]) != 16
        or any(char not in username_alphabet for char in actor["username"])
        or not isinstance(actor.get("password"), str)
        or not 32 <= len(actor["password"]) <= 128
    ):
        raise RuntimeError("P10 actor credential file does not match the fixed profile schema")


def _ensure_runs_directory(paths: dict[str, Any], gateway, *, create: bool) -> None:
    runs = paths["runs"]
    if runs.is_symlink():
        raise RuntimeError("P10 Run storage must not be a symlink")
    if not runs.exists() and create:
        gateway._ensure_private_tree(runs, boundary=gateway.RUNTIME)
    if not runs.exists():
        raise RuntimeError("P10 Run storage is not initialized")
    gateway._private_dir(runs, boundary=gateway.RUNTIME)
    if runs.parent != paths["runtime_root"]:
        raise RuntimeError("P10 Run storage must remain a direct runtime child")


def configure(profile: str | None = None, *, allow_unprovisioned: bool = False, for_stop: bool = False) -> dict[str, Any]:
    """Bind the exact P07 runtime module to one immutable P10 profile.

    ``allow_unprovisioned`` is reserved for the one-time provision command.
    API and worker entry points must use the default, fail-closed path.
    ``for_stop`` permits an already-retired gateway with both ports free,
    while retaining every private-material and profile-owner check.
    """
    global _CONFIGURED_PROFILE, _RUNTIME_MODULE, _ORIGINAL_REDIS_URL
    selected = _selected_profile(profile)
    if _CONFIGURED_PROFILE is not None and _CONFIGURED_PROFILE != selected:
        raise RuntimeError("A P10 process cannot switch profiles")
    gateway = _gateway()
    paths = profile_paths(selected)
    repo = Path(gateway.ROOT).resolve(strict=True)
    cwd = Path.cwd().resolve(strict=True)
    if _CONFIGURED_PROFILE is None and cwd != repo:
        raise RuntimeError("P10 must be configured from the exact bound repository root")
    if _CONFIGURED_PROFILE == selected and cwd not in {repo, paths["application"]}:
        raise RuntimeError("P10 process cwd changed outside the repository/profile boundary")
    if Path(paths["framework_root"]).resolve(strict=True) != gateway.RUNTIME.parent / "framework":
        raise RuntimeError("P10 framework runtime differs from the frozen P01 binding")
    if for_stop and allow_unprovisioned:
        raise RuntimeError("Stop configuration cannot provision a new instance")
    _preflight_tls(gateway, for_stop=for_stop)

    # Import exactly the module object used by P07.  Do not import a second
    # bank_runtime module or any app/engine module before the mapping is set.
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from worker.pqc import runtime as p07_runtime

    bank = p07_runtime.bank
    if bank.REPO != repo or bank.FRAMEWORK != paths["framework_root"] or bank.RUNTIME != gateway.RUNTIME:
        raise RuntimeError("P07 runtime object differs from the frozen project/framework binding")
    owner = _verify_owner(gateway, bank, selected)
    del owner
    bank.APPLICATION = paths["application"]
    if _ORIGINAL_REDIS_URL is None:
        _ORIGINAL_REDIS_URL = bank.redis_url()
    expected_redis = _profile_redis_url(_ORIGINAL_REDIS_URL, paths["redis_database"])
    if _CONFIGURED_PROFILE is not None and bank.redis_url() != expected_redis:
        raise RuntimeError("The configured P10 Redis selector changed")
    bank.redis_url = lambda: expected_redis

    p07_runtime.configure()
    private_settings = _validate_settings(paths, bank, expected_redis)

    # Importing runtime_files loads the app package; only do so after settings
    # and cwd are bound.  Keep its RUNTIME constant unchanged and set only RUNS.
    from app.business.pqc.orchestration import runtime_files

    if runtime_files.RUNTIME != gateway.RUNTIME:
        raise RuntimeError("P10 may not change the bound orchestration runtime")
    runtime_files.RUNS = paths["runs"]
    import app.core.config as app_config

    settings = app_config.APP_SETTINGS
    expected_db = f"sqlite:///{paths['database']}?busy_timeout=5000&journal_mode=WAL"
    fixed_application_settings = {
        "BASE_DIR": paths["application"],
        "PROJECT_ROOT": Path(bank.REPO) / "app",
        "LOGS_ROOT": paths["application"] / "logs",
        "STATIC_ROOT": paths["application"] / "static",
        "DB_URL": expected_db,
        "REDIS_URL": expected_redis,
        "SECRET_KEY": private_settings["SECRET_KEY"],
        "APP_DEBUG": False,
        "RADAR_ENABLED": False,
        "GUARD_ENABLED": True,
        "PROXY_HEADERS_ENABLED": False,
        "JWT_ALGORITHM": "HS256",
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": 720,
        "JWT_REFRESH_TOKEN_EXPIRE_MINUTES": 10080,
        "CORS_ORIGINS": ["*"],
        "CORS_ALLOW_CREDENTIALS": True,
        "CORS_ALLOW_METHODS": ["*"],
        "CORS_ALLOW_HEADERS": ["*"],
        "GUARD_RATE_LIMIT": 100,
        "GUARD_RATE_LIMIT_WINDOW": 60,
        "GUARD_AUTO_BAN_THRESHOLD": 10,
        "GUARD_AUTO_BAN_DURATION": 21600,
    }
    if any(getattr(settings, key) != value for key, value in fixed_application_settings.items()):
        raise RuntimeError("Loaded application settings differ from the fixed P10 runtime baseline")
    if app_config.APP_SETTINGS.TORTOISE_ORM.get("connections") != {"conn_system": expected_db}:
        raise RuntimeError("Loaded Tortoise connections do not use only the selected P10 SQLite database")

    if allow_unprovisioned:
        if os.environ.get("DEMO_MODE") not in {"false", "true"}:
            raise RuntimeError("P10 DEMO_MODE is not an explicit boolean runtime value")
        _ensure_runs_directory(paths, gateway, create=True)
    else:
        _check_provisioned(paths)
        _ensure_runs_directory(paths, gateway, create=False)
    _CONFIGURED_PROFILE = selected
    _RUNTIME_MODULE = p07_runtime
    return paths


def configured_runtime():
    """Return the single P07 runtime module after a successful profile bind."""
    if _CONFIGURED_PROFILE is None or _RUNTIME_MODULE is None:
        raise RuntimeError("P10 runtime has not been configured")
    return _RUNTIME_MODULE
