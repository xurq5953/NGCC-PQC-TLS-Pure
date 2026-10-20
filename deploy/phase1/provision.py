"""Explicit one-time P10 database/profile provisioner; never resets data."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
import stat
import string
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import PROJECT_ID, _pairs_no_duplicates, configure, configured_runtime, profile_paths

ACTOR_FILE = "actor.json"
_USERNAME_ALPHABET = string.ascii_lowercase + string.digits


def _read_actor(path: Path, *, profile: str) -> dict[str, str]:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("P10 actor credential file is symlinked")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096:
            raise RuntimeError("P10 actor credentials must be a mode-0600 single-link private regular file")
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise RuntimeError("P10 actor credentials exceed their fixed size limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("P10 actor credential file is malformed") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "project_id", "profile_id", "username", "password"}
        or value.get("schema_version") != "1.0.0"
        or value.get("project_id") != PROJECT_ID
        or value.get("profile_id") != profile
        or not isinstance(value.get("username"), str)
        or len(value["username"]) != 16
        or any(char not in _USERNAME_ALPHABET for char in value["username"])
        or not isinstance(value.get("password"), str)
        or not 32 <= len(value["password"]) <= 128
    ):
        raise RuntimeError("P10 actor credential schema or profile binding is invalid")
    return value


def _write_actor_once(path: Path, value: dict[str, str]) -> None:
    parent_info = path.parent.stat(follow_symlinks=False)
    if (
        path.parent.is_symlink()
        or path.parent.resolve(strict=True) != path.parent
        or not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_uid != os.getuid()
        or stat.S_IMODE(parent_info.st_mode) != 0o700
    ):
        raise RuntimeError("P10 actor credential parent must be an owned canonical mode-0700 directory")
    payload = (json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("P10 actor credentials did not retain their private file boundary")


def _new_actor(profile: str, username: str) -> dict[str, str]:
    return {
        "schema_version": "1.0.0",
        "project_id": PROJECT_ID,
        "profile_id": profile,
        "username": username,
        "password": secrets.token_urlsafe(36),
    }


async def _provision_database(paths: dict[str, Any], runtime_module) -> dict[str, Any]:
    from tortoise import Tortoise

    from app import fastapi_app
    from app.business.pqc import init_data as pqc_init_data
    from app.business.pqc.init_data import API_ROUTES
    from app.core.cache import refresh_all_cache
    from app.core.config import APP_SETTINGS
    from app.core.data_scope import DataScopeType
    from app.core.redis import close_redis, init_redis
    from app.system.api.utils import refresh_api_list
    from app.system.init_data import SYSTEM_INIT_DATA, init_menus, init_users
    from app.system.models import Menu, Role, User
    from app.system.security import verify_password
    from app.system.services.init_helper import _route_key_index, ensure_user

    if fastapi_app is None:
        raise RuntimeError("P10 real framework application is unavailable")
    mounted = _route_key_index()
    if any(mounted.get(key) != value for key, value in API_ROUTES.items()):
        raise RuntimeError("P10 API router is incomplete or differs from the reviewed route registry")

    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
    redis = None
    try:
        actor_path = paths["application"] / ACTOR_FILE
        actor_exists = actor_path.exists() or actor_path.is_symlink()
        actor = _read_actor(actor_path, profile=paths["profile_id"]) if actor_exists else None
        seed_users = SYSTEM_INIT_DATA["users"]
        seed_names = {seed["user_name"] for seed in seed_users}
        known_names = seed_names | ({actor["username"]} if actor is not None else set())
        existing_names = set(await User.all().limit(6).values_list("user_name", flat=True))
        if not existing_names.issubset(known_names):
            raise RuntimeError("P10 database contains an unowned user before official initialization")

        # Run the framework's original official seed sequence, including
        # R_SUPER behavior.  The known public seed passwords are immediately
        # replaced below, before this profile can start serving requests.
        await init_menus()
        await refresh_api_list()
        await init_users()
        await pqc_init_data.init()

        for seed in seed_users:
            private_password = secrets.token_urlsafe(36)
            await ensure_user(
                user_name=seed["user_name"],
                password=private_password,
                role_codes=list(seed["role_codes"]),
                reset_password=True,
            )
            seeded_user = await User.get(user_name=seed["user_name"])
            if verify_password("123456", seeded_user.password):
                raise RuntimeError("P10 stock seed password remained public after randomization")
            await seeded_user.fetch_related("by_user_roles")
            if {role.role_code for role in seeded_user.by_user_roles} != set(seed["role_codes"]):
                raise RuntimeError("P10 stock seed account roles differ from the official framework declaration")

        mounted_after = _route_key_index()
        if any(mounted_after.get(key) != value for key, value in API_ROUTES.items()):
            raise RuntimeError("P10 route registry changed while provisioning")
        role = await Role.get_or_none(role_code="R_PQC_OPERATOR")
        if role is None or role.data_scope != DataScopeType.self_ or role.status_type.value != "1":
            raise RuntimeError("P10 R_PQC_OPERATOR is missing, disabled, or not self-scoped")
        home = await role.by_role_home
        if home is None or home.route_name != "pqc_payment_workbench":
            raise RuntimeError("P10 operator role home route is not the approved workbench")
        await role.fetch_related("by_role_menus", "by_role_apis", "by_role_buttons")
        expected_menus = {"pqc", "pqc_payment_workbench", "pqc_dashboard_cockpit"}
        actual_menus = {menu.route_name for menu in role.by_role_menus}
        expected_apis = set(API_ROUTES.values())
        actual_apis = {(api.api_method.value, api.api_path) for api in role.by_role_apis}
        if actual_menus != expected_menus or actual_apis != expected_apis or list(role.by_role_buttons):
            raise RuntimeError("P10 operator role permissions differ from the exact reviewed menu/API set")
        for route_name in expected_menus:
            if not await Menu.filter(route_name=route_name).exists():
                raise RuntimeError("P10 approved menu route was not persisted")

        users = await User.all().limit(6).prefetch_related("by_user_roles")
        actual_names = {user.user_name for user in users}
        has_actor = actor is not None and await User.filter(user_name=actor["username"]).exists()
        expected_names = seed_names | ({actor["username"]} if has_actor else set())
        if actual_names != expected_names:
            raise RuntimeError("P10 user set differs from the stock seed accounts plus its owned actor")
        if actor_exists:
            actor_user = await User.get_or_none(user_name=actor["username"])
            if actor_user is not None and not verify_password(actor["password"], actor_user.password):
                raise RuntimeError("P10 actor password hash no longer matches the private credential record")
        else:
            username = None
            for _ in range(16):
                candidate = "".join(secrets.choice(_USERNAME_ALPHABET) for _ in range(16))
                if not await User.filter(user_name=candidate).exists():
                    username = candidate
                    break
            if username is None:
                raise RuntimeError("Could not allocate a fresh private P10 actor name")
            actor = _new_actor(paths["profile_id"], username)
            _write_actor_once(actor_path, actor)
        actor_created = not has_actor

        await ensure_user(
            user_name=actor["username"],
            password=actor["password"],
            role_codes=["R_PQC_OPERATOR"],
            nick_name="PQC Demo Operator",
            must_change_password=False,
            reset_password=False,
        )
        actor_user = await User.get(user_name=actor["username"]).prefetch_related("by_user_roles")
        if {role.role_code for role in actor_user.by_user_roles} != {"R_PQC_OPERATOR"} or actor_user.status_type.value != "1":
            raise RuntimeError("P10 actor did not retain exactly the enabled operator role")
        if not verify_password(actor["password"], actor_user.password):
            raise RuntimeError("P10 actor password changed during idempotent role provisioning")

        redis = await init_redis()
        await refresh_all_cache(redis)
        return {"status": "provisioned", "profile_id": paths["profile_id"], "actor_file": str(actor_path), "actor_created": actor_created}
    finally:
        if redis is not None:
            await close_redis(redis)
        await Tortoise.close_connections()


def provision() -> dict[str, Any]:
    paths = profile_paths()
    completion_path = paths["application"] / "p10-provisioned.json"
    if completion_path.exists() or completion_path.is_symlink():
        migration = paths["application"] / "migrations/app_system/0003_experiment_settings.py"
        if not migration.exists() and not migration.is_symlink():
            # Explicit provision is the migration entry; ordinary startup does
            # not migrate. Preserve the existing actor, seeds and business rows.
            configure(allow_unprovisioned=True)
            runtime_module = configured_runtime()
            if runtime_module.bank.status() != {"status": "stopped"}:
                raise RuntimeError("Stop the P10 application before its explicit migration")
            backup_path = _backup_upgrade_database(paths)
            runtime_module.initialize(demo_mode=True)
            configure()
            return {"status": "upgraded", "profile_id": paths["profile_id"], "actor_created": False, "backup": str(backup_path)}
        configure()
        return {"status": "already_provisioned", "profile_id": paths["profile_id"], "actor_created": False}

    configure(allow_unprovisioned=True)
    runtime_module = configured_runtime()
    if runtime_module.bank.status() != {"status": "stopped"}:
        raise RuntimeError("P10 provisioning requires its application process to be stopped")
    # Explicitly reuse the reviewed P07 initializer/migration path.  This is
    # the only place that applies the migration; normal API/worker startup
    # never migrates or resets a database.
    runtime_module.initialize(demo_mode=True)
    paths = configure(allow_unprovisioned=True)

    # Provision against the same real route graph as the future ASGI entrypoint;
    # no alternate app/router or test-only API surface is constructed.
    from worker.pqc.entrypoint import app as _real_pqc_app  # noqa: F401

    async def run() -> dict[str, Any]:
        return await _provision_database(paths, runtime_module)

    result = asyncio.run(run())
    completion = {
        "schema_version": "1.0.0",
        "project_id": PROJECT_ID,
        "profile_id": paths["profile_id"],
        "application": str(paths["application"]),
        "database": str(paths["database"]),
        "runs": str(paths["runs"]),
        "actor_file": str(paths["application"] / ACTOR_FILE),
        "seed_passwords": "randomized",
    }
    runtime_module.bank.write(completion_path, json.dumps(completion, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    # Never return or print the actor username/password; the mode-0600 actor
    # file is the one private handoff to the separately approved UI runner.
    return {"status": result["status"], "profile_id": result["profile_id"], "actor_created": result["actor_created"]}


def _backup_upgrade_database(paths: dict[str, Any]) -> Path:
    from . import lifecycle as life

    database = paths["database"]
    if database.parent != paths["application"] or database.resolve(strict=True) != database:
        raise RuntimeError("P10 migration database is outside its canonical profile")
    info = database.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("P10 migration database is not owned private data")
    backup_root = paths["application"] / "migration-backups"
    life._private_tree(backup_root, boundary=paths["application"])
    destination = backup_root / ("pre-0003-" + uuid4().hex + ".sqlite3")
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(descriptor)
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as source, sqlite3.connect(destination) as target:
        source.backup(target)
        if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("P10 migration backup failed its consistency check; retained for inspection")
    life._write_new_private(
        destination.with_suffix(".json"),
        {
            "profile_id": paths["profile_id"],
            "database": str(database),
            "backup": str(destination),
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            "quick_check": "ok",
            "migration": "0003_experiment_settings.py",
        },
    )
    return destination


def main() -> None:
    print(json.dumps(provision(), sort_keys=True))


if __name__ == "__main__":
    main()
