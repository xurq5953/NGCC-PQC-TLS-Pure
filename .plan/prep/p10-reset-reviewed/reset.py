"""Prepared P10-only reset of generated demonstration data.

This file is a preparation draft.  Install it beside the reviewed P10
``config.py`` as ``deploy.phase1.reset`` only after the lifecycle manager and
both fixed profiles have been reviewed.  It never initializes a database,
starts a service, issues cancellation, or accepts caller-selected paths.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import PROJECT_ID, _pairs_no_duplicates, configure, configured_runtime

_TERMINAL_STATES = {
    "COMPLETED",
    "COMPLETED_WITH_REJECTIONS",
    "FAILED",
    "CANCELLED",
    "RECOVERY_REQUIRED",
}
_TERMINAL_ATTEMPT_STATES = {"CONFIRMED", "TRANSPORT_FAILED", "UNKNOWN"}
_PRIVATE_DIR_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600
_PAYMENT_ID = re.compile(r"payment-([0-9]{6})\Z")
_PAYEE_ID = re.compile(r"recipient-[0-9]{6}\Z")
_PURPOSE = re.compile(r"测试付款用途 [0-9]{6}\Z")
_MOUNT_ESCAPE = re.compile(r"\\([0-7]{3})")


def _blocked(message: str) -> RuntimeError:
    """Use fixed diagnostics; do not include credentials, paths, or DB text."""
    return RuntimeError(message)


async def _expected_generated_items(owner_id: str, seed: int, count: int) -> list[dict[str, Any]]:
    """Run the production generator up to, but never into, its DB persistence."""
    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.domain import service as generator_service

    class _StopBeforePersistence(Exception):
        pass

    captured: list[list[dict[str, Any]]] = []
    original_validator = generator_service._validate_generated_items
    original_connection = generator_service.get_db_conn

    def capture(items: Any) -> list[dict[str, Any]]:
        generated = original_validator(items)
        captured.append(generated)
        return generated

    def stop_before_persistence(_model: Any) -> None:
        raise _StopBeforePersistence

    generator_service._validate_generated_items = capture
    generator_service.get_db_conn = stop_before_persistence
    try:
        try:
            await generator_service.generate(ControlActor(owner_id, True), n=count, seed=seed)
        except _StopBeforePersistence:
            pass
        else:
            raise _blocked("The production generator did not stop before database persistence")
    finally:
        generator_service._validate_generated_items = original_validator
        generator_service.get_db_conn = original_connection
    if len(captured) != 1:
        raise _blocked("The production generator did not produce one exact fixture payload")
    return captured[0]


def _checked_runs_root(paths: dict[str, Any]) -> Path:
    runs = paths["runs"]
    runtime_root = paths["runtime_root"]
    profile = paths.get("profile_id")
    expected_application = runtime_root / f"application-p10-{profile}"
    expected_runs = runtime_root / f"runs-p10-{profile}"
    expected_database = expected_application / "application.sqlite3"
    if (
        profile not in {"main", "clean"}
        or not runtime_root.is_absolute()
        or runtime_root == Path("/")
        or paths.get("application") != expected_application
        or paths.get("database") != expected_database
        or not isinstance(runs, Path)
        or runs != expected_runs
        or runs.parent != runtime_root
        or runs in {Path("/"), runtime_root}
        or runs.is_symlink()
        or runs.resolve(strict=True) != runs
    ):
        raise _blocked("P10 Run root is not the fixed canonical profile directory")
    from profiles.tls import gateway

    gateway._private_dir(runs, boundary=runtime_root)
    if next(_mountpoints_at_or_below(runs, descendants=False), None) is not None:
        raise _blocked("The fixed P10 Run root is a mount boundary")
    return runs


def _mountpoints_at_or_below(path: Path, *, descendants: bool) -> Iterator[Path]:
    """Refuse mounted subtrees so dir-fd traversal cannot cross a mountpoint."""
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise _blocked("Cannot verify mount boundaries for a private Run directory") from exc
    for line in lines:
        fields = line.split()
        if len(fields) < 5:
            raise _blocked("The process mount table is malformed")
        mountpoint = Path(_MOUNT_ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), fields[4]))
        if mountpoint == path:
            yield mountpoint
            continue
        if not descendants:
            continue
        try:
            mountpoint.relative_to(path)
        except ValueError:
            continue
        yield mountpoint


def _check_mounts_below(run_path: Path) -> None:
    if next(_mountpoints_at_or_below(run_path, descendants=True), None) is not None:
        raise _blocked("A private Run directory contains a mount boundary")


def _verify_directory_fd(descriptor: int, *, device: int | None = None) -> os.stat_result:
    info = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != _PRIVATE_DIR_MODE
        or (device is not None and info.st_dev != device)
    ):
        raise _blocked("Private Run directory ownership, mode, or device is invalid")
    return info


def _verify_regular_at(parent_fd: int, name: str, before: os.stat_result) -> None:
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or before.st_nlink != 1
        or stat.S_IMODE(before.st_mode) != _PRIVATE_FILE_MODE
    ):
        raise _blocked("Private Run file type, owner, mode, or link count is invalid")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise _blocked("A private Run file changed during validation") from exc
    try:
        after = os.fstat(descriptor)
        if (
            not stat.S_ISREG(after.st_mode)
            or after.st_uid != os.getuid()
            or after.st_nlink != 1
            or stat.S_IMODE(after.st_mode) != _PRIVATE_FILE_MODE
            or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino)
        ):
            raise _blocked("A private Run file changed during validation")
    finally:
        os.close(descriptor)


def _scan_tree(directory_fd: int, *, device: int, remove: bool) -> None:
    _verify_directory_fd(directory_fd, device=device)
    for name in os.listdir(directory_fd):
        if not name or name in {".", ".."} or "/" in name or "\x00" in name:
            raise _blocked("A private Run directory entry has an invalid name")
        try:
            entry = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise _blocked("A private Run entry changed during validation") from exc
        if stat.S_ISDIR(entry.st_mode):
            if entry.st_dev != device or entry.st_uid != os.getuid() or stat.S_IMODE(entry.st_mode) != _PRIVATE_DIR_MODE:
                raise _blocked("Nested private Run directory is outside its owned boundary")
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            try:
                child_fd = os.open(name, flags, dir_fd=directory_fd)
            except OSError as exc:
                raise _blocked("Nested private Run directory changed during validation") from exc
            try:
                opened = _verify_directory_fd(child_fd, device=device)
                if (opened.st_dev, opened.st_ino) != (entry.st_dev, entry.st_ino):
                    raise _blocked("Nested private Run directory changed during validation")
                _scan_tree(child_fd, device=device, remove=remove)
            finally:
                os.close(child_fd)
            if remove:
                current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if (
                    not stat.S_ISDIR(current.st_mode)
                    or current.st_uid != os.getuid()
                    or stat.S_IMODE(current.st_mode) != _PRIVATE_DIR_MODE
                    or current.st_dev != device
                    or (current.st_dev, current.st_ino) != (entry.st_dev, entry.st_ino)
                ):
                    raise _blocked("Nested private Run directory changed before removal")
                os.rmdir(name, dir_fd=directory_fd)
        elif stat.S_ISREG(entry.st_mode):
            _verify_regular_at(directory_fd, name, entry)
            if remove:
                current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if (
                    not stat.S_ISREG(current.st_mode)
                    or current.st_uid != os.getuid()
                    or current.st_nlink != 1
                    or stat.S_IMODE(current.st_mode) != _PRIVATE_FILE_MODE
                    or (current.st_dev, current.st_ino) != (entry.st_dev, entry.st_ino)
                ):
                    raise _blocked("Private Run file changed before removal")
                os.unlink(name, dir_fd=directory_fd)
        else:
            # In particular, symlinks, sockets, FIFOs, devices, and hard-linked
            # files are never followed, deleted, or interpreted as Run data.
            raise _blocked("Private Run contains an unsupported filesystem entry")


def _open_run_directory(runs_fd: int, run_id: str) -> tuple[int, os.stat_result] | None:
    try:
        before = os.stat(run_id, dir_fd=runs_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _blocked("Private Run directory cannot be inspected") from exc
    if (
        not stat.S_ISDIR(before.st_mode)
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != _PRIVATE_DIR_MODE
    ):
        raise _blocked("Private Run directory ownership or mode is invalid")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(run_id, flags, dir_fd=runs_fd)
    except OSError as exc:
        raise _blocked("Private Run directory changed during validation") from exc
    opened = _verify_directory_fd(descriptor)
    if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
        os.close(descriptor)
        raise _blocked("Private Run directory changed during validation")
    return descriptor, opened


def _preflight_run_directory(runs: Path, run_id: str) -> bool:
    if str(uuid.UUID(run_id)) != run_id:
        raise _blocked("Run ID is not a canonical UUID")
    _check_mounts_below(runs / run_id)
    root_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    root_fd = os.open(runs, root_flags)
    try:
        _verify_directory_fd(root_fd)
        opened = _open_run_directory(root_fd, run_id)
        if opened is None:
            return False
        run_fd, root_info = opened
        try:
            _scan_tree(run_fd, device=root_info.st_dev, remove=False)
        finally:
            os.close(run_fd)
        return True
    finally:
        os.close(root_fd)


def _remove_run_directory(runs: Path, run_id: str) -> bool:
    if str(uuid.UUID(run_id)) != run_id:
        raise _blocked("Run ID is not a canonical UUID")
    _check_mounts_below(runs / run_id)
    root_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    root_fd = os.open(runs, root_flags)
    try:
        _verify_directory_fd(root_fd)
        opened = _open_run_directory(root_fd, run_id)
        if opened is None:
            return False
        run_fd, root_info = opened
        try:
            _scan_tree(run_fd, device=root_info.st_dev, remove=True)
        finally:
            os.close(run_fd)
        current = os.stat(run_id, dir_fd=root_fd, follow_symlinks=False)
        if (
            not stat.S_ISDIR(current.st_mode)
            or current.st_uid != os.getuid()
            or stat.S_IMODE(current.st_mode) != _PRIVATE_DIR_MODE
            or current.st_dev != root_info.st_dev
            or (current.st_dev, current.st_ino) != (root_info.st_dev, root_info.st_ino)
        ):
            raise _blocked("Private Run directory changed before removal")
        os.rmdir(run_id, dir_fd=root_fd)
        os.fsync(root_fd)
        return True
    finally:
        os.close(root_fd)


def _assert_no_profile_or_native_processes(application: Path) -> None:
    """Treat leftover app processes or native workspaces as recovery evidence."""
    from native.core.launcher import PRIVATE_ROOT

    private_root = PRIVATE_ROOT
    if not private_root.is_absolute() or private_root.is_symlink() or private_root.resolve() != private_root:
        raise _blocked("The fixed native workspace root is not canonical")
    if private_root.exists():
        info = private_root.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != _PRIVATE_DIR_MODE
        ):
            raise _blocked("The fixed native workspace root has invalid private metadata")
        try:
            if any(entry.name.startswith("task-") for entry in private_root.iterdir()):
                raise _blocked("A native task workspace remains and requires explicit recovery")
        except OSError as exc:
            raise _blocked("The native workspace root cannot be inspected safely") from exc

    try:
        processes = tuple(Path("/proc").iterdir())
    except OSError as exc:
        raise _blocked("Cannot inspect the fixed Linux process table") from exc
    for proc in processes:
        if not proc.name.isdecimal():
            continue
        if proc.name == str(os.getpid()):
            # configure() intentionally changes this managed CLI child to the
            # selected application cwd after verifying its owner ancestry.
            continue
        try:
            first_stat = (proc / "stat").read_text(encoding="ascii")
            first_fields = first_stat[first_stat.rfind(")") + 2 :].split()
            uid = proc.stat().st_uid
            if len(first_fields) < 20 or uid != os.getuid():
                continue
            first_start = first_fields[19]
            cwd_text = os.readlink(proc / "cwd")
            second_stat = (proc / "stat").read_text(encoding="ascii")
            second_fields = second_stat[second_stat.rfind(")") + 2 :].split()
            if len(second_fields) < 20 or second_fields[19] != first_start or proc.stat().st_uid != uid:
                raise _blocked("A same-owner process changed identity during native-workspace inspection")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as exc:
            raise _blocked("A same-owner process identity cannot be inspected safely") from exc
        except OSError as exc:
            raise _blocked("A same-owner process identity changed during native-workspace inspection") from exc
        if cwd_text.endswith(" (deleted)"):
            cwd_text = cwd_text[: -len(" (deleted)")]
        cwd = Path(cwd_text)
        for boundary, message in (
            (private_root, "A same-owner process still has a native task workspace as its cwd"),
            (application, "A same-owner process still has the selected P10 application as its cwd"),
        ):
            try:
                cwd.relative_to(boundary)
            except ValueError:
                continue
            raise _blocked(message)


@contextmanager
def _exclusive_worker_slot(paths: dict[str, Any], bank) -> Iterator[None]:
    """Prove the application and worker are stopped; hold their flock to exit."""
    if bank.status() != {"status": "stopped"}:
        raise _blocked("The selected P10 application process is not cleanly stopped")
    application = paths["application"]
    for name in ("process.json", "p07-bank-startup-recovery.json"):
        path = application / name
        if path.exists() or path.is_symlink():
            raise _blocked("A P10 process or startup-recovery record remains")

    runs = _checked_runs_root(paths)
    active = runs / "active-worker.json"
    if active.exists() or active.is_symlink():
        # Stale lease contents are evidence requiring recovery, not cleanup
        # authorization for this reset command.
        raise _blocked("A worker lease record remains; explicit worker recovery is required")
    lock_path = runs / "worker.lock"
    if lock_path.is_symlink() or not lock_path.exists():
        raise _blocked("The fixed worker lease file is absent or symlinked")
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(lock_path, flags)
    except OSError as exc:
        raise _blocked("The fixed worker lease file cannot be opened safely") from exc
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != _PRIVATE_FILE_MODE
        ):
            raise _blocked("The worker lease file has invalid private-file metadata")
        import fcntl

        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise _blocked("A worker still owns the execution lease") from exc
        if active.exists() or active.is_symlink():
            raise _blocked("A worker lease record appeared during reset preflight")
        _assert_no_profile_or_native_processes(application)
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


async def _delete_owned_generated_data(owner_id: str, runs_root: Path) -> dict[str, int]:
    from tortoise.transactions import in_transaction

    from app.business.pqc.domain.models import (
        Acceptance,
        AttemptRecord,
        Dataset,
        PaymentItem,
        RunContextRecord,
        RunEventRecord,
        RunMetadata,
    )
    from app.business.pqc.domain.service import FIXTURE_PAYER_ID, GENERATOR_VERSION
    from app.utils import get_db_conn

    counts = {"datasets": 0, "runs": 0, "run_directories": 0}
    run_ids: list[str] = []
    async with in_transaction(get_db_conn(Dataset)) as transaction:
        owned_states = await RunMetadata.filter(owner_id=owner_id).using_db(transaction).values_list("state", flat=True)
        if any(state not in _TERMINAL_STATES for state in owned_states):
            raise _blocked("The private actor still has a nonterminal Run")
        datasets = await (
            Dataset.filter(owner_id=owner_id, generator_version=GENERATOR_VERSION)
            .using_db(transaction)
            .select_for_update()
            .order_by("dataset_id")
        )
        dataset_ids = [dataset.dataset_id for dataset in datasets]
        if not dataset_ids:
            return counts
        for dataset in datasets:
            if (
                dataset.state not in {"DRAFT", "FROZEN"}
                or type(dataset.seed) is not int
                or not 0 <= dataset.seed <= 0xFFFFFFFF
                or dataset.currency != "CNY"
            ):
                raise _blocked("A generated Dataset has an unexpected state or fixed-field value")

        items = await (
            PaymentItem.filter(dataset_id__in=dataset_ids)
            .using_db(transaction)
            .order_by("dataset_id", "payment_id")
        )
        items_by_dataset: dict[Any, list[dict[str, Any]]] = {dataset_id: [] for dataset_id in dataset_ids}
        for item in items:
            if (
                item.payer_id != FIXTURE_PAYER_ID
                or item.currency != "CNY"
                or type(item.amount_fen) is not int
                or not 1 <= item.amount_fen <= 1_000_000_000
            ):
                raise _blocked("A generated Dataset contains a non-synthetic payment item")
            payment_match = _PAYMENT_ID.fullmatch(item.payment_id)
            if (
                payment_match is None
                or item.payee_id != f"recipient-{int(payment_match.group(1)):06d}"
                or _PAYEE_ID.fullmatch(item.payee_id) is None
                or _PURPOSE.fullmatch(item.purpose) is None
            ):
                raise _blocked("A generated Dataset contains a payment outside the fixed fixture shape")
            items_by_dataset[item.dataset_id].append(
                {
                    "payment_id": item.payment_id,
                    "payer_id": item.payer_id,
                    "payee_id": item.payee_id,
                    "amount_fen": item.amount_fen,
                    "currency": item.currency,
                    "purpose": item.purpose,
                }
            )
        for dataset in datasets:
            actual_items = items_by_dataset[dataset.dataset_id]
            if not 1 <= len(actual_items) <= 1000:
                raise _blocked("A generated Dataset has an unexpected number of payment items")
            if [item["payment_id"] for item in actual_items] != [f"payment-{i:06d}" for i in range(1, len(actual_items) + 1)]:
                raise _blocked("A generated Dataset payment sequence is incomplete")
            expected_items = await _expected_generated_items(owner_id, dataset.seed, len(actual_items))
            if actual_items != expected_items:
                raise _blocked("A generated Dataset payload differs from its persisted seed")
            if dataset.state == "DRAFT":
                if dataset.dataset_digest is not None or dataset.frozen_bytes is not None:
                    raise _blocked("A DRAFT Dataset contains frozen-content metadata")
            else:
                from tools.contracts.canonical_encoding import encode_dataset

                encoded = encode_dataset(expected_items)
                if dataset.dataset_digest != hashlib.sha256(encoded).hexdigest() or dataset.frozen_bytes != encoded:
                    raise _blocked("A FROZEN Dataset differs from its persisted canonical bytes")

        run_rows = await (
            RunMetadata.filter(dataset_id__in=dataset_ids)
            .using_db(transaction)
            .select_for_update()
            .order_by("run_id")
        )
        if any(row.owner_id != owner_id for row in run_rows):
            raise _blocked("A generated Dataset is referenced by a Run owned by another actor")
        run_ids = [str(row.run_id) for row in run_rows]
        for row in run_rows:
            if (
                str(uuid.UUID(str(row.run_id))) != str(row.run_id)
                or row.state not in _TERMINAL_STATES
                or not isinstance(row.result_snapshot, dict)
                or row.result_snapshot.get("run_id") != str(row.run_id)
                or row.result_snapshot.get("state") != row.state
                or row.result_snapshot.get("config") != row.config_snapshot
                or row.config_snapshot.get("dataset_id") != str(row.dataset_id)
                or row.config_snapshot.get("dataset_digest") != row.dataset_digest
                or row.config_snapshot.get("generator_version") != GENERATOR_VERSION
            ):
                raise _blocked("A generated Run is not a persisted, internally consistent terminal result")

        if run_ids:
            attempts = await AttemptRecord.filter(run_id__in=[uuid.UUID(value) for value in run_ids]).using_db(transaction)
            if any(attempt.state not in _TERMINAL_ATTEMPT_STATES or attempt.ended_at is None for attempt in attempts):
                raise _blocked("A terminal Run retains an open or unconfirmed Attempt record")
            acceptances = await Acceptance.filter(run_id__in=[uuid.UUID(value) for value in run_ids]).using_db(transaction)
            if any(result.state == "PENDING" for result in acceptances):
                raise _blocked("A terminal Run retains a pending item decision")
            for run_id in run_ids:
                if not _preflight_run_directory(runs_root, run_id):
                    continue

            # Preserve the required FK RESTRICT deletion order.  All filters
            # derive from the actor and exact generated Dataset IDs above.
            run_uuids = [uuid.UUID(value) for value in run_ids]
            counts["runs"] = len(run_uuids)
            await RunEventRecord.filter(run_id__in=run_uuids).using_db(transaction).delete()
            await AttemptRecord.filter(run_id__in=run_uuids).using_db(transaction).delete()
            await Acceptance.filter(run_id__in=run_uuids).using_db(transaction).delete()
            await RunContextRecord.filter(run_id__in=run_uuids).using_db(transaction).delete()
            await RunMetadata.filter(run_id__in=run_uuids, owner_id=owner_id).using_db(transaction).delete()

        counts["datasets"] = len(dataset_ids)
        await PaymentItem.filter(dataset_id__in=dataset_ids).using_db(transaction).delete()
        await Dataset.filter(
            dataset_id__in=dataset_ids,
            owner_id=owner_id,
            generator_version=GENERATOR_VERSION,
        ).using_db(transaction).delete()

    # Private Run directories are removed only after the transaction deleted
    # the matching owned Run rows.  No orphan UUID directory is ever inferred
    # to belong to this actor on a later invocation.
    for run_id in run_ids:
        if _remove_run_directory(runs_root, run_id):
            counts["run_directories"] += 1
    return counts


async def _run_reset(paths: dict[str, Any], bank, runs_root: Path) -> dict[str, Any]:
    from tortoise import Tortoise

    from app import fastapi_app
    from app.core.config import APP_SETTINGS

    if fastapi_app is None:
        raise _blocked("The original application model registry is unavailable")
    if os.environ.get("DEMO_MODE") != "true":
        raise _blocked("The selected P10 database is not initialized as an isolated demo profile")
    # Import the actual route graph before Tortoise model initialization.  This
    # uses the profile-bound P10 application and never supplies a DB override.
    from worker.pqc.entrypoint import app as _real_app  # noqa: F401

    await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
    try:
        owner_id = await _actor_owner_id_async(paths, bank)
        counts = await _delete_owned_generated_data(owner_id, runs_root)
        return {"status": "reset", "profile_id": paths["profile_id"], **counts}
    finally:
        await Tortoise.close_connections()


async def _actor_owner_id_async(paths: dict[str, Any], bank) -> str:
    """Async form used after Tortoise is initialized."""
    actor_path = paths["application"] / "actor.json"
    try:
        actor = json.loads(bank.read(actor_path, 4096).decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (OSError, RuntimeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _blocked("The selected profile actor file is unavailable or invalid") from exc
    if (
        not isinstance(actor, dict)
        or set(actor) != {"schema_version", "project_id", "profile_id", "username", "password"}
        or actor.get("schema_version") != "1.0.0"
        or actor.get("project_id") != PROJECT_ID
        or actor.get("profile_id") != paths["profile_id"]
        or not isinstance(actor.get("username"), str)
        or len(actor["username"]) != 16
    ):
        raise _blocked("The private actor file does not match the selected profile")
    from app.core.data_scope import DataScopeType
    from app.system.init_data import SYSTEM_INIT_DATA
    from app.system.models import Role, User

    user = await User.get_or_none(user_name=actor["username"])
    if user is None or user.status_type.value != "1":
        raise _blocked("The private P10 operator account is missing or disabled")
    await user.fetch_related("by_user_roles")
    if {role.role_code for role in user.by_user_roles} != {"R_PQC_OPERATOR"}:
        raise _blocked("The private P10 actor no longer has its exact operator role")
    operator_role = await Role.get_or_none(role_code="R_PQC_OPERATOR")
    if (
        operator_role is None
        or operator_role.status_type.value != "1"
        or operator_role.data_scope != DataScopeType.self_
    ):
        raise _blocked("The private P10 operator role no longer has its fixed self scope")
    seed_names = {seed["user_name"] for seed in SYSTEM_INIT_DATA["users"]}
    users = await User.all().prefetch_related("by_user_roles")
    if {candidate.user_name for candidate in users} != seed_names | {actor["username"]}:
        raise _blocked("The selected P10 database no longer has its exact provisioned user set")
    operators = [
        candidate
        for candidate in users
        if {role.role_code for role in candidate.by_user_roles} == {"R_PQC_OPERATOR"}
        and candidate.status_type.value == "1"
    ]
    if len(operators) != 1 or operators[0].id != user.id or actor["username"] in seed_names:
        raise _blocked("The private actor is not the unique provisioned P10 operator")
    return str(user.id)


def reset() -> dict[str, Any]:
    paths = configure()
    bank = configured_runtime().bank
    runs_root = _checked_runs_root(paths)
    # The lifecycle manager must first cancel every owned nonterminal Run via
    # the real API and wait for its explicit terminal state.  This command only
    # runs after API/worker shutdown, while the root profile lock and marker
    # remain live.
    with _exclusive_worker_slot(paths, bank):
        async def operation() -> dict[str, Any]:
            return await _run_reset(paths, bank, runs_root)

        return asyncio.run(operation())


def main() -> None:
    parser = argparse.ArgumentParser(description="Remove only generated P10 demo Runs and Datasets from one fixed profile")
    parser.add_argument(
        "--yes-test-data",
        action="store_true",
        help="confirm removal of this selected P10 profile's generated demo data",
    )
    arguments = parser.parse_args()
    if not arguments.yes_test_data:
        parser.error("--yes-test-data is required")
    try:
        print(json.dumps(reset(), sort_keys=True, separators=(",", ":")))
    except Exception as exc:
        # Avoid exposing private paths, credential text, SQL, or user data.
        print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}, sort_keys=True))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
