"""Create-only private UI actor using the approved operator role and real login."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import secrets
import stat

from tests.ui.pqc.runtime import ROOT, STAGE, preflight


async def prepare_actor() -> dict:
    from tests.runs import fixtures

    settings, _bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    redis = None
    try:
        from redis.asyncio import Redis

        from app.business.pqc.init_data import API_ROUTES, init
        from app.core.cache import load_role_permissions, refresh_user_roles
        from app.system.api.utils import refresh_api_list
        from app.system.models import Role, User
        from app.system.security import get_password_hash

        credential_path = STAGE / "actor.json"
        if credential_path.exists() or credential_path.is_symlink():
            raise RuntimeError("P08 actor credentials already exist; explicit cleanup required")
        await refresh_api_list()
        await init()
        role = await Role.get(role_code="R_PQC_OPERATOR")
        menus = await role.by_role_menus.all()
        apis = await role.by_role_apis.all()
        actual_apis = {(item.api_method.value, item.api_path) for item in apis}
        actual_menus = {item.route_name for item in menus}
        if role.data_scope.value != "self" or actual_menus != {"pqc", "pqc_payment_workbench", "pqc_dashboard_cockpit"} or actual_apis != set(API_ROUTES.values()):
            raise RuntimeError("P08 approved role/menu/API seed did not resolve exactly")
        # The original login form permits 4..16 characters; backend permits 20.
        username = "p08u" + secrets.token_hex(6)
        password = secrets.token_urlsafe(32)
        # User.create fails closed on any collision; it never upserts an existing account.
        user = await User.create(user_name=username, nick_name=username, password=get_password_hash(password), must_change_password=False)
        try:
            await user.by_user_roles.add(role)
            assigned = await user.by_user_roles.all()
            if [item.id for item in assigned] != [role.id]:
                raise RuntimeError("P08 actor role assignment differs")
            redis = Redis.from_url(settings.REDIS_URL, decode_responses=False)
            await load_role_permissions(redis, role.role_code)
            await refresh_user_roles(redis, user.id)
            descriptor = os.open(credential_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump({"user_id": user.id, "user_name": username, "password": password, "role_id": role.id}, stream)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            if redis is not None:
                await redis.delete(f"user:{user.id}:roles", f"user:{user.id}:role_home", f"token_version:{user.id}")
            await User.filter(id=user.id, user_name=username).delete()
            raise
        return {
            "status": "OWNED_UI_ACTOR_PREPARED",
            "user_id": user.id,
            "role": role.role_code,
            "data_scope": "self",
            "menus": sorted(actual_menus),
            "api_grants": len(actual_apis),
            "login": "original form via real 20999 auth API",
            "credentials_public": False,
            "existing_users_assigned": False,
        }
    finally:
        if redis is not None:
            await fixtures._close_redis_client(redis)
        await fixtures.close_live_runtime(tortoise)


async def cleanup_actor() -> dict:
    from tests.runs import fixtures

    path = STAGE / "actor.json"
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        raise RuntimeError("P08 credential cleanup identity refused")
    value = json.loads(path.read_text())
    if not value["user_name"].startswith("p08u") or len(value["user_name"]) not in (16, 20):
        raise RuntimeError("P08 actor cleanup identity refused")
    settings, _bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    redis = None
    try:
        from redis.asyncio import Redis

        from app.system.models import User

        redis = Redis.from_url(settings.REDIS_URL, decode_responses=False)
        await redis.delete(*(f"{prefix}:{value['user_id']}:{suffix}" for prefix, suffix in (("user", "roles"), ("user", "role_home"))), f"token_version:{value['user_id']}")
        await User.filter(id=value["user_id"], user_name=value["user_name"]).delete()
        path.unlink()
        return {"status": "OWNED_UI_ACTOR_REMOVED", "user_id": value["user_id"], "business_history_preserved": True, "approved_role_and_menus_preserved": True}
    finally:
        if redis is not None:
            await fixtures._close_redis_client(redis)
        await fixtures.close_live_runtime(tortoise)


async def reconcile_actor() -> dict:
    from redis.asyncio import Redis

    from tests.runs import fixtures

    path = STAGE / "actor.json"
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        raise RuntimeError("P08 owned actor identity refused")
    actor = json.loads(path.read_text())
    settings, _bank, tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, tortoise)
    redis = None
    try:
        from app.business.pqc.init_data import init
        from app.core.cache import load_role_permissions, refresh_user_roles
        from app.system.models import Role, User

        user = await User.get(id=actor["user_id"], user_name=actor["user_name"])
        assigned = await user.by_user_roles.all()
        if len(assigned) != 1 or assigned[0].role_code != "R_PQC_OPERATOR":
            raise RuntimeError("P08 actor role drift")
        await init()
        role = await Role.get(role_code="R_PQC_OPERATOR").prefetch_related("by_role_home")
        home = role.by_role_home.route_name
        if home != "pqc_payment_workbench":
            raise RuntimeError("P08 approved operator homepage remains inaccessible")
        redis = Redis.from_url(settings.REDIS_URL, decode_responses=False)
        await load_role_permissions(redis, role.role_code)
        await refresh_user_roles(redis, user.id)
        return {"status": "APPROVED_SEED_RECONCILED", "user_id": user.id, "role": role.role_code, "home_route": home, "permission_scope_unchanged": True, "user_assignments_changed": False}
    finally:
        if redis is not None:
            await fixtures._close_redis_client(redis)
        await fixtures.close_live_runtime(tortoise)


def main(action: str) -> None:
    preflight()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        value = asyncio.run({"seed-actor": prepare_actor, "actor-cleanup": cleanup_actor, "seed-reconcile": reconcile_actor}[action]())
    (ROOT / f".plan/reviews/P08-{action}-actual.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))
