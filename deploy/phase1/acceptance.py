"""P10 manager-child action draft. Install only after root integration review.

The CLI has no path, host, port, profile, or command override.  It uses the
selected fixed ``main``/``clean`` profile from config.py and emits only a small
sanitized JSON observation.  ``SAFE``/``RESET`` are child-action outcomes, not
P10 gate PASS evidence.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
API_ORIGIN = "http://127.0.0.1:20999"
HEALTH_RECORD_NAME = "p10-health-check.json"
MAX_CONTROL_RESPONSE = 1024 * 1024
MAX_HEALTH_RUNS = 20
HEALTH_RUN_TIMEOUT_SECONDS = 300
STOP_TIMEOUT_SECONDS = 600
POLL_SECONDS = 1.25
NONTERMINAL_STATES = frozenset({"QUEUED", "PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"})
TERMINAL_STATES = frozenset({"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"})
HEALTH_CASES = (
    ("ecdsa", "p256-sha256", "tls-classical-v1"),
    ("ml-dsa", "65", "tls-hybrid-v1"),
)
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_HEALTH_ID_RE = re.compile(r"/api/v1/business/pqc/v1/runs/([0-9a-f-]{36})(?:/result)?\Z")
_FREEZE_RE = re.compile(r"/api/v1/business/pqc/v1/datasets/([0-9a-f-]{36})/freeze\Z")


class AcceptanceBlocked(RuntimeError):
    """Fixed, non-sensitive child-action refusal."""


class HealthPreparationPending(AcceptanceBlocked):
    """A prior health check must be explicitly retired by reset-demo."""

    reason_code = "HEALTH_CHECK_PREPARATION_PENDING_RESET_REQUIRED"


class Checks:
    """Count actual observations before returning a child-action summary."""

    def __init__(self) -> None:
        self.assertions = 0

    def require(self, condition: Any) -> None:
        self.assertions += 1
        if not condition:
            raise AcceptanceBlocked("a required P10 child observation failed")


class ReadOnlyPollPacer:
    """Enforce one shared fixed interval between control-plane polling GETs."""

    def __init__(self) -> None:
        self._next_at = time.monotonic()

    def wait(self) -> None:
        now = time.monotonic()
        if self._next_at > now:
            time.sleep(self._next_at - now)
        self._next_at = max(self._next_at, time.monotonic()) + POLL_SECONDS


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise AcceptanceBlocked("a fixed P10 JSON response contains duplicate members")
        value[key] = item
    return value


def _strict_json(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_strict_pairs,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("non-finite JSON number")),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise AcceptanceBlocked("a fixed P10 API/marker response is not strict JSON") from error
    if not isinstance(value, dict):
        raise AcceptanceBlocked("a fixed P10 API/marker response is not an object")
    return value


def _canonical_uuid(value: Any) -> str:
    if not isinstance(value, str) or not _UUID_RE.fullmatch(value):
        raise AcceptanceBlocked("a P10 API Run or Dataset ID is malformed")
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise AcceptanceBlocked("a P10 API Run or Dataset ID is malformed") from None
    return value


def _fixed_profile(*, for_stop: bool = False) -> tuple[Any, Any, dict[str, Any]]:
    """Bind the exact selected profile before importing app/ORM state."""
    from . import assets, config

    paths = config.configure(for_stop=for_stop)
    selected = paths.get("profile_id")
    if selected not in {"main", "clean"} or paths.get("project_id") != PROJECT_ID:
        raise AcceptanceBlocked("P10 profile selection does not match the fixed project")
    instance = assets.instance_config(selected, for_stop=True) if for_stop else assets.instance_config(selected)
    return config, instance, paths


def _actor_credentials(paths: dict[str, Any]) -> tuple[str, str]:
    from .provision import _read_actor

    actor_path = Path(paths["application"]) / "actor.json"
    actor = _read_actor(actor_path, profile=paths["profile_id"])
    username = actor.get("username")
    password = actor.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise AcceptanceBlocked("the fixed P10 actor credential file is invalid")
    actor.clear()
    return username, password


def _allowed_route(method: str, route: str, *, login: bool = False) -> bool:
    if method == "GET" and route == "/health" and not login:
        return True
    if login:
        return method == "POST" and route == "/api/v1/auth/login"
    if method == "GET" and route == "/api/v1/business/pqc/v1/capabilities":
        return True
    if method == "GET" and re.fullmatch(r"/api/v1/business/pqc/v1/experiments\?page=[1-9][0-9]{0,5}&page_size=100", route):
        return True
    experiment = re.fullmatch(r"/api/v1/business/pqc/v1/experiments/([0-9a-f-]{36})(/cancel)?", route)
    if experiment and _UUID_RE.fullmatch(experiment.group(1)):
        return method == ("POST" if experiment.group(2) else "GET")
    if method == "POST" and route == "/api/v1/business/pqc/v1/datasets/generate":
        return True
    if method == "GET" and re.fullmatch(r"/api/v1/business/pqc/v1/datasets/[0-9a-f-]{36}", route):
        return True
    if method == "POST" and _FREEZE_RE.fullmatch(route):
        return True
    if method == "POST" and route == "/api/v1/business/pqc/v1/runs":
        return True
    match = _HEALTH_ID_RE.fullmatch(route)
    if method == "GET" and match:
        return bool(_UUID_RE.fullmatch(match.group(1)))
    if method == "POST" and re.fullmatch(r"/api/v1/business/pqc/v1/runs/[0-9a-f-]{36}/cancel", route):
        return True
    return False


def _api_request(method: str, route: str, *, body: dict[str, Any] | None = None, token: str | None = None, login: bool = False, timeout: float = 10) -> tuple[int, dict[str, Any]]:
    if not _allowed_route(method, route, login=login):
        raise AcceptanceBlocked("a P10 child attempted an API route outside its fixed allowlist")
    if token is not None and (not isinstance(token, str) or not token or len(token) > 8192):
        raise AcceptanceBlocked("the ordinary P10 API login did not return a usable access token")
    payload = None if body is None else json.dumps(body, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(API_ORIGIN + route, data=payload, method=method, headers=headers)
    # Do not inherit a proxy for this fixed loopback control API.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            status = int(response.status)
            raw = response.read(MAX_CONTROL_RESPONSE + 1)
    except urllib.error.HTTPError as error:
        status = int(error.code)
        raw = error.read(MAX_CONTROL_RESPONSE + 1)
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise AcceptanceBlocked("the selected P10 loopback control API is unavailable") from error
    if len(raw) > MAX_CONTROL_RESPONSE:
        raise AcceptanceBlocked("the P10 control API exceeded its fixed response bound")
    return status, _strict_json(raw)


def _data(reply: tuple[int, dict[str, Any]]) -> dict[str, Any]:
    status, envelope = reply
    from tools.contracts.boundary import normalize_control
    from tools.contracts.errors import ContractError

    try:
        data = normalize_control(status, envelope)
    except ContractError as error:
        raise AcceptanceBlocked("the authenticated P10 control API rejected a required operation") from error
    if not isinstance(data, dict):
        raise AcceptanceBlocked("the authenticated P10 control API rejected a required operation")
    return data


def _wait_control_budget(paths: dict[str, Any]) -> None:
    """Wait for the existing rolling rate limits without changing Redis data."""
    from redis import Redis

    from worker.pqc import runtime

    from . import config

    profile = paths.get("profile_id")
    database = {"main": 12, "clean": 13}.get(profile)
    if database is None or paths.get("redis_database") != database:
        raise AcceptanceBlocked("the control request budget needs a fixed P10 profile")
    original = config._ORIGINAL_REDIS_URL or runtime.bank.redis_url()
    client = Redis.from_url(config._profile_redis_url(original, database), socket_timeout=5, socket_connect_timeout=5)
    deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + 63
    limits = (
        ("guard_core:rate_limit:rate:127.0.0.1", 90),
        ("guard_core:rate_limit:rate:127.0.0.1:/api/v1/auth/login", 5),
    )
    try:
        while True:
            remaining = 0.0
            for key, limit in limits:
                now = time.time()
                if client.zcount(key, now - 60, "+inf") >= limit:
                    oldest = client.zrangebyscore(key, now - 60, "+inf", start=0, num=1, withscores=True)
                    if oldest:
                        remaining = max(remaining, float(oldest[0][1]) + 60.25 - now)
            if remaining <= 0:
                return
            if remaining > 61 or time.clock_gettime(time.CLOCK_MONOTONIC_RAW) >= deadline:
                raise AcceptanceBlocked("the unchanged control rate limit window did not expire in time")
            time.sleep(min(remaining, 1.0))
    finally:
        client.close()


def _login(paths: dict[str, Any], checks: Checks) -> str:
    _wait_control_budget(paths)
    username, _password = _actor_credentials(paths)
    try:
        data = _data(_api_request("POST", "/api/v1/auth/login", body={"userName": username, "password": _password}, login=True))
    finally:
        username = ""
        _password = ""
    token = data.get("token")
    checks.require(isinstance(token, str) and 1 <= len(token) <= 8192)
    return token


def _check_live_owners(instance: Any) -> tuple[Any, Any]:
    from . import lifecycle
    from .manager import Api, Gateway

    api = Api()
    api_state = api.status(instance)
    if api_state.get("status") != "running" or not isinstance(api_state.get("identity"), dict):
        raise AcceptanceBlocked("the selected P10 API process is not the registered live owner")
    gateway = Gateway()
    tls_state = lifecycle.require_owned_tls_ports(gateway, instance)
    if tls_state.get("status") != "running" or set(tls_state.get("ports", ())) != {20443, 21443}:
        raise AcceptanceBlocked("both exact P05 TLS listeners are not owned by the selected project")
    return api, gateway


def _capability(capabilities: dict[str, Any], algorithm_id: str, parameter_set_id: str) -> dict[str, str]:
    records = capabilities.get("algorithms")
    if not isinstance(records, list):
        raise AcceptanceBlocked("the real authenticated capability route has no algorithm registry")
    matches: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("capability"), dict):
            continue
        capability = record["capability"]
        if capability.get("algorithm_id") == algorithm_id and capability.get("parameter_set_id") == parameter_set_id:
            matches.append(capability)
    if len(matches) != 1 or matches[0].get("available") is not True:
        raise AcceptanceBlocked("the required signature capability is not uniquely available")
    result = matches[0]
    implementation = result.get("implementation_id")
    if not isinstance(implementation, str) or not implementation:
        raise AcceptanceBlocked("the selected signature capability lacks its exact implementation ID")
    return {"algorithm_id": algorithm_id, "parameter_set_id": parameter_set_id, "implementation_id": implementation}


def _fingerprint(value: dict[str, Any]) -> str:
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _health_file_identity(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_uid,
        info.st_mode,
        info.st_nlink,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read_private_health_snapshot(path: Path, paths: dict[str, Any]) -> dict[str, Any] | None:
    if path.is_symlink():
        raise AcceptanceBlocked("the private P10 health record is symlinked")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise AcceptanceBlocked("the private P10 health record changed during open") from error
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536:
            raise AcceptanceBlocked("the private P10 health record has unsafe ownership or size")
        raw = os.read(descriptor, 65537)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if len(raw) > 65536:
        raise AcceptanceBlocked("the private P10 health record exceeds its size limit")
    if len(raw) != info.st_size or _health_file_identity(info) != _health_file_identity(after):
        raise AcceptanceBlocked("the private P10 health record changed during open")
    try:
        entry = path.stat(follow_symlinks=False)
    except OSError as error:
        raise AcceptanceBlocked("the private P10 health record changed during open") from error
    if _health_file_identity(entry) != _health_file_identity(info):
        raise AcceptanceBlocked("the private P10 health record changed during open")
    value = _strict_json(raw)
    if value.get("schema") != "P10_HEALTH_CHECK_1" or value.get("project_id") != PROJECT_ID or value.get("profile_id") != paths["profile_id"]:
        raise AcceptanceBlocked("the private P10 health record belongs to another project or profile")
    return {"record": value, "raw": raw, "identity": _health_file_identity(info)}


def _read_health_snapshot(paths: dict[str, Any]) -> dict[str, Any] | None:
    return _read_private_health_snapshot(Path(paths["application"]) / HEALTH_RECORD_NAME, paths)


def _read_health_record(paths: dict[str, Any]) -> dict[str, Any] | None:
    snapshot = _read_health_snapshot(paths)
    return None if snapshot is None else snapshot["record"]


def _health_marker_kind(record: dict[str, Any]) -> str | None:
    if record.get("state") == "PREPARING" and set(record) == {"schema", "project_id", "profile_id", "state"}:
        return "PREPARING"
    if record.get("state") != "READY" or set(record) != {"schema", "project_id", "profile_id", "state", "dataset_id", "dataset_digest", "runs"}:
        return None
    dataset_id = record.get("dataset_id")
    digest = record.get("dataset_digest")
    runs = record.get("runs")
    if (
        not isinstance(dataset_id, str)
        or not _UUID_RE.fullmatch(dataset_id)
        or str(UUID(dataset_id)) != dataset_id
        or not isinstance(digest, str)
        or not _SHA256_RE.fullmatch(digest)
        or not isinstance(runs, list)
        or len(runs) != 2
    ):
        return None
    run_ids: list[str] = []
    profiles: list[str] = []
    for run in runs:
        if not isinstance(run, dict) or set(run) != {"run_id", "tls_profile_id", "state", "result_sha256"}:
            return None
        run_id = run.get("run_id")
        profile_id = run.get("tls_profile_id")
        if (
            not isinstance(run_id, str)
            or not _UUID_RE.fullmatch(run_id)
            or str(UUID(run_id)) != run_id
            or not isinstance(profile_id, str)
            or profile_id not in {"tls-classical-v1", "tls-hybrid-v1"}
            or run.get("state") != "COMPLETED"
            or not isinstance(run.get("result_sha256"), str)
            or not _SHA256_RE.fullmatch(run["result_sha256"])
        ):
            return None
        run_ids.append(run_id)
        profiles.append(profile_id)
    if len(set(run_ids)) != 2 or set(profiles) != {"tls-classical-v1", "tls-hybrid-v1"}:
        return None
    return "READY"


def _generated_rows_snapshot(paths: dict[str, Any], record: dict[str, Any] | None) -> dict[str, Any]:
    """Capture only the selected actor's generated demo row IDs before reset."""
    import asyncio

    from tortoise import Tortoise

    from app.business.pqc.domain.service import GENERATOR_VERSION
    from app.core.config import APP_SETTINGS

    username, _password = _actor_credentials(paths)
    _password = ""
    marker_kind = None if record is None else _health_marker_kind(record)

    async def operation() -> dict[str, Any]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            from app.business.pqc.domain.models import Dataset, RunMetadata
            from app.system.models import User

            actor = await User.filter(user_name=username).first()
            if actor is None:
                raise AcceptanceBlocked("the fixed P10 actor is absent from its isolated database")
            owner_id = str(actor.id)
            dataset_ids = await Dataset.filter(owner_id=owner_id, generator_version=GENERATOR_VERSION).order_by("dataset_id").values_list("dataset_id", flat=True)
            if dataset_ids:
                run_ids = await RunMetadata.filter(owner_id=owner_id, dataset_id__in=dataset_ids).order_by("run_id").values_list("run_id", flat=True)
            else:
                run_ids = []

            safe_marker_refs = True
            if marker_kind == "READY":
                dataset_id = UUID(record["dataset_id"])
                dataset_row = await Dataset.get_or_none(dataset_id=dataset_id)
                if dataset_row is not None and (dataset_row.owner_id != owner_id or dataset_row.generator_version != GENERATOR_VERSION):
                    safe_marker_refs = False
                for item in record["runs"]:
                    run_row = await RunMetadata.get_or_none(run_id=UUID(item["run_id"]))
                    if run_row is not None and (run_row.owner_id != owner_id or run_row.dataset_id != dataset_id):
                        safe_marker_refs = False
            return {
                "owner_id": owner_id,
                "dataset_ids": tuple(str(value) for value in dataset_ids),
                "run_ids": tuple(str(value) for value in run_ids),
                "marker_kind": marker_kind,
                "marker_refs_safe": safe_marker_refs,
                "marker_dataset_id": record.get("dataset_id") if marker_kind == "READY" else None,
                "marker_run_ids": tuple(item["run_id"] for item in record["runs"]) if marker_kind == "READY" else (),
            }
        finally:
            await Tortoise.close_connections()

    try:
        snapshot = asyncio.run(operation())
        return snapshot
    finally:
        username = ""


def _generated_rows_removed(paths: dict[str, Any], before: dict[str, Any]) -> bool:
    """Confirm the pre-reset actor demo IDs and generated scope are now empty."""
    import asyncio

    from tortoise import Tortoise

    from app.business.pqc.domain.service import GENERATOR_VERSION
    from app.core.config import APP_SETTINGS

    username, _password = _actor_credentials(paths)
    _password = ""

    async def operation() -> bool:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            from app.business.pqc.domain.models import Dataset, RunMetadata
            from app.system.models import User

            actor = await User.filter(user_name=username).first()
            if actor is None or str(actor.id) != before["owner_id"]:
                return False
            owner_id = before["owner_id"]
            if await Dataset.filter(owner_id=owner_id, generator_version=GENERATOR_VERSION).count() != 0:
                return False
            dataset_ids = [UUID(value) for value in before["dataset_ids"]]
            run_ids = [UUID(value) for value in before["run_ids"]]
            if dataset_ids and await Dataset.filter(dataset_id__in=dataset_ids).count() != 0:
                return False
            if dataset_ids and await RunMetadata.filter(dataset_id__in=dataset_ids).count() != 0:
                return False
            if run_ids and await RunMetadata.filter(run_id__in=run_ids).count() != 0:
                return False
            if before["marker_kind"] == "READY" and before["marker_refs_safe"]:
                marker_dataset_id = UUID(before["marker_dataset_id"])
                marker_run_ids = [UUID(value) for value in before["marker_run_ids"]]
                if await Dataset.filter(dataset_id=marker_dataset_id).count() != 0:
                    return False
                if marker_run_ids and await RunMetadata.filter(run_id__in=marker_run_ids).count() != 0:
                    return False
            return True
        finally:
            await Tortoise.close_connections()

    try:
        return asyncio.run(operation())
    finally:
        username = ""


def _same_health_snapshot(left: dict[str, Any] | None, right: dict[str, Any] | None) -> bool:
    if left is None or right is None:
        return left is right
    return left["raw"] == right["raw"] and left["identity"] == right["identity"]


def _sync_health_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path.parent, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _restore_retired_health_file(retired: Path, original: Path) -> None:
    if not retired.exists() and not retired.is_symlink():
        return
    if original.exists() or original.is_symlink():
        raise AcceptanceBlocked("the P10 health marker changed during reset retirement")
    os.rename(retired, original)
    _sync_health_directory(original)


def _retire_health_record(
    paths: dict[str, Any],
    before: dict[str, Any] | None,
    *,
    allowed: bool,
    preserve_status: str = "PRESERVED_UNRECOGNIZED",
) -> str:
    path = Path(paths["application"]) / HEALTH_RECORD_NAME
    current = _read_health_snapshot(paths)
    if not _same_health_snapshot(before, current):
        raise AcceptanceBlocked("the P10 health marker changed during reset")
    if before is None:
        return "ABSENT"
    if not allowed:
        return preserve_status

    retired = path.with_name(f"{HEALTH_RECORD_NAME}.retired-{uuid4().hex}")
    if retired.exists() or retired.is_symlink():
        raise AcceptanceBlocked("the private P10 retirement path already exists")
    os.rename(path, retired)
    try:
        _sync_health_directory(path)
        moved = _read_private_health_snapshot(retired, paths)
        if not _same_health_snapshot(before, moved):
            _restore_retired_health_file(retired, path)
            raise AcceptanceBlocked("the P10 health marker changed during retirement")
        os.unlink(retired)
        _sync_health_directory(path)
        return "RETIRED"
    except BaseException:
        if retired.exists() or retired.is_symlink():
            _restore_retired_health_file(retired, path)
        raise


def _write_health_record(paths: dict[str, Any], value: dict[str, Any], *, create: bool) -> None:
    path = Path(paths["application"]) / HEALTH_RECORD_NAME
    raw = (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    if len(raw) > 65536:
        raise AcceptanceBlocked("the private P10 health record exceeds its size limit")
    if create:
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except OSError as error:
            raise AcceptanceBlocked("cannot create the one-time P10 health record") from error
        with os.fdopen(descriptor, "wb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise AcceptanceBlocked("the new P10 health record is not a private owned file")
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return

    current = _read_health_record(paths)
    if current is None or current.get("state") != "PREPARING" or set(current) != {"schema", "project_id", "profile_id", "state"}:
        raise AcceptanceBlocked("the P10 health record is not the expected preparation marker")
    temp = path.with_name(HEALTH_RECORD_NAME + ".next")
    try:
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise AcceptanceBlocked("cannot stage the final private P10 health record") from error
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        before = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != 0o600:
            raise AcceptanceBlocked("the P10 health record changed before atomic update")
        current_before_replace = _read_health_record(paths)
        if current_before_replace != current:
            raise AcceptanceBlocked("the P10 health record changed before atomic update")
        os.replace(temp, path)
    finally:
        if temp.exists() or temp.is_symlink():
            temp.unlink()


def _persisted_owner_rows(paths: dict[str, Any]) -> tuple[int, int]:
    """Read only the selected actor's row counts in its isolated P10 SQLite DB."""
    import asyncio

    from tortoise import Tortoise

    from app.core.config import APP_SETTINGS

    username, _password = _actor_credentials(paths)
    _password = ""

    async def operation() -> tuple[int, int]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            from app.business.pqc.domain.models import Dataset, RunMetadata
            from app.system.models import User

            actor = await User.filter(user_name=username).first()
            if actor is None:
                raise AcceptanceBlocked("the fixed P10 actor is absent from its isolated database")
            owner_id = str(actor.id)
            return (
                await RunMetadata.filter(owner_id=owner_id).count(),
                await Dataset.filter(owner_id=owner_id).count(),
            )
        finally:
            await Tortoise.close_connections()

    try:
        return asyncio.run(operation())
    finally:
        username = ""


def _assert_first_health_isolated(paths: dict[str, Any], checks: Checks) -> None:
    runs, datasets = _persisted_owner_rows(paths)
    checks.require(runs == 0)
    checks.require(datasets == 0)


def _run_result(
    token: str,
    run_id: str,
    *,
    deadline: float | None = None,
    poller: ReadOnlyPollPacer | None = None,
) -> dict[str, Any]:
    active_poller = poller or ReadOnlyPollPacer()
    if deadline is not None:
        latest: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            active_poller.wait()
            latest = _data(_api_request("GET", f"/api/v1/business/pqc/v1/runs/{run_id}", token=token))
            state = latest.get("state")
            if state in TERMINAL_STATES:
                break
            if state not in NONTERMINAL_STATES:
                raise AcceptanceBlocked("the P10 health Run has an unknown persisted state")
        if not isinstance(latest, dict) or latest.get("state") not in TERMINAL_STATES:
            raise AcceptanceBlocked("the P10 health Run did not reach a terminal state before its fixed deadline")
    active_poller.wait()
    result = _data(_api_request("GET", f"/api/v1/business/pqc/v1/runs/{run_id}/result", token=token))
    return result


def _validate_health_result(checks: Checks, result: dict[str, Any], run: dict[str, Any], dataset: dict[str, Any]) -> str:
    checks.require(result.get("run_id") == run["run_id"])
    checks.require(result.get("state") == "COMPLETED")
    config = result.get("config")
    checks.require(isinstance(config, dict) and config.get("dataset_id") == dataset["dataset_id"])
    checks.require(isinstance(config, dict) and config.get("dataset_digest") == dataset["dataset_digest"])
    checks.require(isinstance(config, dict) and config.get("tls_profile_id") == run["tls_profile_id"])
    counts = result.get("counts")
    checks.require(isinstance(counts, dict) and counts.get("accepted") == 1)
    checks.require(isinstance(counts, dict) and counts.get("total") == 1 and counts.get("duplicate_attempts") == 0)
    checks.require(isinstance(counts, dict) and all(counts.get(key, 0) == 0 for key in ("rejected", "not_sent", "unknown", "pending")))
    attempts = result.get("attempts")
    checks.require(isinstance(attempts, list) and len(attempts) == 1)
    checks.require(bool(attempts) and attempts[0].get("state") == "CONFIRMED")
    items = result.get("items")
    checks.require(isinstance(items, list) and len(items) == 1 and items[0].get("state") == "ACCEPTED")
    return _fingerprint(result)


def _health_check() -> dict[str, Any]:
    checks = Checks()
    config_module, instance, paths = _fixed_profile()
    api, _gateway = _check_live_owners(instance)
    checks.require(api.status(instance).get("status") == "running")
    token = _login(paths, checks)
    try:
        record = _read_health_record(paths)
        if record is not None and record.get("state") == "PREPARING":
            if _health_marker_kind(record) == "PREPARING":
                raise HealthPreparationPending("reset-demo is required before retrying the P10 health check")
            raise AcceptanceBlocked("the P10 health preparation record has an unrecognized shape")
        capabilities = _data(_api_request("GET", "/api/v1/business/pqc/v1/capabilities", token=token))
        checks.require(isinstance(capabilities.get("algorithms"), list))
        profiles = capabilities.get("tls_profiles")
        checks.require(isinstance(profiles, list) and {item.get("id") for item in profiles if isinstance(item, dict)} >= {"tls-classical-v1", "tls-hybrid-v1"})
        expected_algorithms = (
            _capability(capabilities, "ecdsa", "p256-sha256"),
            _capability(capabilities, "ml-dsa", "65"),
        )

        if record is None:
            _assert_first_health_isolated(paths, checks)
            preparing = {
                "schema": "P10_HEALTH_CHECK_1",
                "project_id": PROJECT_ID,
                "profile_id": paths["profile_id"],
                "state": "PREPARING",
            }
            _write_health_record(paths, preparing, create=True)
            draft = _data(
                _api_request(
                    "POST",
                    "/api/v1/business/pqc/v1/datasets/generate",
                    body={"n": 1, "seed": 0xA10C0DE},
                    token=token,
                )
            )
            dataset_id = _canonical_uuid(draft.get("dataset_id"))
            checks.require(draft.get("state") == "DRAFT" and isinstance(draft.get("items"), list) and len(draft["items"]) == 1)
            frozen = _data(_api_request("POST", f"/api/v1/business/pqc/v1/datasets/{dataset_id}/freeze", token=token))
            digest = frozen.get("dataset_digest")
            checks.require(frozen.get("state") == "FROZEN" and frozen.get("dataset_id") == dataset_id and isinstance(digest, str) and bool(_SHA256_RE.fullmatch(digest)))
            dataset = _data(_api_request("GET", f"/api/v1/business/pqc/v1/datasets/{dataset_id}", token=token))
            checks.require(dataset.get("dataset_digest") == digest and len(dataset.get("items", [])) == 1)

            saved_runs: list[dict[str, Any]] = []
            saved_results: list[dict[str, Any]] = []
            poller = ReadOnlyPollPacer()
            for algorithm, (algorithm_id, parameter_set_id, tls_profile_id) in zip(expected_algorithms, HEALTH_CASES, strict=True):
                checks.require(algorithm.get("algorithm_id") == algorithm_id and algorithm.get("parameter_set_id") == parameter_set_id)
                create_body = {
                    "datasetId": dataset_id,
                    "algorithm": {
                        "algorithmId": algorithm["algorithm_id"],
                        "parameterSetId": algorithm["parameter_set_id"],
                        "implementationId": algorithm["implementation_id"],
                    },
                    "tlsProfileId": tls_profile_id,
                    "packetSize": 1,
                }
                run = _data(_api_request("POST", "/api/v1/business/pqc/v1/runs", body=create_body, token=token))
                run_id = _canonical_uuid(run.get("run_id"))
                checks.require(run.get("state") == "QUEUED")
                checks.require(run.get("config", {}).get("dataset_digest") == digest)
                checks.require(run.get("config", {}).get("tls_profile_id") == tls_profile_id)
                deadline = time.monotonic() + HEALTH_RUN_TIMEOUT_SECONDS
                result = _run_result(token, run_id, deadline=deadline, poller=poller)
                fingerprint = _validate_health_result(checks, result, {"run_id": run_id, "tls_profile_id": tls_profile_id}, frozen)
                saved_runs.append({"run_id": run_id, "tls_profile_id": tls_profile_id, "state": "COMPLETED", "result_sha256": fingerprint})
                saved_results.append(result)

            final_record = {
                "schema": "P10_HEALTH_CHECK_1",
                "project_id": PROJECT_ID,
                "profile_id": paths["profile_id"],
                "state": "READY",
                "dataset_id": dataset_id,
                "dataset_digest": digest,
                "runs": saved_runs,
            }
            _write_health_record(paths, final_record, create=False)
            results = saved_results
            run_rows = saved_runs
        else:
            checks.require(record.get("state") == "READY")
            checks.require(set(record) == {"schema", "project_id", "profile_id", "state", "dataset_id", "dataset_digest", "runs"})
            dataset_id = _canonical_uuid(record.get("dataset_id"))
            digest = record.get("dataset_digest")
            checks.require(isinstance(digest, str) and bool(_SHA256_RE.fullmatch(digest)))
            checks.require(isinstance(record.get("runs"), list) and len(record["runs"]) == 2)
            dataset = _data(_api_request("GET", f"/api/v1/business/pqc/v1/datasets/{dataset_id}", token=token))
            checks.require(dataset.get("state") == "FROZEN" and dataset.get("dataset_digest") == digest and len(dataset.get("items", [])) == 1)
            results = []
            run_rows = record["runs"]
            poller = ReadOnlyPollPacer()
            for expected, (_, _, profile_id) in zip(run_rows, HEALTH_CASES, strict=True):
                run_id = _canonical_uuid(expected.get("run_id"))
                checks.require(expected.get("tls_profile_id") == profile_id and expected.get("state") == "COMPLETED")
                result = _run_result(token, run_id, poller=poller)
                current_fingerprint = _validate_health_result(checks, result, {"run_id": run_id, "tls_profile_id": profile_id}, dataset)
                checks.require(current_fingerprint == expected.get("result_sha256"))
                results.append(result)
        checks.require({item["tls_profile_id"] for item in run_rows} == {"tls-classical-v1", "tls-hybrid-v1"})
        checks.require(len({item["run_id"] for item in run_rows}) == 2)
        return {
            "status": "SAFE",
            "assertions": checks.assertions,
            "profile_id": paths["profile_id"],
            "run_ids": [item["run_id"] for item in run_rows],
            "dataset_id": dataset_id,
            "dataset_digest": digest,
            "tls_profiles_observed": [item["tls_profile_id"] for item in run_rows],
            "terminal_states": [item.get("state") for item in results],
            "history_checked": record is not None,
            "private_values_emitted": False,
        }
    finally:
        token = ""


def _owned_nonterminal_runs(paths: dict[str, Any]) -> list[str]:
    import asyncio

    from tortoise import Tortoise

    from app.core.config import APP_SETTINGS

    username, _password = _actor_credentials(paths)
    _password = ""

    async def operation() -> list[str]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            from app.business.pqc.domain.models import RunMetadata
            from app.system.models import User

            actor = await User.filter(user_name=username).first()
            if actor is None:
                raise AcceptanceBlocked("the fixed P10 actor is absent from its isolated database")
            values = await RunMetadata.filter(owner_id=str(actor.id), state__in=sorted(NONTERMINAL_STATES)).order_by("created_at", "run_id").limit(MAX_HEALTH_RUNS + 1).values_list("run_id", flat=True)
            if len(values) > MAX_HEALTH_RUNS:
                raise AcceptanceBlocked("too many nonterminal P10 Runs for the bounded safe-stop action")
            return sorted(_canonical_uuid(str(value)) for value in values)
        finally:
            await Tortoise.close_connections()

    try:
        return asyncio.run(operation())
    finally:
        username = ""


def _prepare_stop() -> dict[str, Any]:
    checks = Checks()
    _config, instance, paths = _fixed_profile(for_stop=True)
    from . import lifecycle
    from .manager import Api, Gateway

    api_state = Api().status(instance)
    # Stop must also work after an owned API or TLS child has exited and its
    # exact records have been retired by the parent. Health checks still require
    # every listener; cancellation itself needs only the authenticated API.
    Gateway().status(instance)
    if api_state.get("status") == "stopped":
        lifecycle._assert_port_free(20999)
        app_owner = instance.application_root / "process.json"
        checks.require(not app_owner.exists() and not app_owner.is_symlink())
        _prove_idle_without_api()
        return {"status": "SAFE", "safe_to_stop": True, "profile_id": paths["profile_id"], "assertions": checks.assertions, "idle_without_api": True}
    checks.require(api_state.get("status") == "running")

    async def close_experiment_admission() -> None:
        from tortoise import Tortoise

        from app.business.pqc.experiments.admission import set_accepting
        from app.utils import APP_SETTINGS

        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            await set_accepting(False)
        finally:
            await Tortoise.close_connections()

    import asyncio

    asyncio.run(close_experiment_admission())
    token = _login(paths, checks)
    try:
        # Cancel durable Groups first: a PLANNED-only group has no RunMetadata.
        # Use the same authenticated operator API as the ordinary stop flow.
        group_ids = []
        page = 1
        while True:
            groups = _data(_api_request("GET", f"/api/v1/business/pqc/v1/experiments?page={page}&page_size=100", token=token))
            for group in groups["items"]:
                if group["status"] not in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "PARTIAL_FAILED", "CANCELLED", "PARTIAL_CANCELLED"}:
                    group_ids.append(group["experiment_id"])
                    _data(_api_request("POST", f"/api/v1/business/pqc/v1/experiments/{group['experiment_id']}/cancel", token=token))
            if page * 100 >= groups["total"]:
                break
            page += 1
        run_ids = _owned_nonterminal_runs(paths)
        checks.require(len(run_ids) <= MAX_HEALTH_RUNS)
        states: dict[str, str] = {}
        for run_id in run_ids:
            current = _data(_api_request("GET", f"/api/v1/business/pqc/v1/runs/{run_id}", token=token))
            checks.require(current.get("run_id") == run_id)
            state = current.get("state")
            if state in TERMINAL_STATES:
                states[run_id] = state
                continue
            checks.require(state in NONTERMINAL_STATES)
            cancelled = _data(_api_request("POST", f"/api/v1/business/pqc/v1/runs/{run_id}/cancel", token=token))
            checks.require(cancelled.get("run_id") == run_id)
            states[run_id] = str(cancelled.get("state"))

        deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
        remaining = set(run_ids)
        poller = ReadOnlyPollPacer()
        while remaining and time.monotonic() < deadline:
            for run_id in tuple(sorted(remaining)):
                poller.wait()
                current = _data(_api_request("GET", f"/api/v1/business/pqc/v1/runs/{run_id}", token=token))
                checks.require(current.get("run_id") == run_id)
                state = current.get("state")
                if state in TERMINAL_STATES:
                    states[run_id] = state
                    remaining.remove(run_id)
                elif state not in NONTERMINAL_STATES:
                    raise AcceptanceBlocked("a selected P10 Run entered an unknown lifecycle state")
        checks.require(not remaining)
        still_nonterminal = _owned_nonterminal_runs(paths)
        checks.require(not still_nonterminal)
        for group_id in group_ids:
            current = _data(_api_request("GET", f"/api/v1/business/pqc/v1/experiments/{group_id}", token=token))
            checks.require(current["status"] in {"CANCELLED", "COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "PARTIAL_FAILED", "PARTIAL_CANCELLED"})
        # life.stop_release_services consumes this exact boolean before it may
        # stop the registered worker/API. Nothing here signals a process.
        return {
            "status": "SAFE",
            "assertions": checks.assertions,
            "profile_id": paths["profile_id"],
            "safe_to_stop": True,
            "cancelled_or_observed_run_count": len(run_ids),
            "terminal_states": sorted(set(states.values())),
            "run_ids": run_ids,
            "api_cancellation_via_authenticated_route": True,
        }
    finally:
        token = ""


def _prove_idle_without_api() -> None:
    """Close legacy admission and inspect only bounded lifecycle predicates."""
    import asyncio

    async def operation() -> None:
        from tortoise import Tortoise

        from app.business.pqc.domain.models import ExperimentCase, RunMetadata
        from app.business.pqc.experiments.admission import set_accepting
        from app.utils import APP_SETTINGS

        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            await set_accepting(False)
            # EXISTS selects a constant with LIMIT 1, never business payloads.
            active_run = await RunMetadata.exclude(state__in=sorted(TERMINAL_STATES)).exists()
            pending_case = await ExperimentCase.exclude(phase__in=["READY", "CANCELLED"]).exists()
            missing_run = await ExperimentCase.filter(phase="READY", run_id=None).exists()
            if active_run or pending_case or missing_run:
                raise AcceptanceBlocked("API is absent and legacy work is not terminal; preserving recovery state")
        finally:
            await Tortoise.close_connections()

    asyncio.run(operation())


def _demo() -> dict[str, Any]:
    checks = Checks()
    _config, _instance, paths = _fixed_profile()
    from .offline_demo import run_complete_offline_browser_demo

    # Bind the release demo to identities from the real authenticated
    # capabilities route.  The demo browser independently checks the same
    # registry response before it uses these exact implementation triples.
    token = _login(paths, checks)
    try:
        capabilities = _data(_api_request("GET", "/api/v1/business/pqc/v1/capabilities", token=token))
        checks.require(isinstance(capabilities.get("algorithms"), list))
        classical = _capability(capabilities, "ecdsa", "p256-sha256")
        pqc = _capability(capabilities, "ml-dsa", "65")
    finally:
        token = ""
    demo_plan = {
        "dataset_seed_100": 0x50313031,
        "dataset_seed_1000": 0x50313032,
        "classical_algorithm": classical,
        "pqc_algorithm": pqc,
    }
    observed = run_complete_offline_browser_demo({**paths, "demo_plan": demo_plan})
    checks.require(observed.get("status") == "OBSERVED")
    checks.require(observed.get("formal_pass") is False)
    checks.require(observed.get("all_real_run_counts_match_database") is True)
    checks.require(observed.get("distinct_run_keys_proven_by_public_context") is True)
    checks.require(observed.get("historical_gets_left_result_acceptance_attempts_unchanged") is True)
    run_ids = observed.get("run_ids")
    dataset_ids = observed.get("dataset_ids")
    checks.require(isinstance(run_ids, list) and len(run_ids) == 3 and len(set(run_ids)) == 3)
    checks.require(isinstance(dataset_ids, list) and len(dataset_ids) == 2 and len(set(dataset_ids)) == 2)
    projection = observed.get("g04_projection")
    projection_sha256 = observed.get("g04_projection_sha256")
    checks.require(
        isinstance(projection, dict)
        and projection.get("schema") == "P10_G04_SANITIZED_OBSERVATION_1"
        and projection.get("formal_pass") is False
        and projection.get("run_ids") == run_ids
        and _fingerprint(projection) == projection_sha256
    )
    return {
        "status": "SAFE",
        "assertions": checks.assertions,
        "profile_id": paths["profile_id"],
        "observation_status": "OBSERVED",
        "run_ids": run_ids,
        "dataset_ids": dataset_ids,
        "all_real_run_counts_match_database": observed["all_real_run_counts_match_database"],
        "distinct_run_keys_proven_by_public_context": observed["distinct_run_keys_proven_by_public_context"],
        "historical_gets_left_result_acceptance_attempts_unchanged": observed["historical_gets_left_result_acceptance_attempts_unchanged"],
        "actual_db_result_reconciliation": True,
        "g04_projection": projection,
        "g04_projection_sha256": projection_sha256,
        "private_values_emitted": False,
    }


def _reset_demo(*, yes_test_data: bool) -> dict[str, Any]:
    if yes_test_data is not True:
        raise AcceptanceBlocked("reset-demo requires the fixed explicit confirmation")
    checks = Checks()
    config_module, instance, paths = _fixed_profile()
    checks.require(os.environ.get("DEMO_MODE") == "true")
    from . import lifecycle
    from .manager import Api, Gateway

    api = Api()
    checks.require(api.status(instance).get("status") == "stopped")
    worker_owner = lifecycle._owner_path(instance, "serial-worker")
    checks.require(not worker_owner.exists() and not worker_owner.is_symlink())
    gateway = Gateway()
    tls_before = lifecycle.require_owned_tls_ports(gateway, instance)
    checks.require(tls_before.get("status") == "running")
    marker_path = config_module._gateway().RUNTIME / config_module.MARKER_NAME
    marker_before = config_module._read_private_json(marker_path, boundary=config_module._gateway().RUNTIME)
    lock_path = config_module._gateway().RUNTIME / "p10-control" / "deployment.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        lock_info = os.fstat(lock_fd)
        checks.require(stat.S_ISREG(lock_info.st_mode) and lock_info.st_uid == os.getuid() and lock_info.st_nlink == 1 and stat.S_IMODE(lock_info.st_mode) == 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_held_before = True
        else:
            lock_held_before = False
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)
    checks.require(lock_held_before)

    health_before = _read_health_snapshot(paths)
    health_record = None if health_before is None else health_before["record"]
    health_kind = None if health_record is None else _health_marker_kind(health_record)
    demo_rows_before = _generated_rows_snapshot(paths, health_record)

    from .reset import reset

    result = reset()
    checks.require(result.get("status") == "reset")
    checks.require(result.get("profile_id") == paths["profile_id"])
    counts = {key: value for key, value in result.items() if key in {"runs", "datasets", "run_directories"}}
    checks.require(set(counts) == {"runs", "datasets", "run_directories"})
    checks.require(all(type(value) is int and value >= 0 for value in counts.values()))
    checks.require(_generated_rows_removed(paths, demo_rows_before))
    if health_kind in {"PREPARING", "READY"} and demo_rows_before["marker_refs_safe"]:
        health_retirement = _retire_health_record(paths, health_before, allowed=True)
        checks.require(health_retirement == "RETIRED")
    elif health_kind in {"PREPARING", "READY"}:
        health_retirement = _retire_health_record(
            paths,
            health_before,
            allowed=False,
            preserve_status="PRESERVED_EXTERNAL_REFERENCE",
        )
        checks.require(health_retirement == "PRESERVED_EXTERNAL_REFERENCE")
    else:
        health_retirement = _retire_health_record(paths, health_before, allowed=False)
        checks.require(health_retirement in {"ABSENT", "PRESERVED_UNRECOGNIZED"})
    tls_after = lifecycle.require_owned_tls_ports(gateway, instance)
    checks.require(tls_after.get("status") == "running" and tls_after.get("identity") == tls_before.get("identity"))
    marker_after = config_module._read_private_json(marker_path, boundary=config_module._gateway().RUNTIME)
    checks.require(marker_after == marker_before)
    # The deployment manager's lock remains held by the parent because this
    # child can only pass config.configure() while descended from its identity.
    checks.require(config_module.configure() == paths)
    checks.require(api.status(instance).get("status") == "stopped")
    checks.require(not worker_owner.exists() and not worker_owner.is_symlink())
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_held_after = True
        else:
            lock_held_after = False
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)
    checks.require(lock_held_after)
    return {
        "status": "RESET",
        "assertions": checks.assertions,
        "profile_id": paths["profile_id"],
        "reset_status": "reset",
        "removed_counts": counts,
        "health_record_retirement": health_retirement,
        "tls_gateway_preserved": True,
        "manager_marker_preserved": True,
    }


def execute(action: str, *, yes_test_data: bool = False) -> dict[str, Any]:
    actions = {
        "health-check": _health_check,
        "prepare-stop": _prepare_stop,
        "demo": _demo,
    }
    if action == "reset-demo":
        result = _reset_demo(yes_test_data=yes_test_data)
    else:
        if yes_test_data:
            raise AcceptanceBlocked("the fixed reset confirmation applies only to reset-demo")
        function = actions.get(action)
        if function is None:
            raise AcceptanceBlocked("the manager child action is outside the fixed P10 set")
        result = function()
    if not isinstance(result, dict) or type(result.get("assertions")) is not int or result["assertions"] < 1:
        raise AcceptanceBlocked("the P10 child action returned no actual positive observations")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Fixed P10 manager child actions")
    parser.add_argument("action", choices=("health-check", "prepare-stop", "demo", "reset-demo"))
    parser.add_argument("--yes-test-data", action="store_true")
    arguments = parser.parse_args()
    if arguments.action == "reset-demo" and arguments.yes_test_data is not True:
        parser.error("reset-demo requires --yes-test-data")
    if arguments.action != "reset-demo" and arguments.yes_test_data:
        parser.error("--yes-test-data is valid only for reset-demo")
    try:
        result = execute(arguments.action, yes_test_data=arguments.yes_test_data)
    except HealthPreparationPending as error:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "error_type": type(error).__name__,
                    "reason_code": error.reason_code,
                },
                separators=(",", ":"),
            )
        )
        raise SystemExit(2) from None
    except Exception as error:
        # No exception text, credentials, HTTP bodies, or paths leave the child.
        from .gates import _exception_diagnostic, _repo_root

        print(json.dumps({"status": "BLOCKED", "error_type": type(error).__name__, "diagnostic": _exception_diagnostic(error, _repo_root())}, separators=(",", ":")))
        raise SystemExit(2) from None
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
