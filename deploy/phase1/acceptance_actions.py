"""Fixed manager child actions used by P10 gates.

The persistent manager registers these names in its closed allowlist and
dispatch table. Each operation binds the
current manager-owned ``main``/``clean`` profile; none accepts a path, DB URL,
Run ID, command, or caller-provided profile argument.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z")
_MAX = 2 * 1024 * 1024


class ActionBlocked(RuntimeError):
    """Fixed diagnostic class; errors never include credentials or DB values."""


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ActionBlocked("fixed P10 input contains duplicate JSON fields")
        result[key] = value
    return result


def _json(raw: bytes, *, maximum: int = _MAX) -> Any:
    if len(raw) > maximum:
        raise ActionBlocked("fixed P10 input exceeds its bounded size")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("nonfinite")))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise ActionBlocked("fixed P10 input is not strict JSON") from None


def _private_file(path: Path, *, maximum: int = _MAX) -> bytes:
    before = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != 0o600 or before.st_size > maximum:
        raise ActionBlocked("fixed P10 private input has invalid ownership, mode, type, or size")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ActionBlocked("fixed P10 private input changed while opening")
        raw = bytearray()
        while block := os.read(fd, min(1024 * 1024, maximum + 1 - len(raw))):
            raw.extend(block)
            if len(raw) > maximum:
                raise ActionBlocked("fixed P10 private input exceeds its bound")
        return bytes(raw)
    finally:
        os.close(fd)


def _write_private(path: Path, value: Any) -> None:
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
    if len(raw) > 65536:
        raise ActionBlocked("fixed P10 sentinel record exceeds its bound")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise ActionBlocked("new P10 sentinel record is not a private single-link file")
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _fixed() -> tuple[Any, dict[str, Any], Any]:
    from .config import PROJECT_ID as CONFIG_PROJECT_ID
    from .config import configure, configured_runtime

    if CONFIG_PROJECT_ID != PROJECT_ID:
        raise ActionBlocked("P10 module project binding changed")
    paths = configure()
    if paths.get("project_id") != PROJECT_ID or paths.get("profile_id") not in {"main", "clean"}:
        raise ActionBlocked("P10 action is not bound to one fixed manager profile")
    return configure, paths, configured_runtime()


def _actor(paths: dict[str, Any]) -> tuple[str, str]:
    from .provision import _read_actor

    value = _read_actor(Path(paths["application"]) / "actor.json", profile=paths["profile_id"])
    username, password = value["username"], value["password"]
    value.clear()
    return username, password


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


async def _users_projection() -> list[dict[str, Any]]:
    from app.system.init_data import SYSTEM_INIT_DATA
    from app.system.models import User

    names = sorted(seed["user_name"] for seed in SYSTEM_INIT_DATA["users"])
    rows = await User.filter(user_name__in=names).prefetch_related("by_user_roles").order_by("user_name")
    if {row.user_name for row in rows} != set(names):
        raise ActionBlocked("the isolated database no longer has exactly its official default-account names")
    return [
        {
            "user_name": row.user_name,
            "user_id": int(row.id),
            "status": row.status_type.value,
            "role_codes": sorted(role.role_code for role in row.by_user_roles),
        }
        for row in rows
    ]


async def _expected_items(owner_id: str, seed: int, count: int) -> list[dict[str, Any]]:
    from .reset import _expected_generated_items

    return await _expected_generated_items(owner_id, seed, count)


async def reset_sentinel_seed() -> dict[str, Any]:
    """Create/reuse one deterministic foreign-owner synthetic Dataset sentinel."""
    _configure, paths, _runtime = _fixed()
    if paths["profile_id"] != "clean":
        raise ActionBlocked("reset sentinels are restricted to the isolated clean profile")
    from tortoise import Tortoise

    from app.business.pqc.domain.models import Dataset, PaymentItem
    from app.business.pqc.domain.service import GENERATOR_VERSION
    from app.core.config import APP_SETTINGS
    from app.system.models import User
    from tools.contracts.canonical_encoding import encode_dataset

    username, _password = _actor(paths)
    _password = ""
    marker_path = Path(paths["application"]) / "p10-reset-foreign-sentinel.json"
    sentinel_id = uuid5(UUID(PROJECT_ID), "P10/reset/foreign-dataset/clean")
    seed = 0xA10F05E5

    async def operation() -> tuple[dict[str, Any], bool, int]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            verified = 0
            actor = await User.get_or_none(user_name=username)
            if actor is None:
                raise ActionBlocked("private clean-profile actor is missing")
            verified += 1
            defaults = await _users_projection()
            candidates = [row for row in defaults if row["user_name"] != username]
            if not candidates:
                raise ActionBlocked("no official default account is available for the foreign-data sentinel")
            verified += 1
            foreign_id = str(candidates[0]["user_id"])
            items = await _expected_items(foreign_id, seed, 2)
            if len(items) != 2:
                raise ActionBlocked("production generator did not return the exact sentinel item count")
            verified += 1
            encoded = encode_dataset(items)
            digest = hashlib.sha256(encoded).hexdigest()
            existing = await Dataset.get_or_none(dataset_id=sentinel_id)
            reused = existing is not None
            if existing is None:
                await Dataset.create(
                    dataset_id=sentinel_id,
                    owner_id=foreign_id,
                    state="FROZEN",
                    generator_version=GENERATOR_VERSION,
                    seed=seed,
                    currency="CNY",
                    dataset_digest=digest,
                    frozen_bytes=encoded,
                )
                for item in items:
                    await PaymentItem.create(dataset_id=sentinel_id, **item)
                existing = await Dataset.get(dataset_id=sentinel_id)
            rows = await PaymentItem.filter(dataset_id=sentinel_id).order_by("payment_id").values("payment_id", "payer_id", "payee_id", "amount_fen", "currency", "purpose")
            if (
                str(existing.dataset_id) != str(sentinel_id)
                or existing.owner_id != foreign_id
                or existing.generator_version != GENERATOR_VERSION
                or existing.seed != seed
                or existing.state != "FROZEN"
                or existing.dataset_digest != digest
                or existing.frozen_bytes != encoded
                or rows != items
            ):
                raise ActionBlocked("the fixed foreign synthetic Dataset sentinel differs from production generator output")
            verified += 1
            value = {
                "schema": "P10_RESET_FOREIGN_SENTINEL_1",
                "project_id": PROJECT_ID,
                "profile_id": "clean",
                "foreign_owner_id": foreign_id,
                "dataset_id": str(sentinel_id),
                "dataset_digest": digest,
                "generator_version": GENERATOR_VERSION,
                "seed": seed,
                "item_count": len(items),
                "default_users_sha256": _digest(defaults),
            }
            if marker_path.exists() or marker_path.is_symlink():
                saved = _json(_private_file(marker_path, maximum=4096), maximum=4096)
                if saved != value:
                    raise ActionBlocked("existing foreign sentinel marker differs; refusing replacement")
            else:
                _write_private(marker_path, value)
                saved = _json(_private_file(marker_path, maximum=4096), maximum=4096)
                if saved != value:
                    raise ActionBlocked("new foreign sentinel marker could not be re-read exactly")
            verified += 1
            return value, reused, verified
        finally:
            await Tortoise.close_connections()

    assertions = 0
    try:
        value, reused, assertions = await operation()
    finally:
        username = ""
    return {
        "status": "SAFE",
        "assertions": assertions,
        "profile_id": "clean",
        "created_or_reused": True,
        "reused": reused,
        "foreign_dataset_id": value["dataset_id"],
        "foreign_dataset_digest": value["dataset_digest"],
        "private_values_emitted": False,
    }


async def reset_sentinel_audit() -> dict[str, Any]:
    _configure, paths, _runtime = _fixed()
    if paths["profile_id"] != "clean":
        raise ActionBlocked("reset sentinel audit is restricted to the isolated clean profile")

    from tortoise import Tortoise

    from app.business.pqc.domain.models import Dataset, PaymentItem, RunMetadata
    from app.business.pqc.domain.service import GENERATOR_VERSION
    from app.core.config import APP_SETTINGS
    from app.system.models import User
    from tools.contracts.canonical_encoding import encode_dataset

    username, _password = _actor(paths)
    _password = ""
    marker_path = Path(paths["application"]) / "p10-reset-foreign-sentinel.json"
    marker = _json(_private_file(marker_path, maximum=4096), maximum=4096)

    async def operation() -> tuple[dict[str, Any], int]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            verified = 0
            expected_defaults = await _users_projection()
            if _digest(expected_defaults) != marker.get("default_users_sha256"):
                raise ActionBlocked("one or more official default account identities or roles changed")
            verified += 1
            actor = await User.get_or_none(user_name=username)
            if actor is None:
                raise ActionBlocked("reset removed the private demo operator account")
            verified += 1
            await actor.fetch_related("by_user_roles")
            if sorted(role.role_code for role in actor.by_user_roles) != ["R_PQC_OPERATOR"] or actor.status_type.value != "1":
                raise ActionBlocked("reset changed the private demo operator status or role")
            verified += 1
            dataset_id = UUID(marker["dataset_id"])
            dataset = await Dataset.get_or_none(dataset_id=dataset_id)
            items = await _expected_items(marker["foreign_owner_id"], marker["seed"], marker["item_count"])
            encoded = encode_dataset(items)
            rows = await PaymentItem.filter(dataset_id=dataset_id).order_by("payment_id").values("payment_id", "payer_id", "payee_id", "amount_fen", "currency", "purpose")
            foreign_ok = bool(
                dataset is not None
                and dataset.owner_id == marker["foreign_owner_id"]
                and dataset.generator_version == GENERATOR_VERSION == marker["generator_version"]
                and dataset.seed == marker["seed"]
                and dataset.state == "FROZEN"
                and dataset.dataset_digest == marker["dataset_digest"] == hashlib.sha256(encoded).hexdigest()
                and dataset.frozen_bytes == encoded
                and rows == items
            )
            if not foreign_ok:
                raise ActionBlocked("foreign synthetic Dataset was not preserved byte-for-byte")
            verified += 1
            actor_id = str(actor.id)
            empty = await Dataset.filter(owner_id=actor_id, generator_version=GENERATOR_VERSION).count() == 0
            no_runs = await RunMetadata.filter(owner_id=actor_id).count() == 0
            if not empty or not no_runs:
                raise ActionBlocked("actor-owned generated rows remain after reset")
            verified += 2
            return {
                "status": "SAFE",
                "profile_id": "clean",
                "foreign_dataset_preserved": foreign_ok,
                "default_users_preserved": True,
                "operator_preserved": True,
                "actor_generated_rows_empty": empty and no_runs,
                "dataset_count": 1 if dataset is not None else 0,
                "actor_dataset_count": await Dataset.filter(owner_id=actor_id, generator_version=GENERATOR_VERSION).count(),
                "actor_run_count": await RunMetadata.filter(owner_id=actor_id).count(),
                "private_values_emitted": False,
            }, verified
        finally:
            await Tortoise.close_connections()

    try:
        value, assertions = await operation()
        value["assertions"] = assertions
        return value
    finally:
        username = ""


def reset_boundary_probes() -> dict[str, Any]:
    """Refuse five unsafe targets using fixed private scratch paths and flock."""
    _configure, paths, runtime = _fixed()
    if paths["profile_id"] != "clean":
        raise ActionBlocked("reset negative probes are restricted to the isolated clean profile")
    import fcntl
    import uuid

    from .reset import _checked_runs_root, _exclusive_worker_slot

    expected_cases: list[str] = []
    for name, mutate in (
        ("empty", lambda candidate: candidate.update(runs=Path(""))),
        ("root", lambda candidate: candidate.update(runs=Path("/"))),
        ("foreign_database", lambda candidate: candidate.update(database=Path(paths["application"]) / "foreign-test-database.sqlite3")),
    ):
        candidate = dict(paths)
        mutate(candidate)
        try:
            _checked_runs_root(candidate)
        except (RuntimeError, OSError, ValueError, KeyError):
            expected_cases.append(name)
        else:
            raise ActionBlocked("reset accepted an empty, root, or foreign-database boundary probe")

    probe_root = Path(paths["runtime_root"]) / f".p10-reset-probe-{uuid.uuid4().hex}"
    probe_identity: tuple[int, int] | None = None
    link = probe_root / "runs-p10-clean"
    try:
        os.mkdir(probe_root, 0o700)
        root_info = probe_root.lstat()
        probe_identity = (root_info.st_dev, root_info.st_ino)
        if not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) != 0o700:
            raise ActionBlocked("reset symlink probe root is outside its private sentinel policy")
        application = probe_root / "application-p10-clean"
        os.mkdir(application, 0o700)
        os.symlink(Path(paths["runs"]), link, target_is_directory=True)
        candidate = {
            **paths,
            "runtime_root": probe_root,
            "application": application,
            "database": application / "application.sqlite3",
            "runs": link,
        }
        try:
            _checked_runs_root(candidate)
        except (RuntimeError, OSError, ValueError, KeyError):
            expected_cases.append("symlink")
        else:
            raise ActionBlocked("reset accepted a symlinked canonical sentinel Run root")
    finally:
        if link.is_symlink() and Path(os.readlink(link)) == Path(paths["runs"]):
            link.unlink()
        application = probe_root / "application-p10-clean"
        if application.exists() and not application.is_symlink():
            application.rmdir()
        if probe_root.exists() and not probe_root.is_symlink():
            current = probe_root.lstat()
            if probe_identity is None or (current.st_dev, current.st_ino) != probe_identity or stat.S_IMODE(current.st_mode) != 0o700:
                raise ActionBlocked("reset symlink sentinel changed identity; cleanup refused")
            probe_root.rmdir()

    lock_path = Path(paths["runs"]) / "worker.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise ActionBlocked("active-worker probe lease file is outside the private sentinel policy")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with _exclusive_worker_slot(paths, runtime.bank):
                raise ActionBlocked("reset accepted a currently held private worker-lease sentinel")
        except RuntimeError as error:
            if str(error) != "A worker still owns the execution lease":
                raise ActionBlocked("reset active-worker negative probe failed for an unrelated reason") from None
            expected_cases.append("active_worker")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    expected_cases.sort(key=("empty", "root", "symlink", "foreign_database", "active_worker").index)
    if expected_cases != ["empty", "root", "symlink", "foreign_database", "active_worker"]:
        raise ActionBlocked("reset negative probe inventory is incomplete")
    return {
        "status": "SAFE",
        "assertions": len(expected_cases) + 2,
        "profile_id": "clean",
        "negative_cases": ["empty", "root", "symlink", "foreign_database", "active_worker"],
        "private_sentinel_only": True,
        "source_or_database_removed": False,
        "private_values_emitted": False,
    }


def _validate_public_technical_details(details: Any, run_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate the exact public DOM facts used by the same-demo G04 audit."""
    item_keys = {
        "source",
        "run_id",
        "packet_id",
        "request_id",
        "tls_profile_id",
        "tls_facts",
        "certificate_public_facts",
        "evidence_refs",
        "dom_sha256",
    }
    tls_keys = {
        "actual_implementation",
        "requested_tls_profile",
        "gateway_tls_profile",
        "actual_group",
        "tls_version",
        "cipher",
        "expected_group",
    }
    certificate_keys = {
        "server_name",
        "public_key_type",
        "issuer_signature_algorithm",
        "handshake_certificate_verify_algorithm",
        "server_certificate_der_sha256",
        "ca_certificate_der_sha256",
        "same_chain_for_both_profiles",
    }
    if not isinstance(details, list) or len(details) != 2 or len(run_records) != 3:
        raise ActionBlocked("G04 public technical details do not contain the two expected history Runs")

    def text(value: Any, *, maximum: int = 256) -> bool:
        return isinstance(value, str) and 0 < len(value) <= maximum and all(ord(char) >= 0x20 for char in value)

    def fact(value: Any, *, allow_bool: bool = False) -> bool:
        if not isinstance(value, dict) or set(value) != {"value", "state", "reason"}:
            return False
        if value.get("state") not in {"OBSERVED", "UNKNOWN"}:
            return False
        reason = value.get("reason")
        if reason is not None and not text(reason):
            return False
        content = value.get("value")
        if value["state"] == "UNKNOWN":
            return content is None and reason is not None
        if reason is not None:
            return False
        return (allow_bool and type(content) is bool) or text(content)

    expected_runs = run_records[1:]
    for detail, record in zip(details, expected_runs, strict=True):
        if (
            not isinstance(detail, dict)
            or set(detail) != item_keys
            or detail.get("source") != "visible_dashboard_DOM"
            or detail.get("run_id") != record.get("run_id")
            or detail.get("tls_profile_id") != record.get("tls_profile_id")
            or not _UUID.fullmatch(str(detail.get("packet_id", "")))
            or not _UUID.fullmatch(str(detail.get("request_id", "")))
            or not _SHA.fullmatch(str(detail.get("dom_sha256", "")))
            or _digest({key: value for key, value in detail.items() if key != "dom_sha256"}) != detail.get("dom_sha256")
        ):
            raise ActionBlocked("G04 public detail is not bound to the exact visible history Run")
        tls = detail.get("tls_facts")
        certificate = detail.get("certificate_public_facts")
        if (
            not isinstance(tls, dict)
            or set(tls) != tls_keys
            or not isinstance(certificate, dict)
            or set(certificate) != certificate_keys
            or not all(fact(value, allow_bool=True) for value in tls.values())
            or not all(fact(value, allow_bool=(key == "same_chain_for_both_profiles")) for key, value in certificate.items())
            or tls["requested_tls_profile"].get("value") != detail["tls_profile_id"]
            or tls["actual_group"].get("state") != "OBSERVED"
            or tls["actual_group"].get("value")
            != {
                "tls-classical-v1": "X25519",
                "tls-hybrid-v1": "X25519MLKEM768",
            }.get(detail["tls_profile_id"])
            or any(certificate[key].get("state") != "OBSERVED" or not _SHA.fullmatch(str(certificate[key].get("value", ""))) for key in ("server_certificate_der_sha256", "ca_certificate_der_sha256"))
            or not isinstance(detail.get("evidence_refs"), list)
            or not detail["evidence_refs"]
        ):
            raise ActionBlocked("G04 public TLS/certificate facts are malformed or omit the observed negotiated group")
        refs = detail["evidence_refs"]
        if any(
            not isinstance(ref, dict)
            or set(ref) != {"kind", "controlled_ref", "sha256"}
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", str(ref.get("kind", "")))
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", str(ref.get("controlled_ref", "")))
            or ".." in ref["controlled_ref"]
            or not _SHA.fullmatch(str(ref.get("sha256", "")))
            for ref in refs
        ):
            raise ActionBlocked("G04 public detail evidence reference is not a controlled digest binding")
    return details


def demo_audit() -> dict[str, Any]:
    """Re-read exact G03 browser/ORM evidence after switching to clean manager."""
    _configure, paths, _runtime = _fixed()
    if paths["profile_id"] != "clean":
        raise ActionBlocked("G04 audit is restricted to the isolated clean profile")
    import asyncio

    from tortoise import Tortoise

    from app.core.config import APP_SETTINGS
    from app.system.models import User

    from . import assets
    from .offline_demo import _assert_demo_shape, _raw_now, _read_observation, _read_persisted_runs, _remaining, _result_fingerprint, _safe_count_projection, _source_hashes

    audit_deadline = _raw_now() + 110
    assertions = [0]
    application = Path(paths["application"])
    requests = sorted(application.glob("p10-g04-request-*.json"))
    if len(requests) != 1 or requests[0].is_symlink() or not _HEX32.fullmatch(requests[0].stem.removeprefix("p10-g04-request-")):
        raise ActionBlocked("G04 requires exactly one fixed private audit request")
    assertions[0] += 1
    request_path = requests[0]
    request_raw = _private_file(request_path, maximum=4096)
    request_info = request_path.lstat()
    request = _json(request_raw, maximum=4096)
    attempt_id = request_path.stem.removeprefix("p10-g04-request-")
    if (
        not isinstance(request, dict)
        or set(request) != {"schema", "project_id", "profile_id", "attempt_id", "browser_attempt_id", "projection_sha256", "run_ids", "dataset_ids"}
        or request.get("schema") != "P10_G04_DEMO_AUDIT_REQUEST_1"
        or request.get("project_id") != PROJECT_ID
        or request.get("profile_id") != "clean"
        or request.get("attempt_id") != attempt_id
        or not isinstance(request.get("browser_attempt_id"), str)
        or not _HEX32.fullmatch(request.get("browser_attempt_id", ""))
        or not _SHA.fullmatch(str(request.get("projection_sha256", "")))
        or not isinstance(request.get("run_ids"), list)
        or len(request["run_ids"]) != 3
        or not isinstance(request.get("dataset_ids"), list)
        or len(request["dataset_ids"]) != 2
        or any(not isinstance(value, str) or not _UUID.fullmatch(value) or str(UUID(value)) != value for value in request["run_ids"] + request["dataset_ids"])
        or len(set(request["run_ids"])) != 3
        or len(set(request["dataset_ids"])) != 2
        or request["run_ids"] != sorted(request["run_ids"])
        or request["dataset_ids"] != sorted(request["dataset_ids"])
    ):
        raise ActionBlocked("G04 audit request does not match its fixed namespace IDs")
    assertions[0] += 1

    parent = application / "p10-demo-observations"
    if parent.is_symlink() or not parent.is_dir():
        raise ActionBlocked("G04 private demo observations are unavailable")
    parent_info = parent.lstat()
    if parent_info.st_uid != os.getuid() or stat.S_IMODE(parent_info.st_mode) != 0o700:
        raise ActionBlocked("G04 demo observation root has invalid private metadata")
    assertions[0] += 1
    attempts = list(parent.iterdir())
    if len(attempts) > 32:
        raise ActionBlocked("G04 demo observation inventory exceeds its fixed bound")
    assertions[0] += 1
    matching: list[tuple[Path, dict[str, Any], dict[str, Any]]] = []
    for attempt in attempts:
        if attempt.is_symlink() or not attempt.is_dir() or not _HEX32.fullmatch(attempt.name):
            raise ActionBlocked("G04 demo observation inventory contains an unsafe entry")
        info = attempt.lstat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ActionBlocked("G04 demo observation attempt has invalid private metadata")
        assertions[0] += 1
        if attempt.name != request["browser_attempt_id"]:
            continue
        create = _read_observation(attempt / "create", phase="create")
        repeat = _read_observation(attempt / "repeat-query", phase="repeat-query")
        if sorted(create.get("run_ids", [])) == sorted(request["run_ids"]):
            matching.append((attempt, create, repeat))
    if len(matching) != 1:
        raise ActionBlocked("G04 exact G03 Runs do not resolve to one saved real-browser attempt")
    assertions[0] += 1
    attempt, created, repeated = matching[0]
    if attempt.name != request["browser_attempt_id"]:
        raise ActionBlocked("G03 projection does not bind the exact retained browser attempt")
    assertions[0] += 1
    projection_file = _json(_private_file(attempt / "g04-projection.json", maximum=256 * 1024), maximum=256 * 1024)
    projection = projection_file.get("projection") if isinstance(projection_file, dict) else None
    if (
        not isinstance(projection_file, dict)
        or set(projection_file) != {"schema", "projection", "projection_sha256"}
        or projection_file.get("schema") != "P10_G04_PROJECTION_FILE_1"
        or not isinstance(projection, dict)
        or projection.get("schema") != "P10_G04_SANITIZED_OBSERVATION_1"
        or set(projection)
        != {
            "schema",
            "formal_pass",
            "profile_id",
            "browser_attempt_id",
            "run_ids",
            "dataset_ids",
            "runs",
            "datasets",
            "source_snapshot_sha256",
            "source_evidence_sha256",
            "create_run_posts",
            "repeat_query",
            "repeat_gets_read_only",
            "history_fingerprints_unchanged",
            "browser_phases",
            "screenshots",
            "source_sha256",
            "actor_secret_exported",
            "token_exported",
            "private_key_exported",
            "raw_business_fields_exported",
            "public_technical_details",
        }
        or projection.get("formal_pass") is not False
        or projection.get("profile_id") != "clean"
        or _result_fingerprint(projection) != request["projection_sha256"]
        or projection_file.get("projection_sha256") != request["projection_sha256"]
        or projection.get("browser_attempt_id") != attempt.name
        or projection.get("run_ids") != created.get("run_ids")
        or sorted(projection.get("run_ids", [])) != sorted(request["run_ids"])
        or projection.get("dataset_ids") != sorted(request["dataset_ids"])
        or projection.get("create_run_posts") != 3
        or projection.get("actor_secret_exported") is not False
        or projection.get("token_exported") is not False
        or projection.get("private_key_exported") is not False
        or projection.get("raw_business_fields_exported") is not False
    ):
        raise ActionBlocked("retained browser observation does not match the exact G03 projection digest")
    assertions[0] += 1
    records = _assert_demo_shape(created, -1)
    assertions[0] += 1
    if sorted(created["dataset_ids"]) != sorted(request["dataset_ids"]):
        raise ActionBlocked("saved browser Dataset IDs differ from the exact G03 report")
    assertions[0] += 1
    public_details = _validate_public_technical_details(projection.get("public_technical_details"), records)
    if created.get("demo", {}).get("public_technical_details") != public_details or repeated.get("demo", {}).get("public_technical_details") != public_details:
        raise ActionBlocked("visible public technical details differ between the original and repeated history observations")
    assertions[0] += 1
    expected_repeat_ids = [record["run_id"] for record in records[1:]]
    if repeated.get("run_ids") != expected_repeat_ids:
        raise ActionBlocked("repeat-history browser observations do not bind the original Runs")
    if any(key.startswith("POST ") for key in repeated.get("request_counts", {})):
        raise ActionBlocked("repeat history issued a business POST")
    if repeated.get("repeat_query", {}).get("new_run_posts") != 0:
        raise ActionBlocked("repeat history created another Run")
    assertions[0] += 1

    if projection.get("repeat_gets_read_only") is not True or projection.get("history_fingerprints_unchanged") is not True:
        raise ActionBlocked("same-demo repeated history query did not retain the committed fingerprints")
    repeat_fact = projection.get("repeat_query")
    if not isinstance(repeat_fact, dict) or repeat_fact.get("repeat_gets_read_only") is not True or repeat_fact.get("history_fingerprints_unchanged") is not True:
        raise ActionBlocked("saved repeat-query projection lacks its read-only fingerprint check")
    if (
        set(repeat_fact) != {"run_ids", "new_run_posts", "repeat_gets_read_only", "history_fingerprints_unchanged"}
        or repeated.get("repeat_query", {}).get("run_ids") != repeat_fact.get("run_ids")
        or repeated.get("repeat_query", {}).get("new_run_posts") != 0
        or repeated.get("repeat_query", {}).get("repeat_gets_read_only") is not True
        or repeated.get("repeat_query", {}).get("new_run_posts") != repeat_fact.get("new_run_posts")
        or repeat_fact.get("run_ids") != expected_repeat_ids
    ):
        raise ActionBlocked("real browser repeat-query observation differs from the saved projection")
    assertions[0] += 1
    phases = projection.get("browser_phases")
    if not isinstance(phases, list) or len(phases) != 2:
        raise ActionBlocked("G03 projection omits the two real browser phase summaries")
    for expected_phase, observation in (("create", created), ("repeat-query", repeated)):
        matches = [item for item in phases if isinstance(item, dict) and item.get("phase") == expected_phase]
        phase_assertions = observation.get("assertions")
        names = [item.get("name") for item in phase_assertions] if isinstance(phase_assertions, list) and all(isinstance(item, dict) for item in phase_assertions) else []
        actual_phase = {
            "phase": expected_phase,
            "assertion_count": len(names),
            "assertions_sha256": _result_fingerprint({"assertions": names}),
            "request_counts_sha256": _result_fingerprint(observation.get("request_counts")),
            "playwright_version": observation.get("playwright_version"),
        }
        if len(matches) != 1 or matches[0] != actual_phase or not names:
            raise ActionBlocked("G03 projection does not match the saved real browser phase evidence")
        assertions[0] += 1

    username, _password = _actor(paths)
    _password = ""

    async def operation() -> list[dict[str, Any]]:
        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        try:
            actor = await User.get_or_none(user_name=username)
            if actor is None:
                raise ActionBlocked("private clean actor no longer resolves in its fixed database")
            assertions[0] += 1
            rows = await _read_persisted_runs(int(actor.id), records, audit_deadline)
            result: list[dict[str, Any]] = []
            for record in records:
                row = rows[record["run_id"]]
                run = row["run"]
                dataset = row["dataset"]
                context = row["context"]
                if (
                    str(run.run_id) != record["run_id"]
                    or str(dataset.dataset_id) != record["dataset_id"]
                    or dataset.dataset_digest != record["dataset_digest"]
                    or run.config_snapshot.get("algorithm") != record["algorithm"]
                    or run.config_snapshot.get("tls_profile_id") != record["tls_profile_id"]
                    or run.state != record["state"]
                ):
                    raise ActionBlocked("G04 real persisted Run config differs from exact browser selection")
                assertions[0] += 1
                result.append({
                    "run_id": str(run.run_id),
                    "dataset_id": str(dataset.dataset_id),
                    "dataset_digest": dataset.dataset_digest,
                    "item_count": record["item_count"],
                    "dataset_state": dataset.state,
                    "algorithm": run.config_snapshot.get("algorithm"),
                    "tls_profile_id": run.config_snapshot.get("tls_profile_id"),
                    "state": run.state,
                    "counts": _safe_count_projection(row["counts"]),
                    "attempt_count": row["attempt_count"],
                    "key_id": context["key_id"],
                    "public_key_digest": context["public_key_digest"],
                    "config_sha256": _result_fingerprint({
                        "run_id": record["run_id"],
                        "dataset_id": record["dataset_id"],
                        "dataset_digest": record["dataset_digest"],
                        "algorithm": record["algorithm"],
                        "tls_profile_id": record["tls_profile_id"],
                        "terminal_state": run.state,
                        "tamper_fault_enabled": record["tamper"],
                    }),
                    "result_sha256": row["result_fingerprint"],
                    "acceptance_sha256": row["acceptance_fingerprint"],
                    "attempt_sha256": row["attempt_fingerprint"],
                    "tamper_fault_enabled": bool(record["tamper"]),
                })
            return result
        finally:
            await Tortoise.close_connections()

    try:
        rows = asyncio.run(operation())
    finally:
        username = ""
    screenshot_hashes: list[dict[str, Any]] = []
    create_names = created.get("screenshots")
    repeat_names = repeated.get("screenshots")
    expected_screenshots = {"tamper-100-terminal.png", "classical-1000-terminal.png", "hybrid-1000-terminal.png", "history-classical.png", "history-hybrid.png"}
    if not isinstance(create_names, list) or set(create_names) != expected_screenshots:
        raise ActionBlocked("G04 browser screenshot inventory is incomplete or unexpected")
    assertions[0] += 1
    if repeat_names != []:
        raise ActionBlocked("G04 repeat-query screenshot inventory is malformed")
    assertions[0] += 1
    for phase, output, names in (("create", attempt / "create", create_names),):
        for name in names:
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+\.png", name):
                raise ActionBlocked("G04 screenshot name differs from the fixed safe filename pattern")
            path = output / name
            raw = _private_file(path, maximum=16 * 1024 * 1024)
            screenshot_hashes.append({"phase": phase, "name": name, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
            assertions[0] += 1
    projected_shots = {item.get("name"): item.get("sha256") for item in projection.get("screenshots", []) if isinstance(item, dict)}
    audited_shots = {item["name"]: item["sha256"] for item in screenshot_hashes}
    if not projected_shots or audited_shots != projected_shots:
        raise ActionBlocked("private screenshot bytes do not match the exact G03 projection hashes")
    assertions[0] += 1
    inputs = assets._expected_build_inputs()
    source_sha = inputs.get("p08_source_snapshot_sha256")
    evidence_sha = inputs.get("p08_evidence_sha256")
    if (
        not _SHA.fullmatch(str(source_sha))
        or not _SHA.fullmatch(str(evidence_sha))
        or source_sha != projection.get("source_snapshot_sha256")
        or evidence_sha != projection.get("source_evidence_sha256")
    ):
        raise ActionBlocked("G04 current P08 source/evidence fingerprints are missing")
    assertions[0] += 1
    from profiles.tls import gateway

    if projection.get("source_sha256") != _source_hashes(Path(gateway.ROOT)):
        raise ActionBlocked("G04 release/demo/browser source hashes differ from the executed source snapshot")
    assertions[0] += 1
    request_before = _private_file(request_path, maximum=4096)
    after = request_path.lstat()
    if request_before != request_raw or (request_info.st_dev, request_info.st_ino, request_info.st_nlink, stat.S_IMODE(request_info.st_mode)) != (
        after.st_dev,
        after.st_ino,
        after.st_nlink,
        stat.S_IMODE(after.st_mode),
    ):
        raise ActionBlocked("G04 request changed identity during private consumption")
    assertions[0] += 1
    _remaining(audit_deadline)
    request_path.unlink()
    datasets_by_id = {
        row["dataset_id"]: {
            "dataset_id": row["dataset_id"],
            "dataset_digest": row["dataset_digest"],
            "item_count": row["item_count"],
            "state": row["dataset_state"],
        }
        for row in rows
    }
    return {
        "status": "SAFE",
        "schema": "P10_G04_DEMO_AUDIT_1",
        "assertions": assertions[0],
        "profile_id": "clean",
        "attempt_id": attempt_id,
        "browser_attempt_id": attempt.name,
        "projection_sha256": request["projection_sha256"],
        "run_ids": sorted(request["run_ids"]),
        "dataset_ids": sorted(request["dataset_ids"]),
        "runs": rows,
        "datasets": sorted(datasets_by_id.values(), key=lambda item: item["item_count"]),
        "screenshots": [{"name": name, "sha256": audited_shots[name]} for name in sorted(audited_shots)],
        "source_snapshot_sha256": source_sha,
        "source_evidence_sha256": evidence_sha,
        "public_technical_details": public_details,
        "valid_repeat_query_preserved": True,
        "repeat_gets_read_only": True,
        "history_fingerprints_unchanged": True,
        "private_values_emitted": False,
        "request_consumed": bool(request_before),
    }


def execute(action: str) -> dict[str, Any]:
    allowed = {
        "demo-audit": demo_audit,
        "reset-sentinel-seed": reset_sentinel_seed,
        "reset-sentinel-audit": reset_sentinel_audit,
        "reset-boundary-probes": reset_boundary_probes,
    }
    if action not in allowed:
        raise ActionBlocked("P10 manager child action is outside the fixed reviewed set")
    result = allowed[action]()
    if hasattr(result, "__await__"):
        import asyncio

        result = asyncio.run(result)
    if not isinstance(result, dict) or result.get("status") != "SAFE" or type(result.get("assertions")) is not int or result["assertions"] < 1:
        raise ActionBlocked("P10 manager child action returned no positive real observation")
    result.update({"observations_only": True, "formal_p10_pass": False, "private_values_emitted": False})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Fixed P10 manager-owned evidence actions")
    parser.add_argument("action", choices=("demo-audit", "reset-sentinel-seed", "reset-sentinel-audit", "reset-boundary-probes"))
    args = parser.parse_args()
    try:
        result = execute(args.action)
    except Exception as error:
        from .gates import _exception_diagnostic

        root = Path(__file__).resolve().parents[2]
        print(json.dumps({"status": "BLOCKED", "error_type": type(error).__name__, "diagnostic": _exception_diagnostic(error, root)}, separators=(",", ":")))
        raise SystemExit(1) from None
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
