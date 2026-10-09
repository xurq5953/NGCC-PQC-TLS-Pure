"""Live P07 gate fixtures: owned ORM identities, real JWTs, and fixed control API."""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import re
import secrets
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
CONTROL_ORIGIN = "http://127.0.0.1:20999/api/v1/business/pqc/v1"
MAX_CONTROL_RESPONSE = 2 * 1024 * 1024
CONTROL_TIMEOUT_SECONDS = 20
UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
CONTROL_RATE_CAPACITY = 2
CONTROL_RATE_REFILL_PER_SECOND = 0.8  # 48/minute, leaving at least half of the Guard budget for the CLI.
CONTROL_RESERVED_SLOT_TTL_SECONDS = 10.0
CONTROL_RATE_WAIT_SLICE_SECONDS = 0.1
LIVE_ACTOR_TOKEN_LIFETIME = timedelta(minutes=60)
LIVE_ACTOR_ISSUED_AT_MARGIN = timedelta(seconds=5)


class GateSetupError(RuntimeError):
    """A safe, non-secret setup or HTTP failure category."""


async def _close_redis_client(client: Any) -> None:
    """Close a Redis client using the API shared with this framework version."""
    closer = getattr(client, "close", None)
    if not callable(closer):
        closer = getattr(client, "aclose", None)
    if not callable(closer):
        raise GateSetupError("REDIS_CLOSE_UNAVAILABLE")
    try:
        result = closer()
        if inspect.isawaitable(result):
            await result
    except Exception:
        raise GateSetupError("REDIS_CLOSE_FAILED") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


class _ReservedControlSlot:
    """One precharged, single-use permit for a concurrent control request."""

    def __init__(self, issuer: object, expires_at: float):
        self._issuer = issuer
        self._expires_at = expires_at
        self._consumed = False
        self._lock = threading.Lock()


class _ControlRequestBudget:
    """Process-local token bucket for actual control HTTP requests."""

    def __init__(
        self,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._issuer = object()
        self._tokens = float(CONTROL_RATE_CAPACITY)
        self._updated_at = monotonic()

    def reserve_slots(self, count: int = 1) -> tuple[_ReservedControlSlot, ...]:
        if type(count) is not int or not 1 <= count <= CONTROL_RATE_CAPACITY:
            raise GateSetupError("CONTROL_RATE_RESERVATION_INVALID")
        while True:
            wait_seconds = 0.0
            with self._lock:
                now = self._monotonic()
                elapsed = max(0.0, now - self._updated_at)
                self._tokens = min(
                    float(CONTROL_RATE_CAPACITY),
                    self._tokens + elapsed * CONTROL_RATE_REFILL_PER_SECOND,
                )
                self._updated_at = now
                if self._tokens >= count:
                    self._tokens -= count
                    expires_at = now + CONTROL_RESERVED_SLOT_TTL_SECONDS
                    return tuple(_ReservedControlSlot(self._issuer, expires_at) for _ in range(count))
                wait_seconds = (count - self._tokens) / CONTROL_RATE_REFILL_PER_SECOND
            self._sleep(min(wait_seconds, CONTROL_RATE_WAIT_SLICE_SECONDS))

    def consume_reserved(self, slot: _ReservedControlSlot) -> None:
        if not isinstance(slot, _ReservedControlSlot) or slot._issuer is not self._issuer:
            raise GateSetupError("CONTROL_RATE_SLOT_UNKNOWN")
        with slot._lock:
            if slot._consumed:
                raise GateSetupError("CONTROL_RATE_SLOT_REUSED")
            if self._monotonic() >= slot._expires_at:
                slot._consumed = True
                raise GateSetupError("CONTROL_RATE_SLOT_EXPIRED")
            slot._consumed = True

    def acquire(self) -> None:
        self.reserve_slots(1)


_CONTROL_REQUEST_BUDGET = _ControlRequestBudget()


def reserve_control_slots(count: int = 1) -> tuple[_ReservedControlSlot, ...]:
    """Atomically precharge one or two test HTTP request slots."""
    return _CONTROL_REQUEST_BUDGET.reserve_slots(count)


def _private_directory(path: Path, boundary: Path | None = None) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise GateSetupError("PRIVATE_DIRECTORY_PATH")
    if boundary is not None and not path.is_relative_to(boundary):
        raise GateSetupError("PRIVATE_DIRECTORY_BOUNDARY")
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise GateSetupError("PRIVATE_DIRECTORY_MODE")


def _private_file(path: Path, boundary: Path, *, maximum: int) -> bytes:
    if path.is_symlink() or path.resolve(strict=True) != path or not path.is_relative_to(boundary):
        raise GateSetupError("PRIVATE_FILE_PATH")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid() or opened.st_nlink != 1 or stat.S_IMODE(opened.st_mode) != 0o600 or opened.st_size > maximum:
            raise GateSetupError("PRIVATE_FILE_MODE")
        content = os.read(descriptor, maximum + 1)
        if len(content) > maximum:
            raise GateSetupError("PRIVATE_FILE_SIZE")
        return content
    finally:
        os.close(descriptor)


def _strict_json(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise GateSetupError("DUPLICATE_JSON_MEMBER")
            value[key] = item
        return value

    try:
        return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(GateSetupError("NONFINITE_JSON")))
    except GateSetupError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise GateSetupError("INVALID_JSON") from None


def configure_live_runtime() -> tuple[Any, Any, Any]:
    """Bind ORM imports to the already-owned P07 application without migration/reset."""
    from worker.pqc.runtime import configure

    configure()

    runtime_spec = importlib.util.spec_from_file_location("p07_live_gate_bank_runtime", ROOT / "deploy/pqfin-tls/bank_runtime.py")
    if runtime_spec is None or runtime_spec.loader is None:
        raise GateSetupError("LIVE_RUNTIME_LOADER")
    bank_runtime = importlib.util.module_from_spec(runtime_spec)
    runtime_spec.loader.exec_module(bank_runtime)
    return _load_live_components(bank_runtime)


def _load_live_components(bank_runtime: Any) -> tuple[Any, Any, Any]:
    from tortoise import Tortoise

    from app.utils import APP_SETTINGS
    from worker.pqc.entrypoint import app as _registered_app  # noqa: F401

    lock = _strict_json((ROOT / ".plan/environment.lock.json").read_bytes())
    binding = _strict_json((ROOT / ".plan/repo_binding.local.json").read_bytes())
    runtime_root = Path(lock.get("runtime_data_root", ""))
    if (
        lock.get("runtime_kind") != "wsl"
        or binding.get("runtime_kind") != "wsl"
        or binding.get("wsl_distro") != "Ubuntu-24.04"
        or binding.get("runtime_repo_root") != str(ROOT)
        or lock.get("runtime_repo_root") != str(ROOT)
        or binding.get("runtime_data_root") != str(runtime_root)
        or not runtime_root.is_absolute()
        or str(runtime_root).startswith("/mnt/")
    ):
        raise GateSetupError("FROZEN_RUNTIME_BINDING")
    _private_directory(runtime_root)
    application_root = bank_runtime.APPLICATION
    _private_directory(application_root, runtime_root)
    database = application_root / "application.sqlite3"
    if database.is_symlink() or not database.is_file() or database.resolve() != database:
        raise GateSetupError("LIVE_DATABASE_UNAVAILABLE")
    database_info = database.stat(follow_symlinks=False)
    if database_info.st_uid != os.getuid() or stat.S_IMODE(database_info.st_mode) != 0o600:
        raise GateSetupError("LIVE_DATABASE_MODE")
    if Path(APP_SETTINGS.BASE_DIR) != application_root:
        raise GateSetupError("LIVE_APPLICATION_BINDING")
    redis = urlsplit(APP_SETTINGS.REDIS_URL)
    if redis.scheme != "redis" or redis.hostname != "127.0.0.1" or redis.port != 16379 or redis.path != "/14":
        raise GateSetupError("LIVE_GUARD_REDIS_BINDING")
    return APP_SETTINGS, bank_runtime, Tortoise


async def open_live_database(APP_SETTINGS: Any, Tortoise: Any) -> None:
    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)


@dataclass(frozen=True)
class Reply:
    status: int
    body: dict[str, Any]


def _allowed_control_route(method: str, route: str) -> bool:
    import re

    if method == "GET" and route == "/capabilities":
        return True
    if method == "POST" and route == "/datasets/generate":
        return True
    if method == "POST" and re.fullmatch(rf"/datasets/{UUID_PATTERN}/freeze", route):
        return True
    if method == "GET" and re.fullmatch(rf"/datasets/{UUID_PATTERN}", route):
        return True
    if method == "POST" and route == "/runs":
        return True
    if method == "GET" and re.fullmatch(
        rf"/runs/{UUID_PATTERN}(?:/result|/items(?:\?page=[1-9][0-9]*&page_size=(?:[1-9]|[1-9][0-9]|100))?|/events\?after_seq=[0-9]+&limit=(?:[1-9]|[1-9][0-9]{{0,2}}))?", route
    ):
        return True
    if method == "POST" and re.fullmatch(rf"/runs/{UUID_PATTERN}/cancel", route):
        return True
    if method == "GET" and re.fullmatch(rf"/runs/{UUID_PATTERN}/artifacts", route):
        return True
    # Seven exact resources plus the two fixed live negative probes. Keep the
    # negative probes on the actual HTTP boundary rather than rejecting locally.
    if method == "GET" and re.fullmatch(rf"/runs/{UUID_PATTERN}/artifacts/(?:config|result|experiment|context|keygen|sign|observations|private-key|\.\.%2Fsecrets%2Fprivate-key)", route):
        return True
    return False


def control_request(
    method: str,
    route: str,
    token: str,
    body: dict[str, Any] | None = None,
    *,
    _reserved_slot: _ReservedControlSlot | None = None,
) -> Reply:
    """Use bounded stdlib urllib against the one fixed P07 localhost API."""
    if method not in {"GET", "POST"} or not _allowed_control_route(method, route):
        raise GateSetupError("CONTROL_ROUTE_NOT_ALLOWED")
    payload = None if body is None else json.dumps(body, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    request = Request(
        CONTROL_ORIGIN + route,
        data=payload,
        method=method,
        headers={
            "Accept": "application/json",
            "Authorization": "Bearer " + token,
            **({"Content-Type": "application/json"} if payload is not None else {}),
        },
    )
    if _reserved_slot is None:
        _CONTROL_REQUEST_BUDGET.acquire()
    else:
        _CONTROL_REQUEST_BUDGET.consume_reserved(_reserved_slot)
    try:
        with _OPENER.open(request, timeout=CONTROL_TIMEOUT_SECONDS) as response:
            status = response.status
            raw = response.read(MAX_CONTROL_RESPONSE + 1)
    except HTTPError as error:
        status = int(error.code)
        raw = error.read(MAX_CONTROL_RESPONSE + 1)
    except (URLError, OSError, TimeoutError):
        raise GateSetupError("CONTROL_API_UNAVAILABLE") from None
    if len(raw) > MAX_CONTROL_RESPONSE:
        raise GateSetupError("CONTROL_RESPONSE_LIMIT")
    body_value = _strict_json(raw)
    if not isinstance(body_value, dict):
        raise GateSetupError("CONTROL_RESPONSE_SHAPE")
    return Reply(status, body_value)


def require_success(reply: Reply) -> Any:
    from tools.contracts.boundary import normalize_control

    try:
        return normalize_control(reply.status, reply.body)
    except Exception:
        category = "CONTROL_API_REJECTED"
        if type(reply.status) is int and 100 <= reply.status <= 599:
            category += f"_HTTP_{reply.status}"
            response_code = reply.body.get("code")
            if isinstance(response_code, str) and re.fullmatch(r"[0-9]{4}", response_code) and response_code != "0000":
                category += f"_CODE_{response_code}"
        raise GateSetupError(category) from None


def gate_error(reply: Reply) -> tuple[str | None, str | None]:
    code = reply.body.get("code")
    data = reply.body.get("data")
    error_code = data.get("errorCode") if isinstance(data, dict) else None
    return (code if isinstance(code, str) else None, error_code if isinstance(error_code, str) else None)


@dataclass
class LiveActor:
    suffix: str
    user_id: int
    user_name: str
    token: str = field(repr=False)
    denied_token: str = field(repr=False)
    foreign_token: str = field(repr=False)
    api_names: tuple[str, ...]
    token_directory: Path
    token_path: Path
    token_bytes: bytes = field(repr=False)
    role_code: str
    denied_role_code: str
    _token_paths: list[Path]
    cleanup_users: list[tuple[int, str]]
    cleanup_roles: list[tuple[int, str]]
    cleanup_menus: list[tuple[int, str]]

    def request(
        self,
        method: str,
        route: str,
        body: dict[str, Any] | None = None,
        *,
        _reserved_slot: _ReservedControlSlot | None = None,
    ) -> Reply:
        return control_request(method, route, self.token, body, _reserved_slot=_reserved_slot)

    def success(self, method: str, route: str, body: dict[str, Any] | None = None) -> Any:
        return require_success(self.request(method, route, body))

    def remove_tokens(self) -> None:
        for path in self._token_paths:
            try:
                info = path.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1:
                    path.unlink()
            except FileNotFoundError:
                pass


async def create_live_actor(api_names: tuple[str, ...], *, include_denied: bool = False) -> LiveActor:
    """Create a collision-checked actor and clean only its nonce-owned rows on failure."""
    from app.system.models import Menu, Role, User

    suffix = ""
    for _ in range(8):
        candidate = uuid4().hex[:12]
        route_name = "p07-home-" + candidate
        route_path = "/p07-private/" + candidate
        role_code = "p07r" + candidate
        denied_role_code = "p07d" + candidate
        user_names = ("p07u" + candidate, "p07f" + candidate, "p07d" + candidate)
        role_names = ("P07r" + candidate, "P07d" + candidate)
        if (
            not await Menu.filter(route_name=route_name).exists()
            and not await Menu.filter(route_path=route_path).exists()
            and not await Role.filter(role_code__in=(role_code, denied_role_code)).exists()
            and not await Role.filter(role_name__in=role_names).exists()
            and not await User.filter(user_name__in=user_names).exists()
        ):
            suffix = candidate
            break
    if not suffix:
        raise GateSetupError("LIVE_ACTOR_IDENTITY_COLLISION")
    try:
        return await _create_live_actor_for_suffix(api_names, suffix, include_denied=include_denied)
    except Exception:
        await _cleanup_partial_live_identity(suffix)
        raise


async def _create_live_actor_for_suffix(
    api_names: tuple[str, ...],
    suffix: str,
    *,
    include_denied: bool,
) -> LiveActor:
    """Create new owned user/role rows through init_helper and mint real FastSoy JWTs."""
    from app.core.cache import (
        get_role_apis,
        get_role_button_codes,
        get_role_menu_ids,
        get_user_role_codes,
        get_user_role_home,
        load_role_permissions,
        refresh_user_roles,
    )
    from app.core.data_scope import DataScopeType
    from app.system.models import Api, Menu, Role, StatusType
    from app.system.schemas.login import JWTPayload
    from app.system.security import create_access_token
    from app.system.services.init_helper import ensure_menu, ensure_role, ensure_user

    route_name = "p07-home-" + suffix
    route_path = "/p07-private/" + suffix
    role_code = "p07r" + suffix
    denied_role_code = "p07d" + suffix
    user_name = "p07u" + suffix
    denied_user_name = "p07d" + suffix
    foreign_user_name = "p07f" + suffix
    await ensure_menu(
        menu_name="P07 test " + suffix[:8],
        route_name=route_name,
        route_path=route_path,
        menu_type="2",
        constant=False,
    )

    await ensure_role(
        role_name="P07r" + suffix,
        role_code=role_code,
        home_route=route_name,
        data_scope=DataScopeType.self_,
        menus=[route_name],
        apis=list(api_names),
    )
    role = await Role.get(role_code=role_code)
    granted = await role.by_role_apis.all()
    expected_routes: set[tuple[str, str]] = set()
    from fastapi.routing import APIRoute

    from app import fastapi_app

    route_index: dict[str, tuple[str, str]] = {}
    for route in fastapi_app.routes:
        if isinstance(route, APIRoute) and route.include_in_schema and route.name:
            methods = sorted(method.lower() for method in route.methods if method.lower() not in {"head", "options"})
            if methods:
                route_index[route.name] = (methods[0], route.path_format)
    for name in api_names:
        if name not in route_index:
            raise GateSetupError("P07_ROUTE_REGISTRY_INCOMPLETE")
        expected_routes.add(route_index[name])
    granted_routes = {(item.api_method.value.lower(), item.api_path) for item in granted}
    if not expected_routes <= granted_routes:
        raise GateSetupError("P07_ROLE_GRANT_INCOMPLETE")
    for method, path in expected_routes:
        if not await Api.filter(api_method=method, api_path=path).exists():
            raise GateSetupError("P07_API_REGISTRY_INCOMPLETE")

    password = secrets.token_urlsafe(24)
    user = await ensure_user(user_name=user_name, password=password, role_codes=[role_code], nick_name=user_name)
    foreign = await ensure_user(user_name=foreign_user_name, password=secrets.token_urlsafe(24), role_codes=[role_code], nick_name=foreign_user_name)
    denied_token = ""
    denied = None
    denied_role = None
    if include_denied:
        await ensure_role(
            role_name="P07d" + suffix,
            role_code=denied_role_code,
            home_route=route_name,
            data_scope=DataScopeType.self_,
            menus=[],
            apis=[],
        )
        denied = await ensure_user(user_name=denied_user_name, password=secrets.token_urlsafe(24), role_codes=[denied_role_code], nick_name=denied_user_name)
        denied_role = await Role.get(role_code=denied_role_code)
        denied_token = _token_for(denied, create_access_token, JWTPayload)

    # The framework's ensure_* helpers reconcile database rows but do not
    # refresh these Redis authorization caches. Assert the actual DB role links
    # first, then populate only the collision-checked P07 identities.
    user_assignments = [(user, role_code), (foreign, role_code)]
    if denied is not None:
        user_assignments.append((denied, denied_role_code))
    for assigned_user, expected_role_code in user_assignments:
        await assigned_user.fetch_related("by_user_roles")
        db_role_codes = {linked_role.role_code for linked_role in assigned_user.by_user_roles if linked_role.status_type == StatusType.enable}
        if db_role_codes != {expected_role_code}:
            raise GateSetupError("P07_ACTOR_DB_ROLE_GRANT")

    role_records = [role] + ([denied_role] if denied_role is not None else [])
    database_role_cache: dict[str, dict[str, Any]] = {}
    for role_record in role_records:
        await role_record.fetch_related("by_role_menus", "by_role_apis", "by_role_buttons")
        code = role_record.role_code
        database_role_cache[code] = {
            "menu_ids": {int(menu_record.id) for menu_record in role_record.by_role_menus},
            "api_specs": {(api.api_method.value.lower(), api.api_path, api.status_type.value) for api in role_record.by_role_apis},
            "button_codes": {button.button_code for button in role_record.by_role_buttons},
            "data_scope": role_record.data_scope.value if hasattr(role_record.data_scope, "value") else str(role_record.data_scope),
        }

    from redis.asyncio import Redis

    from app.utils import APP_SETTINGS

    redis = Redis.from_url(APP_SETTINGS.REDIS_URL, decode_responses=False)
    try:
        for role_code_to_cache in database_role_cache:
            await load_role_permissions(redis, role_code=role_code_to_cache)
        for assigned_user, _expected_role_code in user_assignments:
            await refresh_user_roles(redis, int(assigned_user.id))

        for role_code_to_check, expected_cache in database_role_cache.items():
            role_keys = (
                f"role:{role_code_to_check}:menus",
                f"role:{role_code_to_check}:apis",
                f"role:{role_code_to_check}:buttons",
                f"role:{role_code_to_check}:data_scope",
            )
            if await redis.exists(*role_keys) != len(role_keys):
                raise GateSetupError("P07_ROLE_CACHE_MISSING")
            cached_menu_ids = set(await get_role_menu_ids(redis, role_code_to_check))
            cached_api_specs = {(item.get("method", "").lower(), item.get("path"), item.get("status")) for item in await get_role_apis(redis, role_code_to_check) if isinstance(item, dict)}
            cached_button_codes = set(await get_role_button_codes(redis, role_code_to_check))
            raw_scope = await redis.get(f"role:{role_code_to_check}:data_scope")
            cached_scope = raw_scope.decode("utf-8", errors="strict") if isinstance(raw_scope, bytes) else raw_scope
            if (
                cached_menu_ids != expected_cache["menu_ids"]
                or cached_api_specs != expected_cache["api_specs"]
                or cached_button_codes != expected_cache["button_codes"]
                or cached_scope != expected_cache["data_scope"]
            ):
                raise GateSetupError("P07_ROLE_CACHE_MISMATCH")

        for assigned_user, expected_role_code in user_assignments:
            user_id = int(assigned_user.id)
            user_keys = (f"user:{user_id}:roles", f"user:{user_id}:role_home")
            if await redis.exists(*user_keys) != len(user_keys):
                raise GateSetupError("P07_USER_ROLE_CACHE_MISSING")
            if set(await get_user_role_codes(redis, user_id)) != {expected_role_code}:
                raise GateSetupError("P07_USER_ROLE_CACHE_MISMATCH")
            if await get_user_role_home(redis, user_id) != route_name:
                raise GateSetupError("P07_USER_ROLE_HOME_CACHE_MISMATCH")
    finally:
        await _close_redis_client(redis)

    token = _token_for(user, create_access_token, JWTPayload)
    foreign_token = _token_for(foreign, create_access_token, JWTPayload)
    from profiles.tls.gateway import RUNTIME

    token_directory = RUNTIME / "gate-jwts"
    if not token_directory.exists():
        token_directory.mkdir(mode=0o700)
    _private_directory(token_directory, RUNTIME)
    token_path = token_directory / ("p07-" + suffix + ".jwt")
    token_bytes = token.encode("ascii") + b"\n"
    descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        target.write(token_bytes)
        target.flush()
        os.fsync(target.fileno())
    info = token_path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        raise GateSetupError("JWT_FILE_MODE")
    cleanup_roles = [(int(role.id), role.role_code)]
    if denied_role is not None:
        cleanup_roles.append((int(denied_role.id), denied_role.role_code))
    menu = await Menu.get(route_name=route_name)
    return LiveActor(
        suffix=suffix,
        user_id=int(user.id),
        user_name=user.user_name,
        token=token,
        denied_token=denied_token,
        foreign_token=foreign_token,
        api_names=api_names,
        token_directory=token_directory,
        token_path=token_path,
        token_bytes=token_bytes,
        role_code=role_code,
        denied_role_code=denied_role_code,
        _token_paths=[token_path],
        cleanup_users=[(int(user.id), user.user_name), (int(foreign.id), foreign.user_name)] + ([(int(denied.id), denied.user_name)] if denied is not None else []),
        cleanup_roles=cleanup_roles,
        cleanup_menus=[(int(menu.id), menu.route_name)],
    )


async def _cleanup_partial_live_identity(suffix: str) -> None:
    """Remove only exact nonce-derived rows if actor setup stops before returning."""
    from redis.asyncio import Redis

    from app.system.models import Menu, Role, User
    from app.utils import APP_SETTINGS

    user_names = ("p07u" + suffix, "p07f" + suffix, "p07d" + suffix)
    role_codes = ("p07r" + suffix, "p07d" + suffix)
    role_names = ("P07r" + suffix, "P07d" + suffix)
    route_name = "p07-home-" + suffix
    route_path = "/p07-private/" + suffix
    menu_name = "P07 test " + suffix[:8]
    users = await User.filter(user_name__in=user_names)
    roles = []
    for role_code, role_name in zip(role_codes, role_names, strict=True):
        role = await Role.filter(role_code=role_code, role_name=role_name).first()
        if role is not None:
            roles.append(role)
    menus = await Menu.filter(route_name=route_name, route_path=route_path, menu_name=menu_name)

    redis = Redis.from_url(APP_SETTINGS.REDIS_URL, decode_responses=False)
    try:
        keys = [key for user in users for key in (f"user:{user.id}:roles", f"user:{user.id}:role_home", f"token_version:{user.id}")]
        keys.extend(
            key
            for role in roles
            for key in (
                f"role:{role.role_code}:menus",
                f"role:{role.role_code}:apis",
                f"role:{role.role_code}:buttons",
                f"role:{role.role_code}:data_scope",
            )
        )
        if keys:
            await redis.delete(*keys)
    finally:
        await _close_redis_client(redis)

    for user in users:
        await User.filter(id=int(user.id), user_name=user.user_name).delete()
    for role in roles:
        await Role.filter(id=int(role.id), role_code=role.role_code, role_name=role.role_name).delete()
    for menu in menus:
        await Menu.filter(id=int(menu.id), route_name=menu.route_name, menu_name=menu.menu_name).delete()

    from profiles.tls.gateway import RUNTIME

    token_path = RUNTIME / "gate-jwts" / ("p07-" + suffix + ".jwt")
    try:
        info = token_path.stat(follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600:
            token_path.unlink()
    except FileNotFoundError:
        pass


def _token_for(user: Any, create_access_token: Any, payload_type: Any) -> str:
    now = datetime.now(timezone.utc)
    return create_access_token(
        data=payload_type(
            data={
                "userId": int(user.id),
                "userName": user.user_name,
                "tokenType": "accessToken",
                "tokenVersion": int(getattr(user, "token_version", 0)),
            },
            # The WSL wall clock can move between minting and the API process's decode.
            # Backdate only owned test tokens; production verification remains strict.
            iat=now - LIVE_ACTOR_ISSUED_AT_MARGIN,
            exp=now + LIVE_ACTOR_TOKEN_LIFETIME,
        )
    )


async def close_live_runtime(Tortoise: Any) -> None:
    await Tortoise.close_connections()


async def cleanup_live_actor(actor: LiveActor, APP_SETTINGS: Any) -> None:
    """Remove only the exact hidden RBAC/user rows created for this gate."""
    from redis.asyncio import Redis

    from app.system.models import Menu, Role, User

    redis = Redis.from_url(APP_SETTINGS.REDIS_URL, decode_responses=False)
    try:
        keys = [f"user:{user_id}:roles" for user_id, _ in actor.cleanup_users]
        keys.extend(f"user:{user_id}:role_home" for user_id, _ in actor.cleanup_users)
        keys.extend(f"token_version:{user_id}" for user_id, _ in actor.cleanup_users)
        for _, role_code in actor.cleanup_roles:
            keys.extend((
                f"role:{role_code}:menus",
                f"role:{role_code}:apis",
                f"role:{role_code}:buttons",
                f"role:{role_code}:data_scope",
            ))
        if keys:
            await redis.delete(*keys)
    finally:
        await _close_redis_client(redis)

    for user_id, user_name in actor.cleanup_users:
        await User.filter(id=user_id, user_name=user_name).delete()
    for role_id, role_code in actor.cleanup_roles:
        await Role.filter(id=role_id, role_code=role_code).delete()
    for menu_id, route_name in actor.cleanup_menus:
        await Menu.filter(id=menu_id, route_name=route_name).delete()
    actor.remove_tokens()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_proc_identity(pid: int) -> dict[str, Any] | None:
    proc = Path("/proc") / str(pid)
    try:
        stat_line = (proc / "stat").read_text(encoding="ascii")
        fields = stat_line[stat_line.rfind(")") + 2 :].split()
        if not fields or fields[0] == "Z":
            return None
        cmdline = (proc / "cmdline").read_bytes()
        return {
            "pid": pid,
            "pgid": int(fields[2]),
            "start_time": fields[19],
            "uid": proc.stat().st_uid,
            "command_sha256": hashlib.sha256(cmdline).hexdigest(),
        }
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, IndexError):
        return None


def live_process_groups() -> set[int]:
    groups: set[int] = set()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            raw = (proc / "stat").read_text(encoding="ascii")
            fields = raw[raw.rfind(")") + 2 :].split()
            if fields[0] != "Z":
                groups.add(int(fields[2]))
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, IndexError):
            continue
    return groups
