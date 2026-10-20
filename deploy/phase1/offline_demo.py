"""P10 real-browser demo adapter draft; do not execute during preparation.

The fixed config, isolated services, static server and actor are owned by the
future deploy/phase1 implementation. Runs are submitted only through the real
browser UI and continue through worker.pqc.engine; this file only launches the
browser and independently reconciles its safe observation with the real ORM.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import UUID

from native.core.process_control import stop_group

STATIC_ORIGIN = "http://127.0.0.1:19528"
API_PREFIX = "/api/v1/business/pqc/v1"
DEMO_SCHEMA = "P10_OFFLINE_DEMO_PLAN_1"
OBSERVATION_SCHEMA = "P10_OFFLINE_BROWSER_OBSERVATION_1"
MAX_OBSERVATION_BYTES = 1024 * 1024
DEMO_DEADLINE_SECONDS = 2400
CLEANUP_RESERVE_SECONDS = 120
MAX_BROWSER_PHASE_SECONDS = 1800
BROWSER_CLEANUP_RESERVE_SECONDS = 20
MAX_BROWSER_OUTPUT_BYTES = 64 * 1024
MAX_SCREENSHOT_BYTES = 16 * 1024 * 1024
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
SOURCE_HASH_FILES = {
    "namespace.py": Path("deploy/phase1/namespace.py"),
    "browser_driver.mjs": Path("deploy/phase1/browser_driver.mjs"),
    "boundary.ts": Path("web/src/service/pqc/generated/boundary.ts"),
    "experiment-flow.mjs": Path("tests/experiments/experiment-flow.mjs"),
}
CREATE_SCREENSHOTS = (
    "tamper-100-terminal.png",
    "classical-1000-terminal.png",
    "hybrid-1000-terminal.png",
    "history-classical.png",
    "history-hybrid.png",
)
_PROFILE_PATH_KEYS = {
    "profile_id",
    "project_id",
    "runtime_root",
    "framework_root",
    "application",
    "database",
    "runs",
    "redis_database",
}
EXPECTED_UI_LABELS = {
    "指令已受理": "accepted",
    "验签拒绝": "rejected",
    "未发送": "not_sent",
    "结果待确认": "unknown",
    "尚待处理": "pending",
}


class DemoPreparationError(RuntimeError):
    """Safe boundary failure; messages never contain credential contents."""


def _raw_now() -> float:
    if not hasattr(time, "CLOCK_MONOTONIC_RAW"):
        raise DemoPreparationError("fixed RAW monotonic clock is unavailable")
    value = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    if not math.isfinite(value):
        raise DemoPreparationError("fixed RAW monotonic clock returned a nonfinite value")
    return value


def _remaining(deadline: float, *, reserve: float = 0) -> float:
    if not math.isfinite(deadline):
        raise DemoPreparationError("fixed whole-demo deadline is invalid")
    remaining = deadline - _raw_now() - reserve
    if remaining <= 0:
        raise DemoPreparationError("fixed whole-demo RAW deadline or cleanup reserve expired")
    return remaining


async def _await_before_deadline(awaitable: Any, deadline: float) -> Any:
    timeout = _remaining(deadline)
    try:
        return await asyncio.wait_for(awaitable, timeout=timeout)
    except asyncio.TimeoutError:
        raise DemoPreparationError("a fixed ORM operation exceeded the whole-demo deadline") from None


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DemoPreparationError("duplicate private JSON member")
        result[key] = value
    return result


def _read_owned_json(path: Path, *, maximum: int, expected_keys: set[str]) -> dict[str, Any]:
    if not path.is_absolute():
        raise DemoPreparationError("configured private file path is not absolute")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > maximum:
            raise DemoPreparationError("configured private file identity, mode, or size is refused")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            raw = source.read(maximum + 1)
    finally:
        os.close(descriptor)
    if len(raw) > maximum:
        raise DemoPreparationError("configured private file exceeds its fixed bound")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DemoPreparationError("configured private JSON is invalid") from None
    if not isinstance(value, dict) or set(value) != expected_keys:
        raise DemoPreparationError("configured private JSON member set is invalid")
    return value


def _bind_fixed_config(supplied: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Bind the caller's closed profile_paths() mapping to deploy.phase1.config.

    The only extra mapping member is a release-frozen demo_plan containing the
    two deterministic seeds and the exact classic/PQ implementation triples.
    All filesystem locations are derived from profile_paths(), never argv.
    """
    if not isinstance(supplied, dict) or set(supplied) != _PROFILE_PATH_KEYS | {"demo_plan"}:
        raise DemoPreparationError("fixed P10 profile mapping has an unexpected shape")
    profile = supplied.get("profile_id")
    if profile not in {"main", "clean"} or supplied.get("project_id") != PROJECT_ID:
        raise DemoPreparationError("fixed P10 profile or project identity differs")

    # These are the actual closed API in .plan/prep/p10-config/config.py.
    # The acceptance caller passes its profile_paths() result; configure()
    # revalidates owner, namespace, selected DB, Redis, provision marker, and
    # the live P07 runtime before any ORM connection is opened here.
    from deploy.phase1.config import configure, configured_runtime

    actual = configure(profile)
    if set(actual) != _PROFILE_PATH_KEYS or any(supplied[key] != actual[key] for key in _PROFILE_PATH_KEYS):
        raise DemoPreparationError("supplied profile mapping differs from the bound P10 config")
    paths = dict(actual)
    runtime_root = Path(paths["runtime_root"])
    application = Path(paths["application"])
    if (
        paths["project_id"] != PROJECT_ID
        or runtime_root.is_symlink()
        or application.is_symlink()
        or application.parent != runtime_root
        or Path(paths["database"]) != application / "application.sqlite3"
        or Path(paths["runs"]).parent != runtime_root
    ):
        raise DemoPreparationError("profile paths differ from the fixed P10 layout")
    if profile not in {"main", "clean"}:
        raise DemoPreparationError("P10 profile is not one of the two fixed profiles")

    plan = supplied["demo_plan"]
    if not isinstance(plan, dict) or set(plan) != {"dataset_seed_100", "dataset_seed_1000", "classical_algorithm", "pqc_algorithm"}:
        raise DemoPreparationError("fixed release demo plan has an unexpected shape")
    checked_plan = _demo_plan(plan)
    repo_root = Path(configured_runtime().bank.REPO)
    if repo_root.is_symlink() or repo_root.resolve(strict=True) != repo_root:
        raise DemoPreparationError("bound repository root is not canonical")
    return paths, checked_plan, repo_root


def _write_private_json(path: Path, value: dict[str, Any]) -> None:
    payload = (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _persist_history_immutability(output: Path, observed: dict[str, Any]) -> dict[str, Any]:
    """Add the ORM-verified history fact to the owned repeat-phase observation."""
    from uuid import uuid4

    path = output / "browser-observation.json"
    try:
        valid_attempt_name = UUID(output.parent.name).hex == output.parent.name
    except ValueError:
        valid_attempt_name = False
    if output.name != "repeat-query" or not valid_attempt_name or output.is_symlink() or output.resolve(strict=True) != output or path.is_symlink() or path.resolve(strict=True) != path:
        raise DemoPreparationError("repeat-query observation path is outside the fixed owned attempt")
    parent_info = output.stat(follow_symlinks=False)
    if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid() or stat.S_IMODE(parent_info.st_mode) != 0o700:
        raise DemoPreparationError("repeat-query observation directory is not private")
    original = _read_owned_json(
        path,
        maximum=MAX_OBSERVATION_BYTES,
        expected_keys={
            "schema",
            "phase",
            "status",
            "formal_pass",
            "assertions",
            "run_ids",
            "dataset_ids",
            "request_counts",
            "max_outstanding_by_interface",
            "errors",
            "screenshots",
            "notes",
            "playwright_version",
            "demo",
            "repeat_query",
        },
    )
    if original != observed:
        raise DemoPreparationError("repeat-query observation changed before database reconciliation")
    original_info = path.lstat()
    if (
        not stat.S_ISREG(original_info.st_mode)
        or original_info.st_uid != os.getuid()
        or original_info.st_nlink != 1
        or stat.S_IMODE(original_info.st_mode) != 0o600
        or original_info.st_size > MAX_OBSERVATION_BYTES
    ):
        raise DemoPreparationError("repeat-query observation identity is not private")

    repeat = original.get("repeat_query")
    if not isinstance(repeat, dict) or repeat.get("repeat_gets_read_only") is not True or repeat.get("new_run_posts") != 0:
        raise DemoPreparationError("browser repeat-query observation did not prove GET-only behavior")
    repeat["history_fingerprints_unchanged"] = True
    serialized = (json.dumps(original, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("ascii")
    if len(serialized) > MAX_OBSERVATION_BYTES:
        raise DemoPreparationError("reconciled repeat-query observation exceeds its fixed size bound")

    directory_fd = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW)
    temporary_name = f".repeat-query-{uuid4().hex}.json"
    temporary_identity: tuple[int, int] | None = None
    try:
        opened_parent = os.fstat(directory_fd)
        if (opened_parent.st_dev, opened_parent.st_ino) != (parent_info.st_dev, parent_info.st_ino):
            raise DemoPreparationError("repeat-query directory changed during its open")
        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_fd,
        )
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            temporary = os.fstat(stream.fileno())
            temporary_identity = (temporary.st_dev, temporary.st_ino)
            if not stat.S_ISREG(temporary.st_mode) or temporary.st_uid != os.getuid() or temporary.st_nlink != 1 or stat.S_IMODE(temporary.st_mode) != 0o600:
                raise DemoPreparationError("temporary repeat-query file is not private")
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        current = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (original_info.st_dev, original_info.st_ino):
            raise DemoPreparationError("repeat-query observation changed before its atomic update")
        os.replace(temporary_name, path.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
        final_info = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
        if not stat.S_ISREG(final_info.st_mode) or final_info.st_uid != os.getuid() or final_info.st_nlink != 1 or stat.S_IMODE(final_info.st_mode) != 0o600 or final_info.st_size != len(serialized):
            raise DemoPreparationError("reconciled repeat-query observation failed its private identity check")
    finally:
        try:
            try:
                leftover = os.stat(temporary_name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                leftover = None
            if leftover is not None:
                if (
                    temporary_identity is None
                    or not stat.S_ISREG(leftover.st_mode)
                    or leftover.st_uid != os.getuid()
                    or leftover.st_nlink != 1
                    or (leftover.st_dev, leftover.st_ino) != temporary_identity
                ):
                    raise DemoPreparationError("temporary repeat-query file changed identity; refusing cleanup")
                os.unlink(temporary_name, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)

    reread = _read_owned_json(
        path,
        maximum=MAX_OBSERVATION_BYTES,
        expected_keys={
            "schema",
            "phase",
            "status",
            "formal_pass",
            "assertions",
            "run_ids",
            "dataset_ids",
            "request_counts",
            "max_outstanding_by_interface",
            "errors",
            "screenshots",
            "notes",
            "playwright_version",
            "demo",
            "repeat_query",
        },
    )
    if reread != original or reread["repeat_query"].get("history_fingerprints_unchanged") is not True:
        raise DemoPreparationError("reconciled repeat-query observation differs from the verified projection")
    return reread


def _demo_plan(plan: dict[str, Any]) -> dict[str, Any]:
    # The release caller obtains these exact triples from the frozen registry
    # declaration. The browser independently requires them in the authenticated
    # capabilities response before using the real UI selector.
    value = {"schema": DEMO_SCHEMA, **plan}
    for field in ("dataset_seed_100", "dataset_seed_1000"):
        if type(value[field]) is not int or not 0 <= value[field] <= 0xFFFFFFFF:
            raise DemoPreparationError("fixed synthetic Dataset seed is outside uint32")
    for field in ("classical_algorithm", "pqc_algorithm"):
        triple = value[field]
        if set(triple) != {"algorithm_id", "parameter_set_id", "implementation_id"} or any(not isinstance(item, str) or not item or len(item) > 64 for item in triple.values()):
            raise DemoPreparationError("fixed signature triple is invalid")
    if (
        value["classical_algorithm"].get("algorithm_id") != "ecdsa"
        or value["classical_algorithm"].get("parameter_set_id") != "p256-sha256"
        or value["pqc_algorithm"].get("algorithm_id") != "ml-dsa"
        or value["pqc_algorithm"].get("parameter_set_id") != "65"
    ):
        raise DemoPreparationError("fixed demo must use the frozen ECDSA and ML-DSA baseline families")
    return value


def _private_child_directory(path: Path) -> None:
    if path.exists() or path.is_symlink():
        raise DemoPreparationError("owned demo attempt path already exists")
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise DemoPreparationError("owned demo attempt directory identity is invalid")


def _prepare_browser_tooling(repo_root: Path, web_root: Path, attempt_root: Path) -> Path:
    """Copy the integrated fixed driver/boundary into private staged WEB tooling."""
    driver = repo_root / "deploy/phase1/browser_driver.mjs"
    boundary = repo_root / "web/src/service/pqc/generated/boundary.ts"
    experiment_flow = repo_root / "tests/experiments/experiment-flow.mjs"
    for source in (driver, boundary, experiment_flow):
        if source.is_symlink() or source.resolve(strict=True) != source or not source.is_file():
            raise DemoPreparationError("integrated browser driver or generated boundary source is not canonical")

    if attempt_root.parent != attempt_root.parent.resolve(strict=True) or not attempt_root.is_dir() or attempt_root.is_symlink():
        raise DemoPreparationError("owned demo attempt directory is not canonical")
    if UUID(attempt_root.name).hex != attempt_root.name:
        raise DemoPreparationError("owned demo attempt identifier is malformed")

    private_tools_parent = web_root / ".pqc-tooling"
    tooling_root = private_tools_parent / "p10"
    destination = tooling_root / attempt_root.name
    created_directories: list[tuple[Path, Path, int, int]] = []
    destination_created = False
    destination_identity: tuple[int, int] | None = None

    def create_or_check_private_directory(path: Path, parent: Path) -> None:
        if path.parent != parent or parent.is_symlink() or parent.resolve(strict=True) != parent:
            raise DemoPreparationError("browser tooling directory parent is not canonical")
        try:
            path.mkdir(mode=0o700, exist_ok=False)
            created_info = path.lstat()
            created_directories.append((path, parent, created_info.st_dev, created_info.st_ino))
            os.chmod(path, 0o700, follow_symlinks=False)
        except FileExistsError:
            pass
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700 or path.is_symlink() or path.resolve(strict=True) != path:
            raise DemoPreparationError("private staged tooling directory identity or mode is invalid")

    try:
        if not destination.is_absolute() or destination.parent != tooling_root:
            raise DemoPreparationError("browser tooling destination is outside its fixed workspace")
        for directory, parent in ((private_tools_parent, web_root), (tooling_root, private_tools_parent)):
            create_or_check_private_directory(directory, parent)
        if destination.exists() or destination.is_symlink():
            raise DemoPreparationError("current browser tooling destination already exists")
        destination.mkdir(mode=0o700, exist_ok=False)
        destination_created = True
        destination_info = destination.lstat()
        destination_identity = (destination_info.st_dev, destination_info.st_ino)
        os.chmod(destination, 0o700, follow_symlinks=False)
        destination_info = destination.lstat()
        if (
            not stat.S_ISDIR(destination_info.st_mode)
            or destination_info.st_uid != os.getuid()
            or stat.S_IMODE(destination_info.st_mode) != 0o700
            or destination.is_symlink()
            or (destination_info.st_dev, destination_info.st_ino) != destination_identity
            or destination.resolve(strict=True).parent != tooling_root.resolve(strict=True)
        ):
            raise DemoPreparationError("new browser tooling destination failed its private identity check")
        destination_descriptor = os.open(
            destination,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            opened_info = os.fstat(destination_descriptor)
            if (opened_info.st_dev, opened_info.st_ino) != (destination_info.st_dev, destination_info.st_ino):
                raise DemoPreparationError("browser tooling directory changed during its open")
            _copy_private_tooling_file(driver, destination_descriptor, "driver.mjs")
            _copy_private_tooling_file(boundary, destination_descriptor, "boundary.ts")
            _copy_private_tooling_file(experiment_flow, destination_descriptor, "experiment-flow.mjs")
        finally:
            os.close(destination_descriptor)
        final_info = destination.lstat()
        if (
            not stat.S_ISDIR(final_info.st_mode)
            or final_info.st_uid != os.getuid()
            or stat.S_IMODE(final_info.st_mode) != 0o700
            or destination.is_symlink()
            or (final_info.st_dev, final_info.st_ino) != destination_identity
            or destination.resolve(strict=True).parent != tooling_root.resolve(strict=True)
        ):
            raise DemoPreparationError("browser tooling destination changed after the bounded copy")
        return destination
    except BaseException:
        try:
            if destination_created:
                if destination_identity is None:
                    raise DemoPreparationError("new tooling directory identity was unavailable for rollback")
                _remove_browser_tooling(
                    destination,
                    web_root,
                    expected_identity=destination_identity,
                    allow_mode_repair=True,
                )
            for directory, parent, device, inode in reversed(created_directories):
                _remove_created_empty_directory(directory, parent, expected_identity=(device, inode))
        except Exception:
            raise DemoPreparationError("private browser tooling rollback was incomplete; preserve the exact path for recovery") from None
        raise


def _copy_private_tooling_file(source: Path, destination_directory_fd: int, name: str) -> None:
    source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    destination_fd: int | None = None
    try:
        source_info = os.fstat(source_fd)
        if not stat.S_ISREG(source_info.st_mode):
            raise DemoPreparationError("browser tooling source is not a regular file")
        destination_fd = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=destination_directory_fd,
        )
        with os.fdopen(os.dup(source_fd), "rb") as source_stream:
            with os.fdopen(os.dup(destination_fd), "wb") as destination_stream:
                shutil.copyfileobj(source_stream, destination_stream)
                destination_stream.flush()
                os.fsync(destination_stream.fileno())
        os.fchmod(destination_fd, 0o600)
        destination_info = os.fstat(destination_fd)
        if not stat.S_ISREG(destination_info.st_mode) or destination_info.st_uid != os.getuid() or destination_info.st_nlink != 1 or stat.S_IMODE(destination_info.st_mode) != 0o600:
            raise DemoPreparationError("copied browser tooling file failed its private identity check")
    finally:
        os.close(source_fd)
        if destination_fd is not None:
            os.close(destination_fd)


def _remove_created_empty_directory(path: Path, parent: Path, *, expected_identity: tuple[int, int]) -> None:
    if path.parent != parent or parent.is_symlink() or parent.resolve(strict=True) != parent:
        raise DemoPreparationError("created tooling directory cleanup boundary changed")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_dev, info.st_ino) != expected_identity or path.is_symlink() or path.resolve(strict=True) != path:
        raise DemoPreparationError("created tooling directory changed identity; refusing cleanup")
    path.rmdir()


def _remove_browser_tooling(
    tooling: Path,
    web_root: Path,
    *,
    expected_identity: tuple[int, int] | None = None,
    allow_mode_repair: bool = False,
) -> None:
    expected_parent = web_root / ".pqc-tooling/p10"
    try:
        valid_uuid_name = UUID(tooling.name).hex == tooling.name
    except ValueError:
        valid_uuid_name = False
    if (
        tooling.is_symlink()
        or tooling.parent != expected_parent
        or expected_parent.is_symlink()
        or expected_parent.parent.is_symlink()
        or expected_parent.resolve(strict=True) != expected_parent
        or expected_parent.parent.resolve(strict=True) != expected_parent.parent
        or not valid_uuid_name
        or tooling.resolve(strict=True).parent != expected_parent.resolve(strict=True)
    ):
        raise DemoPreparationError("private browser tooling cleanup path is not the owned P10 child")
    info = tooling.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or tooling.is_symlink() or (expected_identity is not None and (info.st_dev, info.st_ino) != expected_identity):
        raise DemoPreparationError("private browser tooling cleanup identity changed")
    if stat.S_IMODE(info.st_mode) != 0o700:
        if not allow_mode_repair:
            raise DemoPreparationError("private browser tooling cleanup mode changed")
        os.chmod(tooling, 0o700, follow_symlinks=False)
        info = tooling.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700 or tooling.is_symlink():
            raise DemoPreparationError("new tooling directory could not be safely normalized for rollback")
    allowed_names = {"driver.mjs", "boundary.ts", "experiment-flow.mjs"}
    children = list(tooling.iterdir())
    if any(child.name not in allowed_names for child in children):
        raise DemoPreparationError("private browser tooling contains an unexpected cleanup entry")
    for child in children:
        child_info = child.lstat()
        if not stat.S_ISREG(child_info.st_mode) or child_info.st_uid != os.getuid() or child_info.st_nlink != 1 or child.is_symlink():
            raise DemoPreparationError("private browser tooling child changed identity; refusing cleanup")
    for child in children:
        child.unlink()
    tooling.rmdir()
    if tooling.exists() or tooling.is_symlink():
        raise DemoPreparationError("private browser tooling cleanup did not complete")


def _browser_environment(
    paths: dict[str, Any],
    repo_root: Path,
    *,
    phase: str,
    output: Path,
    plan: Path,
    prior: Path | None,
    font_config_path: str,
    phase_budget_ms: int,
) -> dict[str, str]:
    stage_root = Path(paths["framework_root"]) / "p08-stage"
    web_root = stage_root / "project/web"
    node = repo_root / ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
    browser_root = stage_root / "browsers"
    library_root = stage_root / "browser-libs/usr/lib/x86_64-linux-gnu"
    if not node.is_file() or not (web_root / "node_modules/@playwright/test/package.json").is_file():
        raise DemoPreparationError("locked Node or private staged Playwright dependency is unavailable")
    if not browser_root.is_dir() or not library_root.is_dir():
        raise DemoPreparationError("private offline browser or its locked library directory is unavailable")
    if (
        not Path(font_config_path).is_absolute()
        or not Path(font_config_path).is_file()
        or Path(font_config_path).is_symlink()
        or type(phase_budget_ms) is not int
        or not 0 < phase_budget_ms <= MAX_BROWSER_PHASE_SECONDS * 1000
    ):
        raise DemoPreparationError("fixed Chromium font reference or phase budget is unavailable")
    environment = {
        "HOME": str(Path.home()),
        "PATH": f"{node.parent}:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TZ": "UTC",
        "LD_LIBRARY_PATH": str(library_root),
        "PLAYWRIGHT_BROWSERS_PATH": str(browser_root),
        "PQFIN_P10_BROWSER_LIBRARY_PATH": str(library_root),
        "PQFIN_P10_FONT_CONFIG": font_config_path,
        "PQFIN_P10_PHASE_BUDGET_MS": str(phase_budget_ms),
        "PQFIN_P10_DEMO_PHASE": phase,
        "PQFIN_P10_DEMO_OUTPUT": str(output),
        "PQFIN_P10_DEMO_ACTOR_FILE": str(Path(paths["application"]) / "actor.json"),
        "PQFIN_P10_DEMO_PLAN": str(plan),
        "PQFIN_P10_DEMO_PROFILE_ID": paths["profile_id"],
    }
    if prior is not None:
        environment["PQFIN_P10_DEMO_CREATE_OBSERVATION"] = str(prior)
    else:
        environment.pop("PQFIN_P10_DEMO_CREATE_OBSERVATION", None)
    return environment


def _launch_browser(
    paths: dict[str, Any],
    repo_root: Path,
    *,
    phase: str,
    output: Path,
    tooling: Path,
    plan: Path,
    prior: Path | None,
    font_config_path: str,
    deadline: float,
) -> dict[str, Any]:
    parent_wait_budget = min(MAX_BROWSER_PHASE_SECONDS, _remaining(deadline))
    driver_budget = parent_wait_budget - BROWSER_CLEANUP_RESERVE_SECONDS
    if driver_budget <= 0:
        raise DemoPreparationError("whole-demo deadline leaves no bounded browser cleanup reserve")
    environment = _browser_environment(
        paths,
        repo_root,
        phase=phase,
        output=output,
        plan=plan,
        prior=prior,
        font_config_path=font_config_path,
        phase_budget_ms=int(driver_budget * 1000),
    )
    node = repo_root / ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
    process = subprocess.Popen(
        [str(node), str(tooling / "driver.mjs")],
        cwd=Path(paths["framework_root"]) / "p08-stage/project/web",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        umask=0o077,
    )
    stdout = b""
    try:
        stdout, _ = process.communicate(timeout=parent_wait_budget)
    except subprocess.TimeoutExpired:
        if process.poll() is None:
            stop_group(process, kind="p10-offline-browser")
        try:
            stdout, _ = process.communicate(timeout=min(5, _remaining(deadline)))
        except subprocess.TimeoutExpired:
            raise DemoPreparationError("owned browser process did not close inside its cleanup reserve") from None
        raise DemoPreparationError("fixed browser phase exceeded its remaining RAW deadline") from None
    finally:
        if process.poll() is None:
            stop_group(process, kind="p10-offline-browser")
    _remaining(deadline)
    if process.returncode != 0 or len(stdout) > MAX_BROWSER_OUTPUT_BYTES:
        raise DemoPreparationError("fixed browser driver failed or exceeded bounded output")
    try:
        line = stdout.decode("utf-8").strip().splitlines()[-1]
        metadata = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError, IndexError):
        raise DemoPreparationError("browser driver did not emit its bounded redacted completion record") from None
    if metadata.get("status") != "OBSERVED" or metadata.get("phase") != phase or metadata.get("output_file") != str(output / "browser-observation.json"):
        raise DemoPreparationError("browser driver completion record does not match its fixed phase")
    return metadata


def _read_observation(output: Path, *, phase: str) -> dict[str, Any]:
    file = output / "browser-observation.json"
    value = _read_owned_json(
        file,
        maximum=MAX_OBSERVATION_BYTES,
        expected_keys={
            "schema",
            "phase",
            "status",
            "formal_pass",
            "assertions",
            "run_ids",
            "dataset_ids",
            "request_counts",
            "max_outstanding_by_interface",
            "errors",
            "screenshots",
            "notes",
            "playwright_version",
            "demo",
            "repeat_query",
        }
        if phase == "repeat-query"
        else {
            "schema",
            "phase",
            "status",
            "formal_pass",
            "assertions",
            "run_ids",
            "dataset_ids",
            "request_counts",
            "max_outstanding_by_interface",
            "errors",
            "screenshots",
            "notes",
            "playwright_version",
            "demo",
        },
    )
    if value["schema"] != OBSERVATION_SCHEMA or value["phase"] != phase or value["status"] != "OBSERVED" or value["formal_pass"] is not False:
        raise DemoPreparationError("browser observation is not a bounded real observation for this phase")
    assertions = value["assertions"]
    if not isinstance(assertions, list) or not assertions or any(item.get("passed") is not True for item in assertions):
        raise DemoPreparationError("one or more real browser assertions failed")
    if value["errors"] != []:
        raise DemoPreparationError("browser reported a redacted console, page, or control API error")
    if not isinstance(value["request_counts"], dict):
        raise DemoPreparationError("browser request observation is malformed")
    return value


def _ui_count_map(visible: dict[str, str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for label, key in EXPECTED_UI_LABELS.items():
        value = visible.get(label)
        if not isinstance(value, str) or not value.replace(",", "").isdigit():
            raise DemoPreparationError("browser summary count is missing or nonnumeric")
        counts[key] = int(value.replace(",", ""))
    return counts


def _result_fingerprint(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _fixed_file_sha256(path: Path, *, maximum: int, private: bool) -> str:
    if not path.is_absolute() or path.is_symlink() or path.resolve(strict=True) != path:
        raise DemoPreparationError("fixed P10 evidence file path is not canonical")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > maximum:
            raise DemoPreparationError("fixed P10 evidence file is not a bounded regular file")
        if private and (info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise DemoPreparationError("private P10 evidence file ownership or mode is invalid")
        digest = hashlib.sha256()
        remaining = maximum + 1
        while remaining:
            block = os.read(descriptor, min(1024 * 1024, remaining))
            if not block:
                break
            digest.update(block)
            remaining -= len(block)
        if remaining == 0:
            raise DemoPreparationError("fixed P10 evidence file exceeded its read bound")
        return digest.hexdigest()
    finally:
        os.close(descriptor)


def _source_hashes(repo_root: Path) -> dict[str, str]:
    fixed = {"offline_demo.py": Path(__file__).resolve(strict=True), **{name: repo_root / path for name, path in SOURCE_HASH_FILES.items()}}
    if fixed["offline_demo.py"].is_symlink() or fixed["offline_demo.py"].stat().st_size > 2 * 1024 * 1024:
        raise DemoPreparationError("integrated offline demo source is not the fixed bounded file")
    result: dict[str, str] = {}
    for name, path in fixed.items():
        result[name] = _fixed_file_sha256(path, maximum=4 * 1024 * 1024, private=False)
    return result


def _screenshot_hashes(output: Path, observation: dict[str, Any], *, phase: str) -> list[dict[str, str]]:
    names = observation.get("screenshots")
    expected = list(CREATE_SCREENSHOTS) if phase == "create" else []
    if names != expected:
        raise DemoPreparationError("browser screenshot set differs from the fixed phase contract")
    result: list[dict[str, str]] = []
    for name in expected:
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".png"):
            raise DemoPreparationError("browser screenshot name is outside its fixed allowlist")
        result.append({"name": name, "sha256": _fixed_file_sha256(output / name, maximum=MAX_SCREENSHOT_BYTES, private=True)})
    return result


def _safe_count_projection(counts: dict[str, Any]) -> dict[str, int]:
    keys = ("total", "accepted", "rejected", "not_sent", "unknown", "pending")
    result = {key: counts.get(key) for key in keys}
    if any(type(value) is not int or value < 0 for value in result.values()):
        raise DemoPreparationError("committed result count projection is malformed")
    return result


def _validate_public_technical_details(details: Any, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
    if not isinstance(details, list) or len(details) != 2 or len(runs) != 3:
        raise DemoPreparationError("visible public details must cover only the two exact history Runs")

    def fact(value: Any, *, allow_bool: bool = False) -> bool:
        if not isinstance(value, dict) or set(value) != {"value", "state", "reason"}:
            return False
        state = value.get("state")
        content = value.get("value")
        reason = value.get("reason")
        if state == "UNKNOWN":
            return content is None and isinstance(reason, str) and bool(reason) and len(reason) <= 256
        if state != "OBSERVED" or reason is not None:
            return False
        return (allow_bool and type(content) is bool) or (isinstance(content, str) and bool(content) and len(content) <= 256)

    for detail, run in zip(details, runs[1:], strict=True):
        if (
            not isinstance(detail, dict)
            or set(detail) != item_keys
            or detail.get("source") != "visible_dashboard_DOM"
            or detail.get("run_id") != run.get("run_id")
            or detail.get("tls_profile_id") != run.get("tls_profile_id")
            or not isinstance(detail.get("packet_id"), str)
            or not isinstance(detail.get("request_id"), str)
            or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", detail["packet_id"])
            or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", detail["request_id"])
            or not re.fullmatch(r"[0-9a-f]{64}", str(detail.get("dom_sha256", "")))
            or _result_fingerprint({key: value for key, value in detail.items() if key != "dom_sha256"}) != detail.get("dom_sha256")
        ):
            raise DemoPreparationError("public detail is not hash-bound to the exact visible Run/packet/request record")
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
            or tls["actual_group"].get("value") not in {"X25519", "X25519MLKEM768"}
        ):
            raise DemoPreparationError("visible TLS/certificate public fact projection is malformed")
        refs = detail.get("evidence_refs")
        if (
            not isinstance(refs, list)
            or not refs
            or any(
                not isinstance(ref, dict)
                or set(ref) != {"kind", "controlled_ref", "sha256"}
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", str(ref.get("kind", "")))
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", str(ref.get("controlled_ref", "")))
                or ".." in ref["controlled_ref"]
                or not re.fullmatch(r"[0-9a-f]{64}", str(ref.get("sha256", "")))
                for ref in refs
            )
        ):
            raise DemoPreparationError("visible public details lack their exact safe evidence references")
    return details


def _g04_projection(
    paths: dict[str, Any],
    repo_root: Path,
    browser_attempt_id: str,
    records: list[dict[str, Any]],
    persisted: dict[str, dict[str, Any]],
    created: dict[str, Any],
    created_output: Path,
    repeated: dict[str, Any],
    repeated_output: Path,
) -> dict[str, Any]:
    run_rows: list[dict[str, Any]] = []
    datasets: dict[str, dict[str, Any]] = {}
    for record in records:
        run_id = record["run_id"]
        saved = persisted[run_id]
        run = saved["run"]
        context = saved["context"]
        config_projection = {
            "run_id": run_id,
            "dataset_id": record["dataset_id"],
            "dataset_digest": record["dataset_digest"],
            "algorithm": record["algorithm"],
            "tls_profile_id": record["tls_profile_id"],
            "terminal_state": run.state,
            "tamper_fault_enabled": record["tamper"],
        }
        run_rows.append({
            "run_id": run_id,
            "dataset_id": record["dataset_id"],
            "dataset_digest": record["dataset_digest"],
            "item_count": record["item_count"],
            "algorithm": record["algorithm"],
            "tls_profile_id": record["tls_profile_id"],
            "state": run.state,
            "tamper_fault_enabled": record["tamper"],
            "counts": _safe_count_projection(saved["counts"]),
            "attempt_count": saved["attempt_count"],
            "key_id": context["key_id"],
            "public_key_digest": context["public_key_digest"],
            "config_sha256": _result_fingerprint(config_projection),
            "result_sha256": saved["result_fingerprint"],
            "acceptance_sha256": saved["acceptance_fingerprint"],
            "attempt_sha256": saved["attempt_fingerprint"],
        })
        datasets[record["dataset_id"]] = {
            "dataset_id": record["dataset_id"],
            "dataset_digest": record["dataset_digest"],
            "item_count": record["item_count"],
            "state": "FROZEN",
        }

    if len(datasets) != 2 or sum(item["item_count"] for item in datasets.values()) != 1100:
        raise DemoPreparationError("fixed Dataset projection does not contain 100 and 1000 synthetic items")
    created_screenshots = _screenshot_hashes(created_output, created, phase="create")
    repeated_screenshots = _screenshot_hashes(repeated_output, repeated, phase="repeat-query")
    source_hashes = _source_hashes(repo_root)
    from deploy.phase1 import assets

    build_inputs = assets._expected_build_inputs()
    source_snapshot_sha256 = build_inputs.get("ui_source_snapshot_sha256")
    source_evidence_sha256 = build_inputs.get("ui_evidence_sha256")
    if any(not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value) for value in (source_snapshot_sha256, source_evidence_sha256)):
        raise DemoPreparationError("frozen P08 source snapshot or evidence digest is invalid")
    if UUID(browser_attempt_id).hex != browser_attempt_id:
        raise DemoPreparationError("browser observation attempt identifier is malformed")
    if (
        repeated.get("repeat_query", {}).get("repeat_gets_read_only") is not True
        or repeated.get("repeat_query", {}).get("new_run_posts") != 0
        or repeated.get("repeat_query", {}).get("run_ids") != [run_rows[1]["run_id"], run_rows[2]["run_id"]]
    ):
        raise DemoPreparationError("real repeat-query phase did not preserve the exact read-only history contract")
    public_details = _validate_public_technical_details(created.get("demo", {}).get("public_technical_details"), run_rows)
    if repeated.get("demo", {}).get("public_technical_details") != public_details:
        raise DemoPreparationError("repeat-query visible details differ from the original bound DOM observations")

    def browser_phase(value: dict[str, Any]) -> dict[str, Any]:
        assertions = value["assertions"]
        names = [item.get("name") for item in assertions]
        if any(not isinstance(name, str) or not name or len(name) > 200 for name in names):
            raise DemoPreparationError("browser assertion names are outside their fixed projection")
        return {
            "phase": value["phase"],
            "assertion_count": len(names),
            "assertions_sha256": _result_fingerprint({"assertions": names}),
            "request_counts_sha256": _result_fingerprint(value["request_counts"]),
            "playwright_version": value["playwright_version"],
        }

    return {
        "schema": "P10_G04_SANITIZED_OBSERVATION_1",
        "formal_pass": False,
        "profile_id": paths["profile_id"],
        "browser_attempt_id": browser_attempt_id,
        "run_ids": [item["run_id"] for item in run_rows],
        "dataset_ids": sorted(datasets),
        "runs": run_rows,
        "datasets": sorted(datasets.values(), key=lambda item: item["item_count"]),
        "source_snapshot_sha256": source_snapshot_sha256,
        "source_evidence_sha256": source_evidence_sha256,
        "create_run_posts": created["request_counts"].get(f"POST {API_PREFIX}/runs", 0),
        "repeat_query": {
            "run_ids": repeated.get("repeat_query", {}).get("run_ids"),
            "new_run_posts": repeated.get("repeat_query", {}).get("new_run_posts"),
            "repeat_gets_read_only": repeated["repeat_query"]["repeat_gets_read_only"],
            "history_fingerprints_unchanged": True,
        },
        "repeat_gets_read_only": repeated["repeat_query"]["repeat_gets_read_only"],
        "history_fingerprints_unchanged": True,
        "browser_phases": [browser_phase(created), browser_phase(repeated)],
        "screenshots": created_screenshots + repeated_screenshots,
        "source_sha256": source_hashes,
        "public_technical_details": public_details,
        "actor_secret_exported": False,
        "token_exported": False,
        "private_key_exported": False,
        "raw_business_fields_exported": False,
    }


async def _read_persisted_runs(user_id: int, run_records: list[dict[str, Any]], deadline: float) -> dict[str, dict[str, Any]]:
    from app.business.pqc.domain.models import Acceptance, AttemptRecord, Dataset, PaymentItem, RunContextRecord, RunMetadata
    from app.business.pqc.orchestration import runtime_files

    results: dict[str, dict[str, Any]] = {}
    for record in run_records:
        run_id = UUID(record["run_id"])
        run = await _await_before_deadline(RunMetadata.filter(run_id=run_id, owner_id=str(user_id)).first(), deadline)
        if run is None or run.result_snapshot is None:
            raise DemoPreparationError("browser Run is not persisted for the isolated demo actor")
        dataset = await _await_before_deadline(Dataset.filter(dataset_id=run.dataset_id, owner_id=str(user_id)).first(), deadline)
        if dataset is None or dataset.state != "FROZEN" or dataset.dataset_digest != run.dataset_digest:
            raise DemoPreparationError("Run is not bound to an actor-owned frozen Dataset")
        dataset_count = await _await_before_deadline(PaymentItem.filter(dataset_id=dataset.dataset_id).count(), deadline)
        if dataset_count != record["item_count"]:
            raise DemoPreparationError("persisted Dataset item count differs from the real browser selection")
        context_row = await _await_before_deadline(RunContextRecord.filter(run_id=run_id).first(), deadline)
        context = None if context_row is None else context_row.context_snapshot
        if not isinstance(context, dict):
            raise DemoPreparationError("actual worker RunContext is missing")
        config = run.config_snapshot
        if (
            str(run.dataset_id) != record["dataset_id"]
            or run.dataset_digest != record["dataset_digest"]
            or config.get("dataset_id") != record["dataset_id"]
            or config.get("dataset_digest") != record["dataset_digest"]
            or config.get("algorithm") != record["algorithm"]
            or config.get("tls_profile_id") != record["tls_profile_id"]
            or run.state != record["state"]
            or run.result_snapshot.get("state") != run.state
        ):
            raise DemoPreparationError("immutable Run config or committed Result differs from the browser observation")
        result = run.result_snapshot
        counts = result.get("counts")
        if not isinstance(counts, dict) or counts.get("total") != record["item_count"]:
            raise DemoPreparationError("committed RunResult total is invalid")
        items = await _await_before_deadline(Acceptance.filter(run_id=run_id).all(), deadline)
        acceptance_counts = Counter(item.state for item in items)
        if len(items) != record["item_count"] or len(result.get("attempts", [])) != record["attempt_count"]:
            raise DemoPreparationError("committed item or Attempt list length differs from the fixed Dataset/packetization")
        if record["tamper"]:
            rejected = [item for item in items if item.state == "REJECTED"]
            if len(rejected) != 1 or rejected[0].valid is not False or rejected[0].reason_code != "SIGNATURE_INVALID":
                raise DemoPreparationError("tamper Run lacks its one real SIGNATURE_INVALID item result")
        elif any(item.state != "ACCEPTED" or item.valid is not True or item.reason_code is not None for item in items):
            raise DemoPreparationError("baseline Run contains a non-accepted or reason-bearing item result")
        for key in ("accepted", "rejected", "not_sent", "unknown", "pending"):
            state = {"accepted": "ACCEPTED", "rejected": "REJECTED", "not_sent": "NOT_SENT", "unknown": "UNKNOWN", "pending": "PENDING"}[key]
            if counts.get(key) != acceptance_counts[state]:
                raise DemoPreparationError(f"persisted Acceptance partition differs for {key}")
        for key, value in _ui_count_map(record["ui_counts"]).items():
            if counts.get(key) != value:
                raise DemoPreparationError(f"real UI count differs from the committed Result for {key}")
        attempts = await _await_before_deadline(AttemptRecord.filter(run_id=run_id).all(), deadline)
        if len(attempts) != record["attempt_count"]:
            raise DemoPreparationError("persisted HTTP Attempt count differs from fixed packetization")
        if any(item.state != "CONFIRMED" or item.http_status != 200 or item.duplicate for item in attempts):
            raise DemoPreparationError("one or more actual transport Attempts are not uniquely confirmed")
        if len({str(item.packet_id) for item in attempts}) != len(attempts) or len({str(item.request_id) for item in attempts}) != len(attempts):
            raise DemoPreparationError("transport packet/request identities are not unique")
        acceptance_projection = [
            {
                "payment_id": item.payment_id,
                "state": item.state,
                "valid": item.valid,
                "reason_code": item.reason_code,
                "payload_digest": item.payload_digest,
                "accepted_at": item.accepted_at.isoformat() if item.accepted_at is not None else None,
                "payment_snapshot": item.payment_snapshot,
            }
            for item in sorted(items, key=lambda row: row.payment_id)
        ]
        attempt_projection = [
            {
                "attempt_id": str(item.attempt_id),
                "packet_id": str(item.packet_id),
                "request_id": str(item.request_id),
                "state": item.state,
                "duplicate": item.duplicate,
                "payment_ids": item.payment_ids,
                "started_at": item.started_at.isoformat(),
                "ended_at": item.ended_at.isoformat() if item.ended_at is not None else None,
                "reason_code": item.reason_code,
                "http_status": item.http_status,
                "response_snapshot": item.response_snapshot,
            }
            for item in sorted(attempts, key=lambda row: (str(row.packet_id), str(row.request_id)))
        ]
        if (
            context.get("run_id") != str(run_id)
            or context.get("dataset_id") != record["dataset_id"]
            or context.get("dataset_digest") != record["dataset_digest"]
            or context.get("algorithm_id") != record["algorithm"]["algorithm_id"]
            or context.get("parameter_set_id") != record["algorithm"]["parameter_set_id"]
            or context.get("tls_profile_id") != record["tls_profile_id"]
            or not isinstance(context.get("key_id"), str)
            or not isinstance(context.get("public_key_digest"), str)
            or len(context.get("public_key_digest", "")) != 64
            or any(character not in "0123456789abcdef" for character in context.get("public_key_digest", ""))
        ):
            raise DemoPreparationError("RunContext differs from the browser selected configuration")
        experiment = runtime_files.policy(str(run_id))
        if record["tamper"]:
            if experiment.get("fault_plan") != "first-amount-plus-one":
                raise DemoPreparationError("tamper demonstration did not use the fixed real transport fault")
        elif experiment.get("fault_plan") is not None:
            raise DemoPreparationError("normal baseline Run unexpectedly has a fault plan")
        results[str(run_id)] = {
            "run": run,
            "dataset": dataset,
            "context": context,
            "counts": dict(counts),
            "acceptance_counts": dict(acceptance_counts),
            "attempt_count": len(attempts),
            "result_fingerprint": _result_fingerprint(result),
            "acceptance_fingerprint": _result_fingerprint(acceptance_projection),
            "attempt_fingerprint": _result_fingerprint(attempt_projection),
        }
    return results


def _assert_demo_shape(observation: dict[str, Any], actor_user_id: int) -> list[dict[str, Any]]:
    del actor_user_id  # Ownership is enforced by the ORM lookup, not a browser field.
    demo = observation.get("demo")
    if not isinstance(demo, dict) or set(demo) != {
        "tamper_100",
        "classical_1000",
        "hybrid_1000",
        "same_1000_dataset_id",
        "same_1000_dataset_digest",
        "create_run_posts",
        "history_path",
        "history_run_ids",
        "public_technical_details",
    }:
        raise DemoPreparationError("fixed demo observation has an unexpected record shape")
    records: list[dict[str, Any]] = []
    for name, size, attempts, tamper in (("tamper_100", 100, 1, True), ("classical_1000", 1000, 10, False), ("hybrid_1000", 1000, 10, False)):
        value = demo.get(name)
        if not isinstance(value, dict) or value.get("item_count", size) != size or value.get("tamper") is not tamper:
            raise DemoPreparationError(f"fixed demo record {name} is malformed")
        value = dict(value)
        value["item_count"] = size
        value["attempt_count"] = attempts
        counts = _ui_count_map(value.get("ui_counts", {}))
        if tamper:
            if value.get("state") != "COMPLETED_WITH_REJECTIONS" or counts["accepted"] != 99 or counts["rejected"] != 1:
                raise DemoPreparationError("fixed tamper Run did not display the expected actual outcome")
        elif value.get("state") != "COMPLETED" or counts != {"accepted": 1000, "rejected": 0, "not_sent": 0, "unknown": 0, "pending": 0}:
            raise DemoPreparationError("1000-item baseline Run did not display a fully confirmed result")
        records.append(value)
    classical, hybrid = records[1], records[2]
    if (
        demo["create_run_posts"] != 3
        or len(set(observation["run_ids"])) != 3
        or set(observation["run_ids"]) != {item["run_id"] for item in records}
        or classical["dataset_id"] != hybrid["dataset_id"]
        or classical["dataset_digest"] != hybrid["dataset_digest"]
        or classical["dataset_id"] != demo["same_1000_dataset_id"]
        or classical["dataset_digest"] != demo["same_1000_dataset_digest"]
        or classical["run_id"] == hybrid["run_id"]
        or classical["tls_profile_id"] != "tls-classical-v1"
        or hybrid["tls_profile_id"] != "tls-hybrid-v1"
    ):
        raise DemoPreparationError("fixed 1000-item comparison does not bind two Run identities to one Dataset")
    if demo["history_run_ids"] != [classical["run_id"], hybrid["run_id"]]:
        raise DemoPreparationError("history UI did not expose the exact comparison Runs")
    _validate_public_technical_details(demo["public_technical_details"], records)
    return records


async def _run_complete_offline_browser_demo(profile_config: dict[str, Any]) -> dict[str, Any]:
    started_at = _raw_now()
    deadline = started_at + DEMO_DEADLINE_SECONDS
    work_deadline = deadline - CLEANUP_RESERVE_SECONDS
    _remaining(work_deadline)
    # The P10 release acceptance wrapper supplies profile_paths() plus one
    # release-frozen demo_plan. The actual deploy.phase1.config.configure()
    # validates profile ownership and binds the same P07 runtime. No argv,
    # browser input, or environment value can select a path or endpoint.
    paths, plan, repo_root = _bind_fixed_config(profile_config)
    actor_path = Path(paths["application"]) / "actor.json"
    from deploy.phase1.provision import _read_actor

    credential = _read_actor(actor_path, profile=paths["profile_id"])
    actor_name = credential["username"]
    credential.clear()
    del credential

    output_parent = Path(paths["application"]) / "p10-demo-observations"
    if output_parent.is_symlink():
        raise DemoPreparationError("private observation directory must not be symlinked")
    output_parent.mkdir(mode=0o700, exist_ok=True)
    parent_info = output_parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid() or stat.S_IMODE(parent_info.st_mode) != 0o700:
        raise DemoPreparationError("private observation directory must be owned mode 0700")
    from uuid import uuid4

    attempt_root = output_parent / uuid4().hex
    _private_child_directory(attempt_root)
    plan_path = attempt_root / "demo-plan.json"
    _write_private_json(plan_path, plan)
    create_output = attempt_root / "create"
    repeat_output = attempt_root / "repeat-query"
    create_output.mkdir(mode=0o700)
    repeat_output.mkdir(mode=0o700)
    web_root = Path(paths["framework_root"]) / "p08-stage/project/web"
    if web_root.is_symlink() or web_root.resolve(strict=True) != web_root or not web_root.is_dir():
        raise DemoPreparationError("private P08 staged WEB workspace is unavailable or noncanonical")
    tooling: Path | None = None
    database_open = False
    actor_id = 0
    try:
        tooling = _prepare_browser_tooling(repo_root, web_root, attempt_root)
        _remaining(work_deadline)
        from tests.ui.pqc.browser_fonts import font_config

        font_config_path = font_config()
        _remaining(work_deadline)
        # configure() has already bound APP_SETTINGS to the selected P10 DB.
        # This read-only ORM connection does not migrate or initialize data.
        from tortoise import Tortoise

        from app.core.config import APP_SETTINGS
        from app.system.models import User

        await _await_before_deadline(Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM), work_deadline)
        database_open = True
        from app.business.pqc.domain.models import Acceptance, AttemptRecord, Dataset, PaymentItem, RunMetadata

        actor = await _await_before_deadline(User.filter(user_name=actor_name).first(), work_deadline)
        if actor is None:
            raise DemoPreparationError("isolated demo actor no longer resolves in its owned database")
        actor_id = actor.id
        del actor
        owned_runs = await _await_before_deadline(RunMetadata.filter(owner_id=str(actor_id)).count(), work_deadline)
        owned_datasets = await _await_before_deadline(Dataset.filter(owner_id=str(actor_id)).count(), work_deadline)
        if owned_runs != 0 or owned_datasets != 0:
            raise DemoPreparationError("selected isolated profile already contains actor-owned demo business rows")

        _launch_browser(
            paths,
            repo_root,
            phase="create",
            output=create_output,
            tooling=tooling,
            plan=plan_path,
            prior=None,
            font_config_path=font_config_path,
            deadline=work_deadline,
        )
        created = _read_observation(create_output, phase="create")
        records = _assert_demo_shape(created, actor_id)
        before = await _read_persisted_runs(actor_id, records, work_deadline)
        run_total = await _await_before_deadline(RunMetadata.filter(owner_id=str(actor_id)).count(), work_deadline)
        if run_total != 3:
            raise DemoPreparationError("actual UI demo did not create exactly three owned Runs")
        dataset_ids = {item["dataset"].dataset_id for item in before.values()}
        payment_total = 0
        for dataset_id in dataset_ids:
            payment_total += await _await_before_deadline(PaymentItem.filter(dataset_id=dataset_id).count(), work_deadline)
        dataset_total = await _await_before_deadline(Dataset.filter(owner_id=str(actor_id)).count(), work_deadline)
        if dataset_total != 2 or len(dataset_ids) != 2 or payment_total != 1100:
            raise DemoPreparationError("actual UI demo did not retain exactly the two intended synthetic Datasets")
        acceptance_total = await _await_before_deadline(Acceptance.filter(run_id__in=[UUID(key) for key in before]).count(), work_deadline)
        if acceptance_total != 2100:
            raise DemoPreparationError("actual Runs do not contain exactly 2100 unique item result rows")
        attempt_total = await _await_before_deadline(AttemptRecord.filter(run_id__in=[UUID(key) for key in before]).count(), work_deadline)
        if attempt_total != 21:
            raise DemoPreparationError("actual Runs do not contain the fixed 1+10+10 transport Attempts")

        contexts = [value["context"] for value in before.values()]
        if len({item["key_id"] for item in contexts}) != 3 or len({item["public_key_digest"] for item in contexts}) != 3:
            raise DemoPreparationError("the real RunContexts do not prove three distinct per-Run signing keys")
        tamper = next(item for item in records if item["tamper"])
        tamper_counts = before[tamper["run_id"]]["counts"]
        if tamper_counts.get("accepted") != 99 or tamper_counts.get("rejected") != 1:
            raise DemoPreparationError("actual committed C verification did not reject only the tampered first payload")

        _launch_browser(
            paths,
            repo_root,
            phase="repeat-query",
            output=repeat_output,
            tooling=tooling,
            plan=plan_path,
            prior=create_output / "browser-observation.json",
            font_config_path=font_config_path,
            deadline=work_deadline,
        )
        repeated = _read_observation(repeat_output, phase="repeat-query")
        if (
            repeated.get("repeat_query", {}).get("repeat_gets_read_only") is not True
            or repeated.get("repeat_query", {}).get("new_run_posts") != 0
            or set(repeated.get("repeat_query", {}).get("run_ids", [])) != {records[1]["run_id"], records[2]["run_id"]}
        ):
            raise DemoPreparationError("repeat history action was not restricted to the exact saved Runs")
        if any(key.startswith("POST ") for key in repeated["request_counts"]):
            raise DemoPreparationError("repeat query issued a business POST")

        after = await _read_persisted_runs(actor_id, records, work_deadline)
        for run_id, prior_state in before.items():
            if (
                after[run_id]["acceptance_counts"] != prior_state["acceptance_counts"]
                or after[run_id]["acceptance_fingerprint"] != prior_state["acceptance_fingerprint"]
                or after[run_id]["attempt_fingerprint"] != prior_state["attempt_fingerprint"]
                or after[run_id]["result_fingerprint"] != prior_state["result_fingerprint"]
            ):
                raise DemoPreparationError("read-only repeat query changed Acceptance, Attempt, or committed Result rows")
        run_total_after = await _await_before_deadline(RunMetadata.filter(owner_id=str(actor_id)).count(), work_deadline)
        if run_total_after != 3:
            raise DemoPreparationError("repeat query changed the exact Run inventory")

        repeated = _persist_history_immutability(repeat_output, repeated)
        _remaining(work_deadline)
        projection = _g04_projection(
            paths,
            repo_root,
            attempt_root.name,
            records,
            after,
            created,
            create_output,
            repeated,
            repeat_output,
        )
        projection_sha256 = _result_fingerprint(projection)
        _write_private_json(
            attempt_root / "g04-projection.json",
            {
                "schema": "P10_G04_PROJECTION_FILE_1",
                "projection": projection,
                "projection_sha256": projection_sha256,
            },
        )
        _remaining(work_deadline)

        return {
            "status": "OBSERVED",
            "formal_pass": False,
            "run_ids": [item["run_id"] for item in records],
            "dataset_ids": sorted({item["dataset_id"] for item in records}),
            "g04_projection": projection,
            "g04_projection_sha256": projection_sha256,
            "all_real_run_counts_match_database": True,
            "distinct_run_keys_proven_by_public_context": True,
            "historical_gets_left_result_acceptance_attempts_unchanged": True,
            "credentials_exported": False,
            "http_bodies_or_tokens_exported": False,
            "raw_business_fields_exported": False,
        }
    finally:
        try:
            if database_open:
                cleanup_budget = min(30, deadline - _raw_now())
                if cleanup_budget <= 0:
                    raise DemoPreparationError("whole-demo deadline expired before the ORM cleanup reserve")
                try:
                    await asyncio.wait_for(Tortoise.close_connections(), timeout=cleanup_budget)
                except asyncio.TimeoutError:
                    raise DemoPreparationError("ORM connections did not close inside the reserved cleanup budget") from None
        finally:
            if tooling is not None:
                _remove_browser_tooling(tooling, web_root)
        # The actor file and synthetic business rows remain under the isolated
        # profile for the later P10 stop/restart/history gates. Only in-memory
        # credentials and the browser are closed by the driver. Exact private
        # cleanup belongs to the root-owned P10 profile clean action after all
        # gates have consumed this evidence.
        actor_id = 0
        actor_name = ""
        if _raw_now() >= deadline:
            raise DemoPreparationError("whole-demo RAW deadline expired during owned cleanup")


def run_complete_offline_browser_demo(profile_config: dict[str, Any]) -> dict[str, Any]:
    """Run the offline observation draft inside an already-owned P10 profile."""
    return asyncio.run(_run_complete_offline_browser_demo(profile_config))


def main() -> None:
    # This preparation copy is not a release acceptance command. The future
    # approved implementation lives under deploy/phase1 and is invoked only by
    # the P10 root-owned isolated namespace lifecycle.
    raise SystemExit("PREPARATION_ONLY: use the reviewed deploy/phase1 adapter after integration")


if __name__ == "__main__":
    main()
