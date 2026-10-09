"""Independent live P07 acceptance gates; every PASS requires real execution."""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import fcntl
import hashlib
import io
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# This import is stdlib-only. The private app/ORM is configured inside each gate
# before any framework or Tortoise module is imported.
from tests.runs import fixtures  # noqa: E402

GATE_IDS = tuple(f"P07-G{index:02d}" for index in range(1, 8))
MAX_TRACKED_GATE_RUNS = 16
API_NAMES = (
    "pqc.capability.list",
    "pqc.dataset.generate",
    "pqc.dataset.freeze",
    "pqc.dataset.get",
    "pqc.dataset.items",
    "pqc.run.create",
    "pqc.run.list",
    "pqc.run.get",
    "pqc.run.items",
    "pqc.run.events",
    "pqc.run.result",
    "pqc.run.cancel",
    "pqc.run.artifacts",
    "pqc.run.artifact",
)
TERMINAL = {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"}
ACTIVE = {"PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"}
EXPECTED_CASES = (
    ("ecdsa", "p256-sha256", "tls-classical-v1", "X25519"),
    ("ml-dsa", "65", "tls-classical-v1", "X25519"),
    ("ml-dsa", "65", "tls-hybrid-v1", "X25519MLKEM768"),
    ("aigis-sig", "mode2-sm3", "tls-hybrid-v1", "X25519MLKEM768"),
)


class GateStop(Exception):
    """A required assertion failed; its public diagnostic is already recorded."""


def _safe_failure(error: Exception) -> str:
    """Expose fixed setup codes and owned source locations, never exception text."""
    category = type(error).__name__
    if isinstance(error, fixtures.GateSetupError) and len(error.args) == 1:
        code = error.args[0]
        if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", code):
            category += ":" + code
    locations = []
    for frame, lineno in traceback.walk_tb(error.__traceback__):
        path = Path(frame.f_code.co_filename)
        try:
            relative = path.resolve().relative_to(ROOT).as_posix()
        except (OSError, ValueError):
            continue
        if relative.startswith(("tests/runs/", "worker/pqc/", "app/business/pqc/", "tools/contracts/")) and relative.endswith(".py"):
            locations.append(f"{relative}:{lineno}")
    return category + (" at " + ",".join(locations[-5:]) if locations else "")


class Checks:
    def __init__(self, gate_id: str) -> None:
        self.gate_id = gate_id
        self.assertions = 0
        self.failures: list[str] = []

    def check(self, condition: Any, label: str) -> None:
        self.assertions += 1
        if not condition:
            self.failures.append(label)

    def require(self, condition: Any, label: str) -> None:
        self.check(condition, label)
        if not condition:
            raise GateStop(label)

    def equal(self, actual: Any, expected: Any, label: str) -> None:
        self.require(actual == expected, label)


@dataclass
class OwnedWorker:
    process: asyncio.subprocess.Process
    identity: dict[str, Any]


_OWNED_WORKERS: dict[int, OwnedWorker] = {}
_OWNED_WORKER_IDENTITIES: list[dict[str, Any]] = []
_UNREGISTERED_WORKERS: dict[int, tuple[asyncio.subprocess.Process, str]] = {}
_OWNED_GATE_WORKDIRS: list[Path] = []
_GATE_RUN_IDS: set[str] = set()
_RUN_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def _api_error(reply: fixtures.Reply) -> tuple[str | None, str | None]:
    return fixtures.gate_error(reply)


def _active_data(reply: fixtures.Reply) -> dict[str, Any]:
    data = fixtures.require_success(reply)
    if not isinstance(data, dict):
        raise fixtures.GateSetupError("CONTROL_DATA_SHAPE")
    return data


async def _new_dataset(checks: Checks, actor: fixtures.LiveActor, count: int, seed: int) -> dict[str, Any]:
    draft = _active_data(actor.request("POST", "/datasets/generate", {"n": count, "seed": seed}))
    checks.require(draft.get("state") == "DRAFT" and len(draft.get("items", [])) == count, "control API generated the requested owned synthetic Dataset")
    frozen = _active_data(actor.request("POST", f"/datasets/{draft['dataset_id']}/freeze"))
    checks.require(frozen.get("state") == "FROZEN" and frozen.get("dataset_digest"), "framework API froze the Dataset and returned its B05 digest")
    fetched = _active_data(actor.request("GET", f"/datasets/{draft['dataset_id']}"))
    checks.require(fetched.get("dataset_digest") == frozen.get("dataset_digest") and fetched.get("items") == frozen.get("items"), "GET preserves the frozen Dataset bytes and digest")
    return frozen


async def _capabilities(checks: Checks, actor: fixtures.LiveActor) -> dict[str, Any]:
    value = _active_data(actor.request("GET", "/capabilities"))
    checks.require(value.get("demo_mode") in {True, False}, "capabilities are returned by the authenticated P07 route")
    checks.require(isinstance(value.get("algorithms"), list) and isinstance(value.get("tls_profiles"), list), "capability response has algorithm and TLS profile registries")
    return value


def _select_algorithm(checks: Checks, capabilities: dict[str, Any], algorithm_id: str, parameter_set_id: str) -> dict[str, str]:
    matches = [
        record["capability"]
        for record in capabilities["algorithms"]
        if isinstance(record, dict)
        and isinstance(record.get("capability"), dict)
        and record["capability"].get("algorithm_id") == algorithm_id
        and record["capability"].get("parameter_set_id") == parameter_set_id
        and record["capability"].get("available") is True
    ]
    checks.require(len(matches) == 1, f"one real available registry triple exists for {algorithm_id}/{parameter_set_id}")
    selected = matches[0]
    return {key: selected[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}


async def _new_run(
    checks: Checks,
    actor: fixtures.LiveActor,
    dataset: dict[str, Any],
    algorithm: dict[str, str],
    profile_id: str,
    *,
    packet_size: int = 100,
    fault_plan: str | None = None,
) -> dict[str, Any]:
    if len(_GATE_RUN_IDS) >= MAX_TRACKED_GATE_RUNS:
        raise fixtures.GateSetupError("CREATED_RUN_TRACKING_LIMIT")
    body: dict[str, Any] = {
        "datasetId": dataset["dataset_id"],
        "algorithm": {
            "algorithmId": algorithm["algorithm_id"],
            "parameterSetId": algorithm["parameter_set_id"],
            "implementationId": algorithm["implementation_id"],
        },
        "tlsProfileId": profile_id,
        "packetSize": packet_size,
    }
    if fault_plan is not None:
        body["faultPlan"] = fault_plan
    try:
        value = _active_data(actor.request("POST", "/runs", body))
        _track_created_run(value)
    except BaseException:
        # The server may still commit after a client timeout. A one-time ORM
        # discovery cannot prove that late commit impossible; retain identity.
        _cleanup_blocked(checks, "create-outcome-unconfirmed")
        raise
    checks.require(value.get("state") == "QUEUED" and value.get("config", {}).get("dataset_digest") == dataset["dataset_digest"], "control API queued an owned Run bound to the immutable Dataset")
    checks.require(value.get("config", {}).get("packet_timeout_s") == 120, "Run retains the frozen 120-second per-packet timeout")
    return value


def _track_created_run(value: dict[str, Any]) -> str:
    run_id = value.get("run_id")
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        raise fixtures.GateSetupError("CREATED_RUN_ID_INVALID")
    try:
        if str(UUID(run_id)) != run_id:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise fixtures.GateSetupError("CREATED_RUN_ID_INVALID") from None
    if run_id not in _GATE_RUN_IDS and len(_GATE_RUN_IDS) >= MAX_TRACKED_GATE_RUNS:
        raise fixtures.GateSetupError("CREATED_RUN_TRACKING_LIMIT")
    _GATE_RUN_IDS.add(run_id)
    return run_id


def _require_worker_lock_free(checks: Checks, label: str) -> None:
    from app.business.pqc.orchestration import runtime_files

    lock_path = runtime_files.RUNS / "worker.lock"
    if not lock_path.exists():
        return
    if lock_path.is_symlink():
        raise fixtures.GateSetupError("WORKER_LOCK_PATH")
    descriptor = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise fixtures.GateSetupError("WORKER_LOCK_MODE")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            checks.require(False, label)
        else:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            checks.require(True, label)
    finally:
        os.close(descriptor)


async def _assert_clean_gate_start(checks: Checks) -> None:
    """Refuse to enter a gate with any pre-existing queued/active execution."""
    from app.business.pqc.domain.models import RunMetadata
    from app.business.pqc.orchestration import runtime_files

    checks.require(
        not await RunMetadata.filter(state__in=("QUEUED", *ACTIVE)).exists(),
        "no pre-existing queued or active Run can be claimed by this gate",
    )
    checks.require(
        not (runtime_files.RUNS / "p07-cleanup-blocked.json").exists(),
        "no prior P07 cleanup block awaits exact manual recovery",
    )
    active_path = runtime_files.RUNS / "active-worker.json"
    checks.require(not active_path.exists(), "no pre-existing worker recovery record is present at gate entry")
    _require_worker_lock_free(checks, "no live worker holds the frozen global execution lease at gate entry")


async def _status(actor: fixtures.LiveActor, run_id: str) -> dict[str, Any]:
    return _active_data(actor.request("GET", f"/runs/{run_id}"))


async def _wait_terminal(
    checks: Checks,
    actor: fixtures.LiveActor,
    run_id: str,
    *,
    timeout_seconds: float = 660,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    latest: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        latest = await _status(actor, run_id)
        if latest.get("state") in TERMINAL:
            break
        await asyncio.sleep(0.2)
    checks.require(isinstance(latest, dict) and latest.get("state") in TERMINAL, "owned Run reaches an observed terminal state within its frozen run bound")
    return latest  # type: ignore[return-value]


async def _wait_state(
    checks: Checks,
    actor: fixtures.LiveActor,
    run_id: str,
    expected: set[str],
    *,
    timeout_seconds: float = 40,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    latest: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        latest = await _status(actor, run_id)
        if latest.get("state") in expected:
            return latest
        if latest.get("state") in TERMINAL:
            break
        await asyncio.sleep(0.1)
    checks.require(False, "owned Run entered the required live execution state")
    raise GateStop("Run state did not advance")


async def _events(actor: fixtures.LiveActor, run_id: str, *, after_seq: int = 0) -> list[dict[str, Any]]:
    from tools.contracts.validate import validate

    events = fixtures.require_success(actor.request("GET", f"/runs/{run_id}/events?after_seq={after_seq}&limit=200"))
    if not isinstance(events, list) or len(events) > 200 or any(not isinstance(item, dict) for item in events):
        raise fixtures.GateSetupError("RUN_EVENT_SHAPE")
    previous = after_seq
    for event in events:
        validate("run_event", event)
        if event["run_id"] != run_id or event["seq"] <= previous:
            raise fixtures.GateSetupError("RUN_EVENT_SEQUENCE")
        previous = event["seq"]
    return events


async def _all_events(actor: fixtures.LiveActor, run_id: str) -> list[dict[str, Any]]:
    """Read every persisted event through the fixed after_seq control route."""
    events: list[dict[str, Any]] = []
    after_seq = 0
    for _ in range(20):
        page = await _events(actor, run_id, after_seq=after_seq)
        if not page:
            return events
        prior = after_seq
        for event in page:
            seq = event.get("seq")
            if type(seq) is not int or seq <= prior:
                raise fixtures.GateSetupError("RUN_EVENT_SEQUENCE")
            prior = seq
        events.extend(page)
        after_seq = prior
        if len(page) < 200:
            return events
    raise fixtures.GateSetupError("RUN_EVENT_PAGE_LIMIT")


async def _wait_event(
    checks: Checks,
    actor: fixtures.LiveActor,
    run_id: str,
    event_type: str,
    *,
    timeout_seconds: float = 40,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        for event in await _events(actor, run_id):
            if event.get("event_type") == event_type:
                return event
        current = await _status(actor, run_id)
        if current.get("state") in TERMINAL:
            break
        await asyncio.sleep(0.1)
    checks.require(False, f"Run event {event_type} was persisted by the real worker")
    raise GateStop("required worker event was not observed")


async def _start_worker(*, serve: bool = False, capture: bool = False) -> OwnedWorker:
    from worker.pqc.cli import worker_argv

    argv = worker_argv(serve=serve)
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=ROOT,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    return await _register_launched_worker(process, argv)


async def _register_launched_worker(process: asyncio.subprocess.Process, argv: list[str]) -> OwnedWorker:
    try:
        return await _register_fixed_worker(process, argv)
    except BaseException:
        # Never signal a process whose full fixed identity was not obtained.
        # Closing native stdin prevents any target request from being supplied.
        if process.stdin is not None:
            process.stdin.close()
        command_sha = hashlib.sha256(b"\0".join(os.fsencode(value) for value in argv) + b"\0").hexdigest()
        _UNREGISTERED_WORKERS[process.pid] = (process, command_sha)
        raise


async def _register_fixed_worker(process: asyncio.subprocess.Process, argv: list[str]) -> OwnedWorker:
    """Record only a stable post-exec identity matching the prepared fixed argv."""
    expected_sha = hashlib.sha256(b"\0".join(os.fsencode(value) for value in argv) + b"\0").hexdigest()
    stable = None
    for _ in range(100):
        identity = fixtures.safe_proc_identity(process.pid)
        if identity is not None:
            if identity["pid"] != process.pid or identity["uid"] != os.getuid() or identity["pgid"] != process.pid:
                raise fixtures.GateSetupError("WORKER_PROCESS_IDENTITY")
            current_stable = tuple(identity[key] for key in ("pid", "pgid", "start_time", "uid"))
            if stable is None:
                stable = current_stable
            elif stable != current_stable:
                raise fixtures.GateSetupError("WORKER_PROCESS_IDENTITY_CHANGED")
            if identity["command_sha256"] == expected_sha and fixtures.safe_proc_identity(process.pid) == identity:
                worker = OwnedWorker(process, identity)
                _OWNED_WORKERS[process.pid] = worker
                _OWNED_WORKER_IDENTITIES.append(dict(identity))
                return worker
        if process.returncode is not None:
            raise fixtures.GateSetupError("WORKER_PROCESS_EXITED_BEFORE_IDENTITY")
        await asyncio.sleep(0.02)
    raise fixtures.GateSetupError("WORKER_PROCESS_NOT_IDENTIFIED")


def _signal_worker(worker: OwnedWorker, sig: int) -> None:
    current = fixtures.safe_proc_identity(worker.process.pid)
    if current != worker.identity or current["pgid"] != current["pid"] or current["uid"] != os.getuid():
        raise fixtures.GateSetupError("WORKER_IDENTITY_CHANGED")
    os.kill(worker.process.pid, sig)


async def _wait_worker(checks: Checks, worker: OwnedWorker, *, timeout_seconds: float = 660, expect_code: int = 0) -> bytes:
    try:
        if worker.process.stdout is None:
            await asyncio.wait_for(worker.process.wait(), timeout=timeout_seconds)
            raw = b""
        else:
            raw, _ = await asyncio.wait_for(worker.process.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        current = fixtures.safe_proc_identity(worker.process.pid)
        if current == worker.identity and current["pgid"] == current["pid"] and current["uid"] == os.getuid():
            os.kill(worker.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(worker.process.wait(), timeout=15)
            except asyncio.TimeoutError:
                current = fixtures.safe_proc_identity(worker.process.pid)
                if current == worker.identity and current["pgid"] == current["pid"] and current["uid"] == os.getuid():
                    os.kill(worker.process.pid, signal.SIGKILL)
                    await asyncio.wait_for(worker.process.wait(), timeout=5)
        checks.require(False, "fixed P07 worker exits without exceeding the bounded test wait")
        raise GateStop("worker execution exceeded its bounded wait")
    finally:
        if worker.process.returncode is not None:
            _OWNED_WORKERS.pop(worker.process.pid, None)
    checks.equal(worker.process.returncode, expect_code, "fixed CLI worker process returned the expected real exit code")
    return raw


async def _run_worker_once(checks: Checks, *, timeout_seconds: float = 660) -> None:
    worker = await _start_worker()
    await _wait_worker(checks, worker, timeout_seconds=timeout_seconds)


async def _run_result(checks: Checks, actor: fixtures.LiveActor, run_id: str) -> dict[str, Any]:
    result = fixtures.require_success(actor.request("GET", f"/runs/{run_id}/result"))
    checks.require(isinstance(result, dict) and result.get("run_id") == run_id, "authenticated result route returns the committed RunResult for this owner")
    from tools.contracts.business_validation import validate_run_result

    validate_run_result(result)
    return result


def _assert_partition(checks: Checks, result: dict[str, Any]) -> None:
    counts = result.get("counts")
    checks.require(isinstance(counts, dict), "P02 result contains observed workload partitions")
    if not isinstance(counts, dict):
        return
    checks.equal(
        counts.get("accepted", 0) + counts.get("rejected", 0) + counts.get("not_sent", 0) + counts.get("unknown", 0) + counts.get("pending", 0),
        counts.get("total"),
        "persisted item states conserve the frozen Dataset count",
    )
    checks.equal(len(result.get("items", [])), counts.get("total"), "RunResult carries one item state for every real Dataset payment")


def _run_root(run_id: str) -> Path:
    from app.business.pqc.orchestration import runtime_files

    return runtime_files.run_directory(run_id)


def _private_runtime_root() -> Path:
    from profiles.tls.gateway import RUNTIME

    return RUNTIME


def _read_run_private(run_id: str, name: str, maximum: int = 16 * 1024 * 1024) -> bytes:
    return fixtures._private_file(_run_root(run_id) / name, _private_runtime_root(), maximum=maximum)


def _load_run_json(run_id: str, name: str, maximum: int = 16 * 1024 * 1024) -> Any:
    from tools.contracts.canonical_encoding import load_json

    return load_json(_read_run_private(run_id, name, maximum))


def _packet_files(run_id: str) -> list[tuple[Path, dict[str, Any]]]:
    from tools.contracts.canonical_encoding import load_json

    root = _run_root(run_id)
    values = []
    for path in sorted(root.glob("packet-*.json")):
        raw = _read_run_private(run_id, path.name, 16 * 1024 * 1024)
        value = load_json(raw)
        if isinstance(value, dict):
            values.append((path, value))
    return values


def _run_observations(run_id: str) -> list[dict[str, Any]]:
    value = _load_run_json(run_id, "observations.json")
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise fixtures.GateSetupError("OBSERVATION_SHAPE")
    return value


def _algorithm_run_binary(algorithm: dict[str, str]) -> Path:
    from app.business.pqc.bank_transport.service import runner

    registry = runner()
    for component in registry.runners:
        if any(all(manifest[key] == algorithm[key] for key in algorithm) for manifest in component.manifests):
            return Path(component.binary).resolve(strict=True)
    raise fixtures.GateSetupError("NATIVE_RUNNER_NOT_REGISTERED")


def _read_lease() -> dict[str, Any]:
    from app.business.pqc.orchestration import runtime_files

    path = runtime_files.RUNS / "active-worker.json"
    raw = fixtures._private_file(path, _private_runtime_root(), maximum=65536)
    value = fixtures._strict_json(raw)
    if not isinstance(value, dict):
        raise fixtures.GateSetupError("LEASE_SHAPE")
    return value


def _child_records(lease: dict[str, Any]) -> list[dict[str, Any]]:
    children = lease.get("children")
    if not isinstance(children, list) or any(not isinstance(item, dict) or not isinstance(item.get("identity"), dict) for item in children):
        raise fixtures.GateSetupError("LEASE_CHILD_SHAPE")
    for child in children:
        identity = child["identity"]
        if set(identity) != {"pid", "pgid", "start_time", "uid", "command_sha256"}:
            raise fixtures.GateSetupError("LEASE_CHILD_IDENTITY_SHAPE")
        _workspace_path(child.get("workspace"))
    workspaces = lease.get("workspaces")
    if not isinstance(workspaces, list):
        raise fixtures.GateSetupError("LEASE_WORKSPACE_LIST")
    for workspace in workspaces:
        _workspace_path(workspace)
    return children


def _workspace_path(value: Any, *, require_exists: bool = False) -> Path:
    if not isinstance(value, dict) or set(value) != {"kind", "path"} or not isinstance(value.get("kind"), str) or not isinstance(value.get("path"), str):
        raise fixtures.GateSetupError("LEASE_WORKSPACE_SHAPE")
    if value["kind"] not in {"native", "curl"}:
        raise fixtures.GateSetupError("LEASE_WORKSPACE_KIND")
    path = Path(value["path"])
    if not path.is_absolute() or path.is_symlink() or path.resolve(strict=False) != path:
        raise fixtures.GateSetupError("LEASE_WORKSPACE_PATH")
    root_lock = fixtures._strict_json((ROOT / ".plan/environment.lock.json").read_bytes())
    data_root = Path(root_lock.get("runtime_data_root", ""))
    if not data_root.is_absolute() or not path.is_relative_to(data_root):
        raise fixtures.GateSetupError("LEASE_WORKSPACE_BOUNDARY")
    try:
        info = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        if require_exists:
            raise fixtures.GateSetupError("LEASE_WORKSPACE_MISSING") from None
        return path
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise fixtures.GateSetupError("LEASE_WORKSPACE_MODE")
    return path


def _current_full_identity(identity: dict[str, Any]) -> dict[str, Any] | None:
    pid = identity.get("pid")
    if type(pid) is not int:
        return None
    return fixtures.safe_proc_identity(pid)


def _lease_child_is_live(child: dict[str, Any], *, executable: Path | None = None) -> bool:
    identity = child["identity"]
    _workspace_path(child.get("workspace"), require_exists=True)
    current = _current_full_identity(identity)
    if current != identity or identity.get("uid") != os.getuid() or identity.get("pgid") != identity.get("pid"):
        return False
    if executable is not None:
        proc_exe = Path("/proc") / str(identity["pid"]) / "exe"
        try:
            if proc_exe.resolve(strict=True) != executable.resolve(strict=True):
                return False
        except OSError:
            return False
    return True


async def _wait_for_child(
    checks: Checks,
    run_id: str,
    *,
    executable: Path | None = None,
    kind: str | None = None,
    timeout_seconds: float = 60,
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        lease = _read_lease()
        if lease.get("run_id") != run_id:
            await asyncio.sleep(0.05)
            continue
        for child in _child_records(lease):
            workspace = child.get("workspace")
            if kind is not None and (not isinstance(workspace, dict) or workspace.get("kind") != kind):
                continue
            if _lease_child_is_live(child, executable=executable):
                return lease, child
        await asyncio.sleep(0.05)
    checks.require(False, "active-worker lease records a live child with the exact owned process identity")
    raise GateStop("owned child process not observed")


async def _wait_accepted_count(run_id: str, expected: int, *, timeout_seconds: float = 30) -> int:
    from app.business.pqc.domain.models import Acceptance

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        count = await Acceptance.filter(run_id=UUID(run_id), state="ACCEPTED").count()
        if count >= expected:
            return count
        await asyncio.sleep(0.05)
    return await Acceptance.filter(run_id=UUID(run_id), state="ACCEPTED").count()


async def _wait_packet_file(checks: Checks, actor: fixtures.LiveActor, run_id: str, *, timeout_seconds: float = 60) -> tuple[Path, dict[str, Any]]:
    await _wait_event(checks, actor, run_id, "PACKET_SENT", timeout_seconds=timeout_seconds)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        packets = _packet_files(run_id)
        if packets:
            return packets[0]
        await asyncio.sleep(0.05)
    checks.require(False, "the worker persisted the exact packet before its real curl send")
    raise GateStop("packet file missing")


def _run_fixed_packet(profile_id: str, payload: Path, *, timeout_seconds: int = 127) -> dict[str, Any]:
    """Use the P05 fixed OQS curl argv and only the frozen packets URL."""
    from app.business.pqc.transport import client as transport
    from profiles.tls import gateway

    _profile, _verify_url, binary, client_headers, ca_file, _certificate = transport._check_profile(profile_id)
    url = gateway.endpoint_url(profile_id, "packets")
    directory = _private_workdir("negative-curl")
    for name in ("body.bin", "response.headers"):
        _write_private(directory / name, b"")
    argv = transport._curl_argv(binary, profile_id, url, ca_file, client_headers, payload, directory)
    process = subprocess.run(
        argv,
        cwd=ROOT,
        env=transport._safe_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout_seconds,
        check=False,
    )
    stats = None
    try:
        stats = transport.parse_curl_stats(process.stdout)
    except (ValueError, TypeError):
        pass
    raw_headers = _read_private(directory / "response.headers", _private_runtime_root(), 1024 * 1024)
    raw_body = _read_private(directory / "body.bin", _private_runtime_root(), 16 * 1024 * 1024)
    status = request_id = None
    event = None
    if stats is not None and stats["http_code"] != "000":
        try:
            status, request_id, _ = transport._parse_response_headers(raw_headers)
            if int(stats["http_code"]) != status:
                raise ValueError("curl and HTTP header status disagree")
            event = gateway.read_access_event(request_id)
        except (ValueError, TimeoutError, OSError):
            pass
    from tools.contracts.canonical_encoding import load_json

    try:
        body = load_json(raw_body)
    except Exception:
        body = None
    return {"exit_code": process.returncode, "curl_http_code": None if stats is None else stats["http_code"], "http_status": status, "request_id": request_id, "event": event, "body": body}


def _private_workdir(category: str) -> Path:
    if category not in {"negative-curl", "conflict-packet"}:
        raise fixtures.GateSetupError("GATE_WORKDIR_CATEGORY")
    runtime_root = _private_runtime_root()
    fixtures._private_directory(runtime_root)
    gate_root = runtime_root / "gate-work"
    if not gate_root.exists():
        gate_root.mkdir(mode=0o700)
    fixtures._private_directory(gate_root, runtime_root)
    root = gate_root / category
    if not root.exists():
        root.mkdir(mode=0o700)
    fixtures._private_directory(root, gate_root)
    path = root / uuid4().hex
    path.mkdir(mode=0o700)
    fixtures._private_directory(path, root)
    _OWNED_GATE_WORKDIRS.append(path)
    return path


def _write_private(path: Path, raw: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())


def _read_private(path: Path, boundary: Path, maximum: int) -> bytes:
    return fixtures._private_file(path, boundary, maximum=maximum)


def _cleanup_gate_workdirs(checks: Checks) -> None:
    clean = True
    for path in _OWNED_GATE_WORKDIRS:
        path_clean = True
        try:
            if (
                path.is_symlink()
                or path.resolve(strict=True) != path
                or path.parent.name not in {"negative-curl", "conflict-packet"}
                or path.parent.parent != _private_runtime_root() / "gate-work"
                or not path.name.isascii()
                or len(path.name) != 32
                or any(character not in "0123456789abcdef" for character in path.name)
            ):
                clean = False
                continue
            info = path.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                clean = False
                continue
            entries = list(path.iterdir())
            for entry in entries:
                file_info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(file_info.st_mode) or file_info.st_uid != os.getuid() or file_info.st_nlink != 1 or stat.S_IMODE(file_info.st_mode) != 0o600:
                    path_clean = False
                    break
            if path_clean:
                for entry in entries:
                    entry.unlink()
                path.rmdir()
            else:
                clean = False
        except (FileNotFoundError, OSError):
            clean = False
    if clean:
        checks.check(True, "gate-owned private negative-probe workspaces are removed by exact path and mode")
    else:
        _cleanup_blocked(checks, "private-workspace-cleanup")


async def _gate_g01(checks: Checks, actor: fixtures.LiveActor) -> None:
    capabilities = await _capabilities(checks, actor)
    dataset = await _new_dataset(checks, actor, 100, 0x5070001)
    observed: list[dict[str, Any]] = []
    for algorithm_id, parameter_set_id, profile_id, group in EXPECTED_CASES:
        algorithm = _select_algorithm(checks, capabilities, algorithm_id, parameter_set_id)
        run = await _new_run(checks, actor, dataset, algorithm, profile_id, packet_size=100)
        await _run_worker_once(checks)
        await _wait_terminal(checks, actor, run["run_id"])
        result = await _run_result(checks, actor, run["run_id"])
        checks.equal(result["state"], "COMPLETED", f"real {algorithm_id}/{profile_id} worker Run completes")
        checks.equal(result["counts"]["accepted"], 100, f"all 100 real {algorithm_id}/{profile_id} packets are accepted")
        checks.equal(result["counts"]["rejected"], 0, f"real {algorithm_id}/{profile_id} has no rejected payments")
        checks.equal(result["config"]["dataset_digest"], dataset["dataset_digest"], "all four algorithm Runs retain the same frozen Dataset digest")
        checks.require(all(item["state"] == "ACCEPTED" and item["valid"] is True for item in result["items"]), "native C verification and bank acceptance persisted all four real algorithm workloads")
        checks.equal(len(result["attempts"]), 1, "one 100-payment workload uses one actual packet request")
        packet_set = _packet_files(run["run_id"])
        checks.equal(len(packet_set), 1, "one actual immutable packet file was persisted for each G01 Run")
        observations = _run_observations(run["run_id"])
        checks.equal(len(observations), 1, "each packet has one immutable public transport observation")
        observation = observations[0]
        transport = observation.get("transport") or {}
        tls = transport.get("tls") or {}
        actual = tls.get("observed") or {}
        checks.require(transport.get("operation") == "packets" and transport.get("outcome") == "CONFIRMED", "G01 observation is the real accepted packet operation")
        checks.require(
            actual.get("profile_id") == profile_id and actual.get("group") == group and actual.get("protocol") == "TLSv1.3",
            "trusted Nginx event records the actual requested TLS family and negotiated group",
        )
        checks.require(
            actual.get("connection_requests") == "1" and actual.get("session_reused") in {"", "."} and actual.get("early_data") in {"", "0", "."},
            "G01 used one fresh TLS connection with no resumption or early data",
        )
        observed.append({"algorithm": algorithm_id, "profile": profile_id, "build_ids": result.get("build_ids")})
    checks.require(len({entry["algorithm"] for entry in observed}) == 3, "G01 covers ECDSA, ML-DSA, and Aigis real native registrations")
    checks.require(
        sum(entry["profile"] == "tls-classical-v1" for entry in observed) == 2 and sum(entry["profile"] == "tls-hybrid-v1" for entry in observed) == 2,
        "G01 covers two classical and two ML-KEM hybrid connections",
    )


def _g02_serial_evidence_errors(
    run_id: str,
    packets: list[dict[str, Any]],
    attempts: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    transport_records: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> list[str]:
    """Check persisted packet/Attempt/transport/event identity and serial order."""
    errors: list[str] = []

    def fail(label: str) -> None:
        if label not in errors:
            errors.append(label)

    def utc(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            return None

    if not all(isinstance(values, list) for values in (packets, attempts, observations, transport_records, events)):
        return ["G02_EVIDENCE_COLLECTION_SHAPE"]

    packet_by_id: dict[str, dict[str, Any]] = {}
    request_ids: set[str] = set()
    for packet in packets:
        if not isinstance(packet, dict):
            fail("G02_PACKET_SHAPE")
            continue
        packet_id = packet.get("packet_id")
        request_id = packet.get("request_id")
        records = packet.get("records")
        if packet.get("run_id") != run_id or not isinstance(packet_id, str) or not isinstance(request_id, str) or not isinstance(records, list):
            fail("G02_PACKET_IDENTITY")
            continue
        if packet_id in packet_by_id or request_id in request_ids:
            fail("G02_PACKET_IDENTITY_UNIQUE")
        packet_by_id[packet_id] = packet
        request_ids.add(request_id)
    if len(packets) != 10 or len(packet_by_id) != 10 or len(request_ids) != 10:
        fail("G02_EXACTLY_TEN_UNIQUE_PACKETS")

    attempt_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for attempt in attempts:
        if not isinstance(attempt, dict):
            fail("G02_ATTEMPT_SHAPE")
            continue
        packet_id = attempt.get("packet_id")
        request_id = attempt.get("request_id")
        if attempt.get("run_id") != run_id or not isinstance(packet_id, str) or not isinstance(request_id, str):
            fail("G02_ATTEMPT_IDENTITY")
            continue
        key = (packet_id, request_id)
        if key in attempt_by_identity:
            fail("G02_ATTEMPT_IDENTITY_UNIQUE")
        attempt_by_identity[key] = attempt
    if len(attempts) != 10 or set(attempt_by_identity) != {(pid, packet["request_id"]) for pid, packet in packet_by_id.items()}:
        fail("G02_ATTEMPTS_MATCH_PACKETS")

    observation_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for observation in observations:
        if not isinstance(observation, dict):
            fail("G02_OBSERVATION_SHAPE")
            continue
        packet_id = observation.get("packet_id")
        request_id = observation.get("request_id")
        if observation.get("run_id") != run_id or not isinstance(packet_id, str) or not isinstance(request_id, str):
            fail("G02_OBSERVATION_IDENTITY")
            continue
        key = (packet_id, request_id)
        if key in observation_by_identity:
            fail("G02_OBSERVATION_IDENTITY_UNIQUE")
        observation_by_identity[key] = observation
    if len(observations) != 10 or set(observation_by_identity) != set(attempt_by_identity):
        fail("G02_OBSERVATIONS_MATCH_ATTEMPTS")

    transport_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for record in transport_records:
        if not isinstance(record, dict):
            fail("G02_TRANSPORT_EVIDENCE_SHAPE")
            continue
        identities = record.get("identities")
        if not isinstance(identities, dict):
            fail("G02_TRANSPORT_EVIDENCE_IDENTITY")
            continue
        packet_id = identities.get("packet_id")
        request_id = identities.get("request_id")
        if identities.get("run_id") != run_id or identities.get("client_request_id") != request_id or not isinstance(packet_id, str) or not isinstance(request_id, str):
            fail("G02_TRANSPORT_EVIDENCE_IDENTITY")
            continue
        key = (packet_id, request_id)
        if key in transport_by_identity:
            fail("G02_TRANSPORT_EVIDENCE_IDENTITY_UNIQUE")
        transport_by_identity[key] = record
    if len(transport_records) != 10 or set(transport_by_identity) != set(attempt_by_identity):
        fail("G02_TRANSPORT_EVIDENCE_MATCHES_ATTEMPTS")

    packet_events: dict[str, dict[str, dict[str, Any]]] = {}
    event_sequences: set[int] = set()
    for event in events:
        if not isinstance(event, dict) or event.get("run_id") != run_id:
            fail("G02_EVENT_RUN_IDENTITY")
            continue
        event_type = event.get("event_type")
        if event_type not in {"PACKET_SENT", "ATTEMPT_RESULT"}:
            continue
        packet_id = event.get("packet_id")
        seq = event.get("seq")
        if not isinstance(packet_id, str) or type(seq) is not int or seq < 0:
            fail("G02_PACKET_EVENT_IDENTITY")
            continue
        if seq in event_sequences:
            fail("G02_EVENT_SEQUENCE_UNIQUE")
        event_sequences.add(seq)
        pair = packet_events.setdefault(packet_id, {})
        if event_type in pair:
            fail("G02_PACKET_EVENT_UNIQUE")
        pair[event_type] = event
    if len(events) < 20 or len(packet_events) != 10:
        fail("G02_PACKET_EVENT_COUNT")
    if any(set(pair) != {"PACKET_SENT", "ATTEMPT_RESULT"} for pair in packet_events.values()):
        fail("G02_PACKET_EVENT_PAIR")

    ordered: list[tuple[int, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for packet_id, packet in packet_by_id.items():
        request_id = packet["request_id"]
        key = (packet_id, request_id)
        attempt = attempt_by_identity.get(key)
        observation = observation_by_identity.get(key)
        transport_record = transport_by_identity.get(key)
        pair = packet_events.get(packet_id)
        if attempt is None or observation is None or transport_record is None or pair is None or set(pair) != {"PACKET_SENT", "ATTEMPT_RESULT"}:
            continue
        sent, received = pair["PACKET_SENT"], pair["ATTEMPT_RESULT"]
        if sent.get("run_id") != run_id or received.get("run_id") != run_id or sent.get("packet_id") != packet_id or received.get("packet_id") != packet_id:
            fail("G02_EVENT_PACKET_IDENTITY")
        sent_seq, received_seq = sent.get("seq"), received.get("seq")
        if type(sent_seq) is not int or type(received_seq) is not int or sent_seq >= received_seq:
            fail("G02_PACKET_EVENT_ORDER")

        record_ids = [record.get("payment_id") for record in packet.get("records", []) if isinstance(record, dict)]
        if attempt.get("state") != "CONFIRMED" or attempt.get("http_status") != 200 or attempt.get("duplicate") is not False or attempt.get("payment_ids") != record_ids:
            fail("G02_ATTEMPT_CONFIRMED_PACKET_MATCH")
        started_at, ended_at = utc(attempt.get("started_at")), utc(attempt.get("ended_at"))
        if started_at is None or ended_at is None or ended_at < started_at:
            fail("G02_ATTEMPT_TIME_RANGE")

        transport = observation.get("transport")
        tls = transport.get("tls") if isinstance(transport, dict) else None
        tls_observed = tls.get("observed") if isinstance(tls, dict) else None
        if (
            observation.get("outcome") != "CONFIRMED"
            or observation.get("http_status") != 200
            or not isinstance(transport, dict)
            or transport.get("operation") != "packets"
            or transport.get("outcome") != "CONFIRMED"
            or transport.get("http_status") != 200
            or not isinstance(tls_observed, dict)
            or tls_observed.get("run_id") != run_id
            or tls_observed.get("packet_id") != packet_id
            or tls_observed.get("client_request_id") != request_id
        ):
            fail("G02_OBSERVATION_TRANSPORT_IDENTITY")

        evidence_transport = transport_record.get("transport")
        evidence_stats = transport_record.get("curl_write_out")
        stats_raw = evidence_stats.get("raw_json") if isinstance(evidence_stats, dict) else None
        stats_digest = evidence_stats.get("sha256") if isinstance(evidence_stats, dict) else None
        stats_value: Any = None
        if isinstance(stats_raw, str) and isinstance(stats_digest, str):
            try:
                stats_bytes = stats_raw.encode("ascii", errors="strict")
                if hashlib.sha256(stats_bytes).hexdigest() == stats_digest:
                    stats_value = json.loads(stats_raw)
            except (UnicodeError, json.JSONDecodeError, ValueError):
                stats_value = None
        total_raw = stats_value.get("time_total") if isinstance(stats_value, dict) else None
        try:
            total_s = float(total_raw) if isinstance(total_raw, str) else None
        except ValueError:
            total_s = None
        evidence_time = utc(transport_record.get("recorded_at_utc"))
        if (
            transport_record.get("operation") != "packets"
            or transport_record.get("profile_id") != "tls-hybrid-v1"
            or not isinstance(evidence_transport, dict)
            or evidence_transport.get("outcome") != "CONFIRMED"
            or evidence_transport.get("http_status") != 200
            or not isinstance(evidence_stats, dict)
            or evidence_stats.get("parse_status") != "valid"
            or not isinstance(stats_value, dict)
            or stats_value.get("http_code") != "200"
            or isinstance(total_s, bool)
            or not isinstance(total_s, (int, float))
            or not math.isfinite(total_s)
            or total_s <= 0
            or evidence_time is None
        ):
            fail("G02_REAL_CURL_RESPONSE_TIME")

        sent_time, received_time = utc(sent.get("occurred_at")), utc(received.get("occurred_at"))
        sent_elapsed, received_elapsed = sent.get("elapsed_ms"), received.get("elapsed_ms")
        for elapsed in (sent_elapsed, received_elapsed):
            if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or not math.isfinite(elapsed) or elapsed < 0:
                fail("G02_EVENT_ELAPSED_TIME")
        if sent_time is None or received_time is None:
            fail("G02_EVENT_OCCURRED_AT")
        elif evidence_time is not None and not sent_time <= evidence_time <= received_time:
            fail("G02_TRANSPORT_TIME_WITHIN_PACKET_EVENTS")
        if started_at is not None and sent_time is not None and sent_time < started_at:
            fail("G02_ATTEMPT_START_PRECEDES_SEND_EVENT")
        if ended_at is not None and evidence_time is not None and evidence_time >= ended_at.replace(microsecond=0) + timedelta(seconds=1):
            fail("G02_ATTEMPT_END_AFTER_TRANSPORT_EVIDENCE")
        if type(sent_elapsed) in {int, float} and type(received_elapsed) in {int, float} and received_elapsed < sent_elapsed:
            fail("G02_PACKET_EVENT_ELAPSED_ORDER")
        if type(sent_seq) is int:
            ordered.append((sent_seq, sent, received, transport_record))

    ordered.sort(key=lambda value: value[0])
    if len(ordered) != 10:
        fail("G02_COMPLETE_SERIAL_EVIDENCE")
    for index in range(1, len(ordered)):
        _prior_sent_seq, _prior_sent, prior_received, prior_transport = ordered[index - 1]
        current_sent_seq, current_sent, _current_received, _current_transport = ordered[index]
        prior_result_seq = prior_received.get("seq")
        current_elapsed = current_sent.get("elapsed_ms")
        prior_elapsed = prior_received.get("elapsed_ms")
        prior_transport_time = utc(prior_transport.get("recorded_at_utc"))
        current_send_time = utc(current_sent.get("occurred_at"))
        if type(prior_result_seq) is not int or type(current_sent_seq) is not int or prior_result_seq >= current_sent_seq:
            fail("G02_NEXT_SEND_AFTER_PRIOR_RESULT_SEQ")
        if (
            type(prior_elapsed) not in {int, float}
            or type(current_elapsed) not in {int, float}
            or current_elapsed < prior_elapsed
            or prior_transport_time is None
            or current_send_time is None
            or prior_transport_time > current_send_time
        ):
            fail("G02_NEXT_SEND_AFTER_PRIOR_REAL_RESPONSE")
    return errors


def _read_g02_transport_records(run_id: str, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from profiles.tls.gateway import RUNTIME

    records: list[dict[str, Any]] = []
    for observation in observations:
        refs = observation.get("evidence_refs")
        if not isinstance(refs, list):
            raise fixtures.GateSetupError("G02_TRANSPORT_REF_SHAPE")
        matching = [ref for ref in refs if isinstance(ref, dict) and ref.get("kind") == "persistent_packet_evidence"]
        if len(matching) != 1:
            raise fixtures.GateSetupError("G02_TRANSPORT_REF_COUNT")
        ref = matching[0]
        name, expected_digest = ref.get("controlled_ref"), ref.get("sha256")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"(?:bank-verify-[0-9a-f]{32}|p05-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.json", name)
            or not isinstance(expected_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_digest)
        ):
            raise fixtures.GateSetupError("G02_TRANSPORT_REF_INVALID")
        raw = fixtures._private_file(RUNTIME / "evidence" / name, RUNTIME, maximum=65536)
        if hashlib.sha256(raw).hexdigest() != expected_digest:
            raise fixtures.GateSetupError("G02_TRANSPORT_REF_DIGEST")
        value = fixtures._strict_json(raw)
        if not isinstance(value, dict):
            raise fixtures.GateSetupError("G02_TRANSPORT_EVIDENCE_SHAPE")
        records.append(value)
    return records


async def _gate_g02(checks: Checks, actor: fixtures.LiveActor) -> None:
    capabilities = await _capabilities(checks, actor)
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")
    dataset = await _new_dataset(checks, actor, 1000, 0x5070002)
    run = await _new_run(checks, actor, dataset, algorithm, "tls-hybrid-v1", packet_size=100)
    await _run_worker_once(checks)
    await _wait_terminal(checks, actor, run["run_id"])
    result = await _run_result(checks, actor, run["run_id"])
    checks.equal(result["state"], "COMPLETED", "1000-payment ML-DSA hybrid Run completes from the real queue")
    checks.equal(result["counts"]["accepted"], 1000, "all 1000 real ML-DSA hybrid items are accepted")
    checks.equal(result["counts"]["total"], 1000, "RunResult total matches the frozen Dataset size")
    packets = _packet_files(run["run_id"])
    checks.equal(len(packets), 10, "1000 payments are sent in exactly ten packets of 100")
    checks.require(all(len(packet["records"]) == 100 for _, packet in packets), "each G02 packet contains exactly 100 real signed records")
    checks.equal(len({packet["packet_id"] for _, packet in packets}), 10, "all ten packet UUIDs are unique")
    checks.equal(len({packet["request_id"] for _, packet in packets}), 10, "all ten request UUIDs are unique")
    sign = _load_run_json(run["run_id"], "sign.json")
    checks.require(sign.get("operation") == "sign_batch" and len(sign.get("items", [])) == 1000, "one actual native sign_batch covers all 1000 records")
    observations = _run_observations(run["run_id"])
    checks.equal(len(observations), 10, "one and only one immutable transport observation exists per packet")
    transport_records = _read_g02_transport_records(run["run_id"], observations)
    events = await _all_events(actor, run["run_id"])
    serial_errors = _g02_serial_evidence_errors(run["run_id"], [packet for _, packet in packets], result["attempts"], observations, transport_records, events)
    checks.equal(serial_errors, [], "persisted RunEvents, Attempts, curl evidence and TLS observations prove ten real serial packet responses before the next send")
    transports = [item.get("transport") or {} for item in observations]
    observed_tls = [(item.get("tls") or {}).get("observed") or {} for item in transports]
    checks.require(all(item.get("outcome") == "CONFIRMED" and item.get("http_status") == 200 for item in transports), "all ten real OQS curl requests have confirmed HTTP 200 responses")
    checks.require(
        all(item.get("profile_id") == "tls-hybrid-v1" and item.get("group") == "X25519MLKEM768" and item.get("connection_requests") == "1" for item in observed_tls),
        "each G02 request negotiated ML-KEM hybrid TLS over a fresh connection",
    )
    checks.equal(len({item.get("server_connection_id") for item in observed_tls}), 10, "ten packets used ten separately observed TLS connections")
    _assert_partition(checks, result)


async def _gate_g03(checks: Checks, actor: fixtures.LiveActor) -> None:
    capabilities = await _capabilities(checks, actor)
    checks.require(capabilities.get("demo_mode") is True, "the frozen private runtime has its fixed DEMO mode enabled")
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")
    dataset = await _new_dataset(checks, actor, 100, 0x5070003)
    original_digest = dataset["dataset_digest"]
    first = dataset["items"][0]
    run = await _new_run(checks, actor, dataset, algorithm, "tls-classical-v1", packet_size=100, fault_plan="first-amount-plus-one")
    await _run_worker_once(checks)
    await _wait_terminal(checks, actor, run["run_id"])
    result = await _run_result(checks, actor, run["run_id"])
    checks.equal(result["state"], "COMPLETED_WITH_REJECTIONS", "the controlled tamper Run completes with one persisted rejection")
    checks.equal(result["counts"]["accepted"], 99, "99 unmodified signed payments are accepted")
    checks.equal(result["counts"]["rejected"], 1, "exactly the first payment has a real signature rejection")
    rejected = [item for item in result["items"] if item["state"] == "REJECTED"]
    checks.equal(len(rejected), 1, "the item partition contains exactly one rejected payment")
    checks.require(
        rejected[0]["payment_id"] == first["payment_id"] and rejected[0]["reason_code"] == "SIGNATURE_INVALID" and rejected[0]["valid"] is False,
        "first amount-plus-one preserves the old signature and is rejected by native C as SIGNATURE_INVALID",
    )
    after = _active_data(actor.request("GET", f"/datasets/{dataset['dataset_id']}"))
    checks.equal(after["dataset_digest"], original_digest, "the fixed demonstration leaves the original frozen Dataset digest unchanged")
    checks.equal(after["items"], dataset["items"], "the fixed demonstration leaves all 100 original Dataset records unchanged")
    packet_set = _packet_files(run["run_id"])
    checks.equal(len(packet_set), 1, "the fixed 100-payment demonstration uses one real packet")
    from tools.contracts.canonical_encoding import decode_payload

    payload = base64.b64decode(packet_set[0][1]["records"][0]["payload_b64"], validate=True)
    _signed_context, changed = decode_payload(payload)
    checks.equal(changed["amount_fen"], first["amount_fen"] + 1, "the first actual packet payload changes only amount_fen by one fen")
    checks.equal(packet_set[0][1]["records"][0]["payment_id"], first["payment_id"], "the changed signed payload retains the original first payment identity")
    _assert_partition(checks, result)


async def _gate_g04(checks: Checks, actor: fixtures.LiveActor) -> None:
    capabilities = await _capabilities(checks, actor)
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")
    dataset = await _new_dataset(checks, actor, 1000, 0x5070004)
    run = await _new_run(checks, actor, dataset, algorithm, "tls-hybrid-v1", packet_size=100)
    _enable_first_response_hold(checks, run["run_id"])
    worker = await _start_worker()
    packet_path, original_packet = await _wait_packet_file(checks, actor, run["run_id"])
    held_response = await _wait_first_response_held(checks, run["run_id"], original_packet, timeout_seconds=75)

    # The wrapper holds only the original real HTTP response after the bank's
    # exact 100-row acceptance result has committed, so the worker's Run stays
    # active while the duplicate request is sent.
    accepted_count = await _wait_accepted_count(run["run_id"], 100, timeout_seconds=50)
    checks.equal(accepted_count, 100, "the real bank committed the first packet before the exact replay")
    active = await _status(actor, run["run_id"])
    checks.require(active.get("state") in ACTIVE, "the original 1000-item Run remains active while the replay Attempt is recorded")

    from app.business.pqc.business import repository as business
    from app.business.pqc.domain.models import Acceptance
    from app.business.pqc.orchestration import runtime_files
    from app.business.pqc.transport import client as transport
    from native.external.registry import RegistryRunner
    from tools.contracts.canonical_encoding import decode_payload, encode_payload, load_json
    from tools.contracts.errors import ContractError

    context = _load_run_json(run["run_id"], "context.json")
    packet = load_json(_read_run_private(run["run_id"], packet_path.name))
    started_at = fixtures.utc_now()
    replay_attempt = {
        "attempt_id": str(uuid4()),
        "run_id": run["run_id"],
        "packet_id": packet["packet_id"],
        "request_id": packet["request_id"],
        "state": "SENT",
        "duplicate": False,
        "payment_ids": [record["payment_id"] for record in packet["records"]],
        "started_at": started_at,
        "ended_at": None,
        "reason_code": None,
        "http_status": None,
    }
    await business.record_attempt(run["run_id"], replay_attempt)
    try:
        call = await asyncio.to_thread(transport.run_packet, "tls-hybrid-v1", packet_path, context, operation="packets")
        checks.require(call.outcome == "CONFIRMED" and call.http_status == 200 and isinstance(call.verification_result, Mapping), "the P05 frozen OQS sender completed a real exact-packet replay")
        checks.require(call.verification_result.get("duplicate_count") == len(packet["records"]), "the bank reports every replayed item as an already accepted duplicate")
        terminal_replay = dict(replay_attempt, state="CONFIRMED", duplicate=True, ended_at=fixtures.utc_now(), reason_code=None, http_status=200)
        saved = await business.finish_attempt(run["run_id"], replay_attempt["attempt_id"], terminal_replay)
        checks.require(saved["state"] == "CONFIRMED" and saved["duplicate"] is True, "the real duplicate HTTP response is correlated in the owned Run Attempt journal")
    finally:
        await _release_first_response(checks, run["run_id"], held_response, confirm=True)

    await _wait_terminal(checks, actor, run["run_id"])
    await _wait_worker(checks, worker)
    result = await _run_result(checks, actor, run["run_id"])
    checks.equal(result["counts"]["accepted"], 1000, "the exact replay does not increase unique accepted workload items")
    checks.equal(result["counts"]["duplicate_attempts"], 1, "one confirmed duplicate HTTP Attempt is counted separately from item outcomes")
    checks.equal(len(result["items"]), 1000, "the original 1000-item partition remains unique after replay")

    # Re-sign a changed first payment with the real Run private key. The ordinary
    # sender must refuse it, then the fixed policy curl bypasses only that client
    # precheck to prove the bank's immutable accepted row cannot be overwritten.
    private_key = _read_run_private(run["run_id"], "secrets/private-key", 64 * 1024 * 1024)
    private_meta = _read_run_private(run["run_id"], "secrets/private-key.meta", 4096)
    signed_context, original_record = decode_payload(base64.b64decode(packet["records"][0]["payload_b64"], validate=True))
    changed_record = dict(original_record, amount_fen=original_record["amount_fen"] + 1)
    changed_payload = encode_payload(signed_context, changed_record)
    registry = RegistryRunner()
    with registry.execute(
        algorithm,
        "sign_batch",
        key_ref="private-key",
        message_refs=["conflict-message"],
        output_refs=["conflict-signature"],
        inputs={"private-key": private_key, "private-key.meta": private_meta, "conflict-message": changed_payload},
    ) as signed:
        changed_signature = signed.read("conflict-signature")
    conflict_packet = json.loads(json.dumps(packet))
    conflict_packet["packet_id"] = str(uuid4())
    conflict_packet["request_id"] = str(uuid4())
    conflict_packet["records"][0]["payload_b64"] = base64.b64encode(changed_payload).decode("ascii")
    conflict_packet["records"][0]["signature_b64"] = base64.b64encode(changed_signature).decode("ascii")
    conflict_path = _private_workdir("conflict-packet") / "request.json"
    _write_private(conflict_path, runtime_files.json_bytes(conflict_packet))
    refusal = None
    try:
        transport._validate_packet_context(runtime_files.read(conflict_path), context, "tls-hybrid-v1")
    except ContractError as error:
        refusal = error.code
    checks.equal(refusal, "CONTENT_CONFLICT", "ordinary P05 packet sender refuses a validly re-signed change to frozen payment content")
    before = await Acceptance.get(run_id=UUID(run["run_id"]), payment_id=original_record["payment_id"])
    before_snapshot = (before.state, before.valid, before.reason_code, before.payload_digest, before.payment_snapshot)
    probe = await asyncio.to_thread(_run_fixed_packet, "tls-hybrid-v1", conflict_path)
    checks.require(probe["exit_code"] == 0 and probe["curl_http_code"] == "409", "real conflict curl exited successfully and its write-out HTTP status is 409")
    checks.equal(probe["http_status"], 409, "fixed frozen-policy OQS curl reaches the actual bank and receives HTTP 409 for the valid signature content conflict")
    checks.require(isinstance(probe["body"], dict) and probe["body"].get("error_code") == "CONTENT_CONFLICT", "real bank conflict response has the frozen CONTENT_CONFLICT error code")
    event = probe.get("event")
    checks.require(
        isinstance(event, dict) and event.get("profile_id") == "tls-hybrid-v1" and event.get("group") == "X25519MLKEM768" and event.get("status") == "409" and event.get("upstream_status") == "409",
        "trusted Nginx records the actual negative response under the hybrid TLS profile",
    )
    if isinstance(event, dict):
        checks.require(
            event.get("run_id") == run["run_id"] and event.get("packet_id") == conflict_packet["packet_id"] and event.get("client_request_id") == conflict_packet["request_id"],
            "negative Nginx event correlates to the conflict packet identities",
        )
    after = await Acceptance.get(run_id=UUID(run["run_id"]), payment_id=original_record["payment_id"])
    checks.equal(
        (after.state, after.valid, after.reason_code, after.payload_digest, after.payment_snapshot),
        before_snapshot,
        "the attempted content conflict cannot overwrite the original durable acceptance row",
    )
    _clear_released_response_markers(checks, run["run_id"])
    _assert_partition(checks, result)


async def _assert_fault_wrapper(checks: Checks, bank_runtime: Any) -> None:
    status = bank_runtime.status()
    checks.require(status.get("status") == "running" and type(status.get("pid")) is int, "the previously owned private application service is running")
    pid = status["pid"]
    identity = bank_runtime.identity(pid)
    checks.require(
        identity.get("uid") == os.getuid() and identity.get("pgid") == pid and identity.get("cwd") == str(bank_runtime.APPLICATION),
        "the active bank service remains the exact isolated private application process",
    )
    command_path = Path("/proc") / str(pid) / "cmdline"
    command = command_path.read_bytes()
    checks.require(b"tests.runs.bank_fault_entrypoint:app" in command, "root switched only its owned P07 bank entrypoint to the fixed test ASGI wrapper")


def _enable_delayed_response(checks: Checks, run_id: str) -> None:
    from app.business.pqc.orchestration import runtime_files

    path = runtime_files.run_directory(run_id) / "gate-delay.json"
    runtime_files.write_once(path, runtime_files.json_bytes({"run_id": run_id, "policy": "delay-response-v1"}))
    info = path.stat(follow_symlinks=False)
    checks.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600, "response delay is enabled only by this owned Run's private mode 0600 marker")


def _enable_native_stop(checks: Checks, run_id: str) -> None:
    from app.business.pqc.orchestration import runtime_files

    path = runtime_files.run_directory(run_id) / "gate-native-stop.json"
    runtime_files.write_once(path, runtime_files.json_bytes({"run_id": run_id, "policy": "stop-first-sign-start-v1"}))
    info = path.stat(follow_symlinks=False)
    checks.require(
        stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
        "native crash synchronization is enabled only by this owned Run's private marker",
    )


def _enable_first_response_hold(checks: Checks, run_id: str) -> None:
    from app.business.pqc.orchestration import runtime_files

    root = runtime_files.run_directory(run_id, create=True)
    path = root / "gate-response-hold.json"
    runtime_files.write_once(path, runtime_files.json_bytes({"run_id": run_id, "policy": "hold-first-accepted-response-v1"}))
    info = path.stat(follow_symlinks=False)
    checks.require(
        stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
        "first-response synchronization is restricted to this owned Run's private mode 0600 marker",
    )


def _optional_response_marker(run_id: str, name: str) -> Any:
    from app.business.pqc.orchestration import runtime_files
    from tools.contracts.canonical_encoding import load_json

    if name not in {
        "gate-response-hold.json",
        "gate-response-held.json",
        "gate-response-release.json",
        "gate-response-released.json",
        "gate-response-expired.json",
    }:
        raise fixtures.GateSetupError("RESPONSE_MARKER_NAME")
    try:
        return load_json(runtime_files.read(runtime_files.run_directory(run_id) / name, 4096))
    except FileNotFoundError:
        return None


async def _wait_first_response_held(
    checks: Checks,
    run_id: str,
    packet: dict[str, Any],
    *,
    timeout_seconds: float = 75,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        expired = _optional_response_marker(run_id, "gate-response-expired.json")
        if expired is not None:
            checks.require(False, "the first accepted bank response was held before its fixed bound expired")
        held = _optional_response_marker(run_id, "gate-response-held.json")
        if held is not None:
            checks.require(
                held
                == {
                    "run_id": run_id,
                    "packet_id": packet["packet_id"],
                    "request_id": packet["request_id"],
                    "policy": "response-held-v1",
                    "accepted_count": 100,
                    "rejected_count": 0,
                    "duplicate_count": 0,
                },
                "the test wrapper acknowledges the exact real first packet response after all 100 rows were accepted",
            )
            return held
        await asyncio.sleep(0.05)
    checks.require(False, "the real first accepted bank response reaches the bounded hold before expiry")
    raise GateStop("first response hold was not observed")


async def _release_first_response(
    checks: Checks,
    run_id: str,
    held: dict[str, Any] | None,
    *,
    confirm: bool,
) -> None:
    from app.business.pqc.orchestration import runtime_files

    root = runtime_files.run_directory(run_id)
    release = {"run_id": run_id, "policy": "release-first-accepted-response-v1"}
    release_path = root / "gate-response-release.json"
    try:
        runtime_files.write_once(release_path, runtime_files.json_bytes(release))
    except FileExistsError:
        checks.require(_optional_response_marker(run_id, "gate-response-release.json") == release, "response release marker remains the exact fixed Run-owned instruction")
    if not confirm or held is None:
        return
    expected_ack = {
        "run_id": run_id,
        "packet_id": held["packet_id"],
        "request_id": held["request_id"],
        "policy": "response-released-v1",
    }
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        expired = _optional_response_marker(run_id, "gate-response-expired.json")
        checks.require(expired is None, "the real wrapper release was observed before its response-hold expiration")
        acknowledged = _optional_response_marker(run_id, "gate-response-released.json")
        if acknowledged is not None:
            checks.equal(acknowledged, expected_ack, "the real test wrapper acknowledged release of the exact held response")
            return
        await asyncio.sleep(0.05)
    checks.require(False, "the test wrapper observes the explicit response release before the fixed hold deadline")


def _clear_released_response_markers(checks: Checks, run_id: str) -> None:
    from app.business.pqc.orchestration import runtime_files

    root = runtime_files.run_directory(run_id)
    expired = _optional_response_marker(run_id, "gate-response-expired.json")
    checks.require(expired is None, "an expired hold is never treated as a successful synchronization")
    released = _optional_response_marker(run_id, "gate-response-released.json")
    if released is None:
        return
    held = _optional_response_marker(run_id, "gate-response-held.json")
    release = _optional_response_marker(run_id, "gate-response-release.json")
    checks.require(
        isinstance(held, dict)
        and released == {"run_id": run_id, "packet_id": held.get("packet_id"), "request_id": held.get("request_id"), "policy": "response-released-v1"}
        and release == {"run_id": run_id, "policy": "release-first-accepted-response-v1"},
        "only the exact acknowledged response-hold marker set is eligible for cleanup",
    )
    if not isinstance(held, dict) or released.get("run_id") != run_id:
        return
    for name in ("gate-response-hold.json", "gate-response-held.json", "gate-response-release.json", "gate-response-released.json"):
        path = root / name
        try:
            runtime_files.read(path, 4096)
        except FileNotFoundError:
            continue
        path.unlink()


def _cleanup_blocked(checks: Checks, reason: str, run_id: str | None = None) -> None:
    suffix = "" if run_id is None else f" run_id={run_id}"
    message = f"P07-CLEANUP-BLOCKED {reason}{suffix}"
    if message not in checks.failures:
        checks.failures.append(message)


async def _discover_owned_created_runs(actor: fixtures.LiveActor | None) -> None:
    """Recover committed-but-unanswered creates only for this unique gate actor."""
    if actor is None:
        return
    if type(actor.user_id) is not int or actor.user_id <= 0 or not isinstance(actor.user_name, str) or not re.fullmatch(r"p07u[0-9a-f]{12}", actor.user_name):
        raise fixtures.GateSetupError("OWNED_RUN_DISCOVERY_ACTOR_INVALID")

    from app.business.pqc.domain.models import RunMetadata
    from app.system.models import User

    users = await User.filter(id=actor.user_id, user_name=actor.user_name).limit(1).values("id", "user_name")
    if users != [{"id": actor.user_id, "user_name": actor.user_name}]:
        raise fixtures.GateSetupError("OWNED_RUN_DISCOVERY_ACTOR_MISMATCH")
    states = ("QUEUED", *sorted(ACTIVE))
    rows = await RunMetadata.filter(owner_id=str(actor.user_id), state__in=states).order_by("run_id").limit(MAX_TRACKED_GATE_RUNS + 1).values("run_id", "owner_id", "state")
    if len(rows) > MAX_TRACKED_GATE_RUNS:
        raise fixtures.GateSetupError("OWNED_RUN_DISCOVERY_LIMIT")
    discovered: set[str] = set()
    for row in rows:
        run_id = str(row.get("run_id"))
        if row.get("owner_id") != str(actor.user_id) or row.get("state") not in states or not _RUN_ID_RE.fullmatch(run_id) or str(UUID(run_id)) != run_id:
            raise fixtures.GateSetupError("OWNED_RUN_DISCOVERY_ROW_MISMATCH")
        discovered.add(run_id)
    if len(discovered | _GATE_RUN_IDS) > MAX_TRACKED_GATE_RUNS:
        raise fixtures.GateSetupError("OWNED_RUN_DISCOVERY_LIMIT")
    _GATE_RUN_IDS.update(discovered)


async def _cancel_registered_runs(checks: Checks, actor: fixtures.LiveActor | None) -> None:
    if actor is None:
        if _GATE_RUN_IDS:
            _cleanup_blocked(checks, "actor-unavailable", sorted(_GATE_RUN_IDS)[0])
        return
    for run_id in sorted(_GATE_RUN_IDS):
        try:
            status = await _status(actor, run_id)
            if status.get("state") in TERMINAL:
                continue
            reply = actor.request("POST", f"/runs/{run_id}/cancel")
            if reply.status != 200:
                _cleanup_blocked(checks, "cancel-api-refused", run_id)
                continue
            fixtures.require_success(reply)
        except Exception as error:
            _cleanup_blocked(checks, f"cancel-api-{type(error).__name__}", run_id)


async def _close_registered_cancelled_runs(checks: Checks, actor: fixtures.LiveActor | None) -> None:
    if not _GATE_RUN_IDS:
        return
    if actor is None:
        _cleanup_blocked(checks, "actor-unavailable", sorted(_GATE_RUN_IDS)[0])
        return

    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.domain.models import RunMetadata
    from app.business.pqc.orchestration import repository as orchestration
    from app.business.pqc.orchestration import runtime_files
    from tools.contracts.errors import ContractError
    from worker.pqc import engine
    from worker.pqc.lease import SingleWorkerLease

    try:
        foreign = await RunMetadata.filter(state__in=("QUEUED", *ACTIVE)).exclude(run_id__in=sorted(_GATE_RUN_IDS)).limit(1).values("run_id")
        if foreign:
            _cleanup_blocked(checks, "foreign-nonterminal-run", str(foreign[0]["run_id"]))
            return

        active_path = runtime_files.RUNS / "active-worker.json"
        if active_path.exists():
            previous = _read_lease()
            owner = previous.get("worker")
            previous_run = previous.get("run_id")
            if owner not in _OWNED_WORKER_IDENTITIES or previous_run not in _GATE_RUN_IDS:
                _cleanup_blocked(checks, "foreign-worker-recovery-record", previous_run if isinstance(previous_run, str) else None)
                return
            if fixtures.safe_proc_identity(owner.get("pid", -1)) is not None:
                _cleanup_blocked(checks, "owned-worker-still-live", previous_run)
                return

        _require_worker_lock_free(checks, "no external worker holds the global lease before exact cancellation recovery")
        control_actor = ControlActor(str(actor.user_id), True)
        with SingleWorkerLease() as lease:
            # engine.recover is allowed only after the entire live state and any
            # persisted worker owner have been proven to belong to this gate.
            await engine.recover(lease)
            queued = await RunMetadata.filter(state="QUEUED", run_id__in=sorted(_GATE_RUN_IDS)).limit(MAX_TRACKED_GATE_RUNS + 1).values("run_id", "state", "owner_id")
            if len(queued) > MAX_TRACKED_GATE_RUNS:
                _cleanup_blocked(checks, "owned-queued-run-bound")
                return
            for row in queued:
                run_id = str(row["run_id"])
                if run_id not in _GATE_RUN_IDS or row.get("owner_id") != str(actor.user_id):
                    _cleanup_blocked(checks, "foreign-queued-run", run_id)
                    return
                try:
                    claimed = await orchestration.claim_cancelled_queued(lease, control_actor, run_id)
                except ContractError as error:
                    _cleanup_blocked(checks, f"cancelled-queue-claim-{error.code}", run_id)
                    return
                if claimed != run_id:
                    current = await RunMetadata.filter(run_id=UUID(run_id)).limit(1).values("state")
                    if not current or current[0]["state"] not in TERMINAL:
                        _cleanup_blocked(checks, "cancelled-queue-claim-not-owned", run_id)
                        return
                    continue
                stop = threading.Event()
                stop.set()
                result = await engine.execute(lease, run_id, stop)
                if result.get("run_id") != run_id or result.get("state") != "CANCELLED":
                    _cleanup_blocked(checks, "cancelled-queue-engine-close-incomplete", run_id)
                    return

        for run_id in sorted(_GATE_RUN_IDS):
            current = await _status(actor, run_id)
            if current.get("state") not in TERMINAL:
                _cleanup_blocked(checks, "registered-run-not-terminal", run_id)
    except Exception as error:
        _cleanup_blocked(checks, "owned-run-recovery-" + _safe_failure(error), sorted(_GATE_RUN_IDS)[0])


async def _release_registered_response_holds(checks: Checks) -> None:
    for run_id in sorted(_GATE_RUN_IDS):
        try:
            if _optional_response_marker(run_id, "gate-response-held.json") is None and _optional_response_marker(run_id, "gate-response-hold.json") is None:
                continue
            held = _optional_response_marker(run_id, "gate-response-held.json")
            await _release_first_response(checks, run_id, held if isinstance(held, dict) else None, confirm=isinstance(held, dict))
        except Exception as error:
            _cleanup_blocked(checks, "response-release-" + _safe_failure(error), run_id)


async def _clear_ready_response_holds(checks: Checks, actor: fixtures.LiveActor | None) -> None:
    if actor is None:
        return
    for run_id in sorted(_GATE_RUN_IDS):
        try:
            if _optional_response_marker(run_id, "gate-response-released.json") is None:
                continue
            status = await _status(actor, run_id)
            if status.get("state") not in TERMINAL:
                continue
            _clear_released_response_markers(checks, run_id)
        except Exception as error:
            _cleanup_blocked(checks, f"response-marker-cleanup-{type(error).__name__}", run_id)


def _has_cleanup_block(checks: Checks) -> bool:
    return any(message.startswith("P07-CLEANUP-BLOCKED ") for message in checks.failures)


def _persist_cleanup_blocked_marker(checks: Checks, actor: fixtures.LiveActor | None) -> bool:
    if not _has_cleanup_block(checks):
        return False
    try:
        from app.business.pqc.orchestration import runtime_files

        marker = {
            "schema_version": "1.0.0",
            "gate_id": checks.gate_id,
            "run_ids": sorted(_GATE_RUN_IDS),
            "actor": None
            if actor is None
            else {
                "user_id": actor.user_id,
                "user_name": actor.user_name,
                "token_file": actor.token_path.name,
            },
            "blocked_reasons": [message for message in checks.failures if message.startswith("P07-CLEANUP-BLOCKED ")],
            "unregistered_workers": [{"pid": pid, "expected_command_sha256": value[1]} for pid, value in sorted(_UNREGISTERED_WORKERS.items())],
        }
        runtime_files.write_once(runtime_files.RUNS / "p07-cleanup-blocked.json", runtime_files.json_bytes(marker))
    except FileExistsError:
        pass
    except Exception as error:
        checks.failures.append(f"P07-CLEANUP-BLOCKED marker-write-{type(error).__name__}")
    return True


async def _close_cancelled_queued_run(
    checks: Checks,
    actor: fixtures.LiveActor,
    run_id: str,
    workload_count: int,
    *,
    probe_before_cancel: bool = False,
) -> dict[str, Any]:
    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.orchestration import repository as orchestration
    from tools.contracts.errors import ContractError
    from worker.pqc import engine
    from worker.pqc.lease import SingleWorkerLease

    control_actor = ControlActor(str(actor.user_id), True)
    if probe_before_cancel:
        with SingleWorkerLease() as lease:
            await engine.recover(lease)
            wrong_actor = ControlActor(str(actor.user_id + 1), True)
            wrong_claim = await orchestration.claim_cancelled_queued(lease, wrong_actor, run_id)
            checks.require(wrong_claim is None, "a different authenticated actor cannot claim this gate-owned queued Run")
            pre_cancel_code = None
            try:
                await orchestration.claim_cancelled_queued(lease, control_actor, run_id)
            except ContractError as error:
                pre_cancel_code = error.code
            checks.equal(pre_cancel_code, "INVALID_STATE_TRANSITION", "the exact queued-closure helper refuses a Run before durable cancellation")
        checks.equal((await _status(actor, run_id)).get("state"), "QUEUED", "wrong-owner and pre-cancel probes leave the real Run queued")

    cancel = actor.request("POST", f"/runs/{run_id}/cancel")
    checks.equal(cancel.status, 200, "the original authenticated control API durably cancels the exact queued Run")
    cancel_data = _active_data(cancel)
    checks.equal(cancel_data.get("state"), "QUEUED", "durable queued cancellation does not claim or rewrite the queued Run before worker closure")
    event = await _wait_event(checks, actor, run_id, "CANCEL_REQUESTED", timeout_seconds=10)
    checks.equal(event.get("event_type"), "CANCEL_REQUESTED", "the exact Run has a persisted cancellation event before worker closure")

    with SingleWorkerLease() as lease:
        await engine.recover(lease)
        claimed = await orchestration.claim_cancelled_queued(lease, control_actor, run_id)
        checks.equal(claimed, run_id, "the real lease and owner-scoped helper claim only this durably cancelled Run")
        stop = threading.Event()
        stop.set()
        closed = await engine.execute(lease, run_id, stop)
        checks.equal(closed.get("state"), "CANCELLED", "the original worker engine closes the claimed queued Run through its cancellation path")
        checks.require(lease.record is None, "the real worker engine clears its exact lease after terminal cancellation")

    result = await _run_result(checks, actor, run_id)
    checks.equal(result.get("state"), "CANCELLED", "queued cancellation is persisted as a terminal RunResult")
    checks.equal(result.get("counts", {}).get("not_sent"), workload_count, "every cancelled queued workload item remains NOT_SENT")
    checks.equal(result.get("counts", {}).get("pending"), 0, "queued cancellation closes all pending workload decisions")
    checks.equal(result.get("counts", {}).get("unknown"), 0, "queued cancellation creates no uncertain submitted item")
    checks.require(all(item.get("state") == "NOT_SENT" for item in result.get("items", [])), "all real RunResult item decisions remain NOT_SENT")
    checks.equal(result.get("attempts"), [], "queued cancellation creates no HTTP Attempt")
    timings = result.get("timings") or {}
    reasons = timings.get("reason_codes") or {}
    checks.require(timings.get("batch_elapsed_ms") is None and reasons.get("batch_elapsed_ms") == "NOT_MEASURED", "the unstarted Run keeps batch timing honestly unmeasured")
    run_root = _run_root(run_id)
    checks.require(
        all(not (run_root / name).exists() for name in ("keygen.json", "context.json", "sign.json", "observations.json", "batch-clock.json")),
        "queued cancellation creates no native keygen/sign, RunContext, batch-clock or TLS-observation artifact",
    )
    checks.require(
        not any((run_root / "secrets" / name).exists() for name in ("private-key", "private-key.meta", "public-key", "public-key.meta")),
        "queued cancellation creates no key material before real worker preparation",
    )
    checks.equal(list(run_root.glob("packet-*.json")), [], "queued cancellation creates no submitted packet file")
    events = await _all_events(actor, run_id)
    checks.equal(sum(item.get("event_type") == "PACKET_SENT" for item in events), 0, "queued cancellation never records a false packet submission")
    _assert_partition(checks, result)
    return result


async def _stop_owned_group(checks: Checks, child: dict[str, Any], *, term_seconds: float = 5) -> None:
    identity = child["identity"]
    pid = identity.get("pid")
    pgid = identity.get("pgid")
    if type(pid) is not int or pgid != pid or identity.get("uid") != os.getuid() or _current_full_identity(identity) != identity or not _lease_child_is_live(child):
        checks.require(False, "orphan child still matches its complete owned PID/PGID/start-time/UID/command identity before signal")
        return
    groups = fixtures.live_process_groups()
    if pgid not in groups:
        return
    members = _group_members(pgid)
    checks.require(len(members) == 1 and members[0] == identity, "orphan child process group contains only the exact recorded owner")
    if len(members) != 1 or members[0] != identity:
        return
    os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + term_seconds
    while time.monotonic() < deadline and pgid in fixtures.live_process_groups():
        await asyncio.sleep(0.1)
    if pgid in fixtures.live_process_groups():
        checks.require(_current_full_identity(identity) == identity, "orphan child identity is unchanged before bounded SIGKILL escalation")
        if _current_full_identity(identity) == identity:
            members = _group_members(pgid)
            checks.require(len(members) == 1 and members[0] == identity, "SIGKILL escalation targets only the previously verified child identity")
            if len(members) == 1 and members[0] == identity:
                os.killpg(pgid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and pgid in fixtures.live_process_groups():
        await asyncio.sleep(0.1)
    checks.require(pgid not in fixtures.live_process_groups(), "owned child process group is fully stopped and reaped")


async def _cleanup_owned_workers(checks: Checks) -> None:
    """Bound cleanup to this gate's exact subprocesses and exact lease children."""
    clean = True
    exited_unregistered = []
    for pid, (process, _) in list(_UNREGISTERED_WORKERS.items()):
        try:
            if process.returncode is None:
                await asyncio.wait_for(process.wait(), timeout=5)
            if fixtures.safe_proc_identity(pid) is not None:
                clean = False
            else:
                exited_unregistered.append(pid)
        except Exception:
            clean = False
    for worker in list(_OWNED_WORKERS.values()):
        try:
            current = fixtures.safe_proc_identity(worker.identity["pid"])
            if current == worker.identity:
                os.kill(worker.identity["pid"], signal.SIGTERM)
                try:
                    await asyncio.wait_for(worker.process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    current = fixtures.safe_proc_identity(worker.identity["pid"])
                    if current == worker.identity:
                        os.kill(worker.identity["pid"], signal.SIGKILL)
                        await asyncio.wait_for(worker.process.wait(), timeout=5)
            elif worker.process.returncode is None:
                clean = False
                continue
            if worker.process.returncode is None or fixtures.safe_proc_identity(worker.identity["pid"]) is not None:
                clean = False
                continue
            _OWNED_WORKERS.pop(worker.identity["pid"], None)
        except Exception as error:
            clean = False
            checks.failures.append(f"owned subprocess cleanup stopped safely after {type(error).__name__}")
    try:
        from app.business.pqc.orchestration import runtime_files

        lease_path = runtime_files.RUNS / "active-worker.json"
        if lease_path.exists():
            lease = _read_lease()
            owner = lease.get("worker")
            if owner in _OWNED_WORKER_IDENTITIES and fixtures.safe_proc_identity(owner["pid"]) != owner:
                from worker.pqc.lease import cleanup_workspaces, discover_prepared, stop_previous_child

                discover_prepared(lease)
                children = _child_records(lease)
                for child in children:
                    stop_previous_child(child)
                if any(child["identity"]["pgid"] in fixtures.live_process_groups() for child in children):
                    clean = False
                else:
                    cleanup_workspaces(lease)
            elif owner in _OWNED_WORKER_IDENTITIES:
                clean = False
            else:
                # An unregistered or foreign owner cannot authorize recovery.
                clean = False
    except Exception as error:
        clean = False
        checks.failures.append(f"owned lease cleanup stopped safely after {type(error).__name__}")
    if clean:
        for pid in exited_unregistered:
            _UNREGISTERED_WORKERS.pop(pid, None)
        checks.check(True, "all gate-owned workers and any exact lease children are exited or safely bounded")
    else:
        _cleanup_blocked(checks, "owned-worker-cleanup")


def _signal_exact_child_group(checks: Checks, child: dict[str, Any], sig: int, *, executable: Path | None = None) -> None:
    identity = child.get("identity")
    if not isinstance(identity, dict) or not _lease_child_is_live(child, executable=executable):
        checks.require(False, "child signal target still matches complete lease identity, executable and workspace")
        return
    pgid = identity["pgid"]
    members = _group_members(pgid)
    checks.require(len(members) == 1 and members[0] == identity, "child process group contains only its exact full recorded identity")
    if len(members) == 1 and members[0] == identity:
        os.killpg(pgid, sig)


def _group_members(pgid: int) -> list[dict[str, Any]]:
    members: list[dict[str, Any]] = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        identity = fixtures.safe_proc_identity(int(proc.name))
        if identity is not None and identity.get("pgid") == pgid:
            members.append(identity)
    return members


def _proc_state(pid: int) -> str | None:
    try:
        stat_line = (Path("/proc") / str(pid) / "stat").read_text(encoding="ascii")
        fields = stat_line[stat_line.rfind(")") + 2 :].split()
        return fields[0] if fields else None
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        return None


async def _start_prepared_window_worker() -> OwnedWorker:
    """Run the fixed test-only observer-boundary worker, with no caller argv."""
    argv = [sys.executable, "-B", "-m", "tests.runs.lifecycle_window_worker"]
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=ROOT,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    return await _register_launched_worker(process, argv)


async def _start_native_crash_worker(run_id: str, owner_id: int) -> OwnedWorker:
    """A fixed test entrypoint pauses only the marked real sign child after identity registration."""
    from app.business.pqc.domain.models import RunMetadata

    if run_id not in _GATE_RUN_IDS or not _RUN_ID_RE.fullmatch(run_id) or type(owner_id) is not int or owner_id <= 0:
        raise fixtures.GateSetupError("NATIVE_CRASH_RUN_NOT_OWNED")
    queued = await RunMetadata.filter(state__in=("QUEUED", *ACTIVE)).limit(2).values("run_id", "state", "owner_id")
    if len(queued) != 1 or str(queued[0]["run_id"]) != run_id or queued[0]["state"] != "QUEUED" or queued[0]["owner_id"] != str(owner_id):
        raise fixtures.GateSetupError("NATIVE_CRASH_QUEUE_NOT_EXCLUSIVE")
    argv = [sys.executable, "-B", "-m", "tests.runs.sign_crash_worker"]
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=ROOT,
        env=os.environ.copy(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    worker = await _register_launched_worker(process, argv)
    if process.stdin is None:
        raise fixtures.GateSetupError("NATIVE_CRASH_WORKER_INPUT_UNAVAILABLE")
    process.stdin.write(json.dumps({"run_id": run_id, "owner_id": owner_id}, separators=(",", ":")).encode("ascii"))
    await process.stdin.drain()
    process.stdin.close()
    return worker


async def _wait_prepared_window(checks: Checks, worker: OwnedWorker, *, timeout_seconds: float = 90) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        current = fixtures.safe_proc_identity(worker.identity["pid"])
        if current != worker.identity:
            checks.require(False, "fixed observer-window worker retains its complete process identity until the crash boundary")
            return
        if _proc_state(worker.identity["pid"]) in {"T", "t"}:
            checks.require(True, "real native child start callback stopped the owned test worker at the observer boundary")
            return
        if worker.process.returncode is not None:
            checks.require(False, "fixed lifecycle worker reached the real prepared-to-started boundary before exiting")
            return
        await asyncio.sleep(0.05)
    checks.require(False, "fixed lifecycle worker reached the real prepared-to-started boundary within the bounded wait")


async def _gate_g05(checks: Checks, actor: fixtures.LiveActor, APP_SETTINGS: Any, bank_runtime: Any) -> None:
    from app.business.pqc.orchestration import runtime_files

    await _assert_fault_wrapper(checks, bank_runtime)
    capabilities = await _capabilities(checks, actor)
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")

    # Queued cancellation is an actual DB event and the worker closes it without
    # claiming that an unsent payment reached the bank.
    queued_dataset = await _new_dataset(checks, actor, 100, 0x5070501)
    queued = await _new_run(checks, actor, queued_dataset, algorithm, "tls-classical-v1")
    await _close_cancelled_queued_run(checks, actor, queued["run_id"], 100, probe_before_cancel=True)

    # Cancellation while the wrapper is withholding the already-committed bank
    # response. Acceptance remains authoritative while the in-flight Attempt is
    # explicitly uncertain.
    cancel_dataset = await _new_dataset(checks, actor, 100, 0x5070502)
    cancel_run = await _new_run(checks, actor, cancel_dataset, algorithm, "tls-hybrid-v1")
    _enable_delayed_response(checks, cancel_run["run_id"])
    cancel_worker = await _start_worker()
    await _wait_packet_file(checks, actor, cancel_run["run_id"])
    accepted = await _wait_accepted_count(cancel_run["run_id"], 100, timeout_seconds=60)
    checks.equal(accepted, 100, "the slow-response bank wrapper has already committed all 100 accepted rows")
    live_cancel = actor.request("POST", f"/runs/{cancel_run['run_id']}/cancel")
    checks.require(live_cancel.status == 200, "authenticated cancellation reaches the real in-flight Run")
    await _wait_worker(checks, cancel_worker, timeout_seconds=30)
    await _wait_terminal(checks, actor, cancel_run["run_id"], timeout_seconds=30)
    cancel_result = await _run_result(checks, actor, cancel_run["run_id"])
    checks.equal(cancel_result["state"], "CANCELLED", "worker observes the live cancellation and commits CANCELLED")
    checks.equal(cancel_result["counts"]["accepted"], 100, "cancellation preserves the 100 independently committed bank acceptances")
    checks.equal(cancel_result["counts"]["unknown"], 0, "an UNKNOWN packet Attempt does not turn already accepted items into UNKNOWN")
    checks.require(len(cancel_result["attempts"]) == 1 and cancel_result["attempts"][0]["state"] == "UNKNOWN", "the canceled in-flight OQS curl Attempt is recorded UNKNOWN")

    # The next delayed response must exceed the frozen 120-second curl timeout;
    # the wrapper's 25.1-second body chunks keep each upstream read interval
    # below the already configured 120-second gateway read timeout.
    timeout_dataset = await _new_dataset(checks, actor, 100, 0x5070503)
    timeout_run = await _new_run(checks, actor, timeout_dataset, algorithm, "tls-hybrid-v1")
    _enable_delayed_response(checks, timeout_run["run_id"])
    runtime_files.write_once(
        runtime_files.run_directory(timeout_run["run_id"]) / "gate-timeout-observe.json",
        runtime_files.json_bytes({"run_id": timeout_run["run_id"], "policy": "observe-timeout-v1"}),
    )
    timeout_worker = await _start_worker()
    await _wait_packet_file(checks, actor, timeout_run["run_id"])
    accepted_timeout = await _wait_accepted_count(timeout_run["run_id"], 100, timeout_seconds=60)
    checks.equal(accepted_timeout, 100, "the timeout stimulus reaches real bank acceptance before curl expiration")
    await _wait_worker(checks, timeout_worker, timeout_seconds=175)
    await _wait_terminal(checks, actor, timeout_run["run_id"], timeout_seconds=20)
    timeout_result = await _run_result(checks, actor, timeout_run["run_id"])
    timeout_observations = _run_observations(timeout_run["run_id"])
    checks.equal(len(timeout_result["attempts"]), 1, "the 120-second timeout records exactly one in-flight transport Attempt")
    checks.equal(len(timeout_observations), 1, "the 120-second timeout retains exactly one transport observation")
    if not timeout_result["attempts"] or not timeout_observations:
        raise GateStop("real timeout evidence was incomplete")
    transport = timeout_observations[0].get("transport") or {}
    checks.equal(timeout_result["config"]["packet_timeout_s"], 120, "timeout scenario uses the unchanged P02 frozen packet timeout")
    checks.require(
        timeout_result["attempts"][0]["state"] == "UNKNOWN" and transport.get("outcome") == "UNKNOWN" and transport.get("curl_exit_code") == 28,
        "the actual frozen curl reaches its 120-second timeout and leaves the submitted Attempt UNKNOWN",
    )
    checks.equal(timeout_result["state"], "FAILED", "a real 120-second curl timeout terminates the Run as FAILED")
    checks.require(timeout_result["counts"]["accepted"] == 100 and timeout_result["counts"]["unknown"] == 0, "real bank acceptance rows survive timeout and are not relabeled UNKNOWN")
    _assert_partition(checks, timeout_result)

    # Pause only the real marked 1000-item sign child at its registered start,
    # so the actual SIGKILL stimulus cannot miss a fast native calculation.
    native_dataset = await _new_dataset(checks, actor, 1000, 0x5070504)
    native_run = await _new_run(checks, actor, native_dataset, algorithm, "tls-classical-v1")
    native_marker = runtime_files.run_directory(native_run["run_id"]) / "gate-native-stop.json"
    checks.require(not native_marker.exists(), "this newly created owned Run has no prior native stimulus marker")
    try:
        _enable_native_stop(checks, native_run["run_id"])
        native_worker = await _start_native_crash_worker(native_run["run_id"], actor.user_id)
        await _wait_state(checks, actor, native_run["run_id"], {"RUNNING"}, timeout_seconds=90)
        native_binary = _algorithm_run_binary(algorithm)
        _lease, native_child = await _wait_for_child(checks, native_run["run_id"], executable=native_binary, timeout_seconds=90)
        checks.require(_lease_child_is_live(native_child, executable=native_binary), "native SIGKILL target is the exact registered C runner with its recorded workspace and full lease identity")
        checks.require(_lease.get("worker") == native_worker.identity, "the paused native child belongs to this exact owned test worker")
        checks.require(_proc_state(native_child["identity"]["pid"]) in {"T", "t"}, "the real registered sign process is held at its started boundary")
        sign_workspace = _workspace_path(native_child["workspace"], require_exists=True)
        sign_tasks = list(sign_workspace.glob("task-*.json"))
        checks.equal(len(sign_tasks), 1, "the paused real sign runner has one controlled task")
        if len(sign_tasks) != 1:
            raise GateStop("native sign task was not singular")
        from tests.runs.sign_crash_worker import _read_child_task

        sign_task = _read_child_task(native_child)
        checks.require(
            sign_task.get("operation") == "sign_batch" and len(sign_task.get("message_refs", [])) == 1000 and len(sign_task.get("output_refs", [])) == 1000,
            "the killed real C invocation is the full 1000-item sign_batch",
        )
        _signal_exact_child_group(checks, native_child, signal.SIGKILL, executable=native_binary)
        await _wait_worker(checks, native_worker, timeout_seconds=60)
        await _wait_terminal(checks, actor, native_run["run_id"], timeout_seconds=20)
        native_result = await _run_result(checks, actor, native_run["run_id"])
        checks.equal(native_result["state"], "FAILED", "a real native C process SIGKILL produces a failed Run, never a fabricated success")
        checks.equal(native_result["counts"]["not_sent"], 1000, "native sign_batch death before packet submission leaves all items NOT_SENT")
        checks.equal(len(native_result["attempts"]), 0, "native process death before curl creates no HTTP Attempt")
    finally:
        if native_marker.exists():
            checks.equal(
                fixtures._strict_json(runtime_files.read(native_marker)),
                {"run_id": native_run["run_id"], "policy": "stop-first-sign-start-v1"},
                "native fault cleanup remains bound to the exact owned marker",
            )
            native_marker.unlink()

    # Crash the owned worker while its bank has accepted the first packet and
    # the wrapper holds the curl response. The real recovery worker must stop
    # the exact recorded child group and clean its protected workspace itself.
    crash_dataset = await _new_dataset(checks, actor, 100, 0x5070505)
    crash_run = await _new_run(checks, actor, crash_dataset, algorithm, "tls-hybrid-v1")
    _enable_delayed_response(checks, crash_run["run_id"])
    crash_worker = await _start_worker()
    await _wait_packet_file(checks, actor, crash_run["run_id"])
    crash_accepted = await _wait_accepted_count(crash_run["run_id"], 100, timeout_seconds=60)
    checks.equal(crash_accepted, 100, "restart scenario bank commit is durable before the worker crash")
    lock = fixtures._strict_json((ROOT / ".plan/environment.lock.json").read_bytes())
    curl_binary = Path(lock.get("native_build", {}).get("curl", {}).get("path", "")).resolve(strict=True)
    lease, orphan = await _wait_for_child(checks, crash_run["run_id"], executable=curl_binary, timeout_seconds=20)
    checks.require(lease.get("worker") == crash_worker.identity, "active-worker lease matches the full live owner PID/start-time/UID/command hash")
    checks.require(_lease_child_is_live(orphan), "curl child and its isolated process group match the full recorded identity before worker SIGKILL")
    _signal_worker(crash_worker, signal.SIGKILL)
    await _wait_worker(checks, crash_worker, timeout_seconds=10, expect_code=-signal.SIGKILL)
    old_owner = fixtures.safe_proc_identity(crash_worker.identity["pid"])
    checks.require(old_owner is None, "old worker process has exited before recovery is attempted")
    old_lease = _read_lease()
    checks.require(old_lease.get("worker") == crash_worker.identity and old_lease.get("run_id") == crash_run["run_id"], "persisted recovery lease still names the exact crashed worker and its Run")
    current_children = _child_records(old_lease)
    same_orphan = next((child for child in current_children if child.get("identity") == orphan.get("identity")), None)
    checks.require(same_orphan is not None and _lease_child_is_live(same_orphan), "orphan curl remains live as the exact recorded child after the parent crash")
    if same_orphan is None:
        raise GateStop("crashed worker's exact recorded curl child was not retained")
    orphan_workspace = _workspace_path(same_orphan.get("workspace"), require_exists=True)
    restart = await _start_worker(capture=True)
    restart_output = await _wait_worker(checks, restart, timeout_seconds=40, expect_code=0)
    restart_data = fixtures._strict_json(restart_output)
    checks.require(isinstance(restart_data, dict) and restart_data.get("processed_run_ids") == [], "standard worker restart autonomously resolves the old lease before claiming queued work")
    checks.require(orphan["identity"]["pgid"] not in fixtures.live_process_groups(), "real restart TERM/KILL recovery fully stops the recorded orphan TLS curl process group")
    checks.require(not orphan_workspace.exists(), "real restart removes the curl workspace only after its complete owned group has stopped")
    await _wait_terminal(checks, actor, crash_run["run_id"], timeout_seconds=30)
    recovered = await _run_result(checks, actor, crash_run["run_id"])
    checks.equal(recovered["state"], "RECOVERY_REQUIRED", "the restarted worker persists RECOVERY_REQUIRED instead of resending an uncertain packet")
    checks.equal(recovered["counts"]["accepted"], 100, "acceptance rows from before the worker crash remain authoritative")
    checks.equal(len(recovered["attempts"]), 1, "restart does not create a second packet attempt")
    checks.equal(recovered["attempts"][0]["state"], "UNKNOWN", "crashed in-flight transport is finalized as UNKNOWN after restart")
    recovery_events = await _events(actor, crash_run["run_id"])
    checks.equal(sum(event.get("event_type") == "PACKET_SENT" for event in recovery_events), 1, "recovery never resends the already submitted packet")
    checks.require(not (runtime_files.RUNS / "active-worker.json").exists(), "fully verified recovery releases the stale active-worker lease")
    _assert_partition(checks, recovered)

    # Force a real native-launch lifecycle crash after Popen has returned but
    # before the original lease observer can replace pending_launches with its
    # started identity. The helper changes only this callback boundary.
    window_dataset = await _new_dataset(checks, actor, 100, 0x5070506)
    window_run = await _new_run(checks, actor, window_dataset, algorithm, "tls-classical-v1")
    window_worker = await _start_prepared_window_worker()
    await _wait_prepared_window(checks, window_worker, timeout_seconds=90)
    window_lease = _read_lease()
    checks.require(
        window_lease.get("worker") == window_worker.identity and window_lease.get("run_id") == window_run["run_id"], "prepared-window lease belongs to the exact stopped test worker and owned Run"
    )
    pending = window_lease.get("pending_launches")
    checks.require(
        isinstance(pending, list) and len(pending) == 1 and window_lease.get("children") == [], "crash boundary preserves one durable prepared launch before the started callback is committed"
    )
    if not isinstance(pending, list) or len(pending) != 1:
        raise GateStop("prepared child record was not singular")
    prepared = pending[0]
    workspace = _workspace_path(prepared.get("workspace"), require_exists=True)
    task_files = sorted(workspace.glob("task-*.json"))
    checks.equal(len(task_files), 1, "actual native C keygen workspace and task file exist at the prepared callback boundary")
    if len(task_files) != 1:
        raise GateStop("prepared native task file was not unique")
    task = _read_child_task(prepared)
    task_algorithm = {key: task.get(key) for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    checks.require(
        task.get("operation") == "keygen" and all(isinstance(value, str) and value for value in task_algorithm.values()), "prepared native task is a real keygen in this owned Run's preparation scope"
    )
    native_binary = _algorithm_run_binary(task_algorithm)
    checks.require(True, "prepared keygen algorithm resolves to a closed registered native C manifest, including cold-start registry selftests")
    expected_argv = [str(native_binary), "--task", str(task_files[0]), "--out", str(workspace)]
    expected_command_sha256 = hashlib.sha256(b"\0".join(os.fsencode(value) for value in expected_argv) + b"\0").hexdigest()
    checks.equal(prepared.get("command_sha256"), expected_command_sha256, "durable prepared command digest matches the exact registered native C argv and nonce workspace")
    for name in ("stdout.log", "stderr.log"):
        output_info = (workspace / name).stat(follow_symlinks=False)
        checks.require(
            stat.S_ISREG(output_info.st_mode) and output_info.st_uid == os.getuid() and stat.S_IMODE(output_info.st_mode) == 0o600, f"prepared native {name} is private owned process output"
        )

    _signal_worker(window_worker, signal.SIGKILL)
    await _wait_worker(checks, window_worker, timeout_seconds=10, expect_code=-signal.SIGKILL)
    checks.require(fixtures.safe_proc_identity(window_worker.identity["pid"]) is None, "observer-window worker is fully exited before real lease recovery")
    await _run_worker_once(checks, timeout_seconds=40)
    await _wait_terminal(checks, actor, window_run["run_id"], timeout_seconds=30)
    window_result = await _run_result(checks, actor, window_run["run_id"])
    checks.equal(window_result["state"], "RECOVERY_REQUIRED", "real worker restart resolves the prepared-before-started crash as RECOVERY_REQUIRED")
    checks.equal(window_result["counts"]["not_sent"], 100, "pre-packet lifecycle crash leaves all payment items NOT_SENT")
    checks.equal(window_result["counts"]["unknown"], 0, "pre-packet lifecycle crash does not invent an uncertain payment")
    checks.equal(len(window_result["attempts"]), 0, "prepared native launch has no fabricated TLS packet Attempt")
    checks.require(
        window_result["timings"]["batch_elapsed_ms"] is None and window_result["timings"]["reason_codes"]["batch_elapsed_ms"] == "NOT_MEASURED",
        "pre-signing recovery does not invent an elapsed batch measurement",
    )
    checks.equal(len(_packet_files(window_run["run_id"])), 0, "lifecycle recovery does not resend or create a packet")
    window_events = await _events(actor, window_run["run_id"])
    checks.equal(sum(event.get("event_type") == "PACKET_SENT" for event in window_events), 0, "lifecycle recovery never claims a packet was submitted")
    checks.require(not workspace.exists(), "real recovery removes only the recorded controlled native task workspace after process exit")
    matching_processes = [
        identity
        for proc in Path("/proc").iterdir()
        if proc.name.isdecimal() and (identity := fixtures.safe_proc_identity(int(proc.name))) is not None and identity["command_sha256"] == expected_command_sha256
    ]
    checks.equal(len(matching_processes), 0, "recovery leaves no live native process with the exact prepared C invocation")
    checks.require(not (runtime_files.RUNS / "active-worker.json").exists(), "prepared-launch recovery releases its fully resolved worker lease")
    _assert_partition(checks, window_result)


async def _gate_g06(checks: Checks, actor: fixtures.LiveActor) -> None:
    capabilities = await _capabilities(checks, actor)
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")
    dataset = await _new_dataset(checks, actor, 100, 0x5070006)
    run = await _new_run(checks, actor, dataset, algorithm, "tls-hybrid-v1")
    await _run_worker_once(checks)
    await _wait_terminal(checks, actor, run["run_id"])
    result = await _run_result(checks, actor, run["run_id"])
    _assert_partition(checks, result)
    from tools.contracts.business_validation import validate_run_result

    validate_run_result(result)
    timings = result["timings"]
    reason_codes = timings["reason_codes"]
    timing_names = ("sign_compute_ns", "verify_compute_ns", "native_wall_ms", "batch_elapsed_ms", "tls_phase_observed_ms")
    for name in timing_names:
        value = timings.get(name)
        reason = reason_codes.get(name)
        if value is None:
            checks.require(isinstance(reason, str) and bool(reason), f"null measured field {name} carries an explicit P02 reason code")
        else:
            checks.require(
                type(value) in {int, float} and math.isfinite(float(value)) and value >= 0 and reason is None, f"measured field {name} is finite nonnegative numeric data with no missing-data reason"
            )
    checks.require(isinstance(timings.get("batch_elapsed_ms"), (int, float)) and timings["batch_elapsed_ms"] > 0, "real batch timing is positive rather than an invented zero")
    checks.require(result.get("accepted_throughput", 0) > 0 and result.get("throughput_reason_code") is None, "positive acceptance throughput is derived from measured batch time")
    curve = result.get("acceptance_curve")
    checks.require(isinstance(curve, list) and bool(curve), "completed accepted Run retains its measured acceptance curve")
    if isinstance(curve, list) and curve:
        checks.require(
            all(type(item.get("elapsed_ms")) in {int, float} and item["elapsed_ms"] >= 0 and type(item.get("unique_accepted")) is int for item in curve),
            "each acceptance curve point carries measured time and a unique-acceptance count",
        )
        checks.require(
            all(curve[index]["elapsed_ms"] <= curve[index + 1]["elapsed_ms"] and curve[index]["unique_accepted"] <= curve[index + 1]["unique_accepted"] for index in range(len(curve) - 1)),
            "acceptance curve time and unique counts are monotonic",
        )
        checks.equal(curve[-1]["unique_accepted"], result["counts"]["accepted"], "acceptance curve closes at the committed DB accepted count")

    observations = _run_observations(run["run_id"])
    checks.equal(len(observations), 1, "G06 has one actual transport observation for its one 100-item packet")
    observation = observations[0]
    transport = observation.get("transport") or {}
    tls = transport.get("tls") or {}
    trusted = tls.get("trusted_access_event") or {}
    raw_line = trusted.get("raw_line", "").encode("utf-8")
    checks.require(bool(raw_line) and hashlib.sha256(raw_line).hexdigest() == trusted.get("sha256"), "trusted Nginx raw-line bytes match their persisted SHA-256")
    actual = tls.get("observed") or {}
    checks.require(
        actual.get("profile_id") == "tls-hybrid-v1" and actual.get("group") == "X25519MLKEM768" and actual.get("protocol") == "TLSv1.3" and actual.get("cipher") == "TLS_AES_128_GCM_SHA256",
        "G06 records actual hybrid group/protocol/cipher, not requested-only values",
    )
    checks.require(
        actual.get("connection_requests") == "1" and actual.get("session_reused") in {"", "."} and actual.get("early_data") in {"", "0", "."},
        "G06 confirms a fresh connection with no resumption or early data",
    )
    checks.require(
        tls.get("tls_phase_interpretation") == "observed TLS phase; not KEM cost" and "KEM" not in tls.get("tls_phase_time_basis", ""),
        "TLS timing is labeled as observed phase and is not claimed as KEM compute time",
    )

    evidence_refs = observation.get("evidence_refs") or []
    native_ref = next((item for item in evidence_refs if item.get("kind") == "native_bank_journal"), None)
    checks.require(isinstance(native_ref, dict), "observation contains a controlled native journal reference")
    if isinstance(native_ref, dict):
        from app.business.pqc.bank_transport.storage import BANK_ROOT

        journal_name = native_ref["controlled_ref"]
        checks.require(
            journal_name == "bank-verify-" + actual.get("nginx_request_id") + ".json" or journal_name == "bank-verify-" + actual.get("nginx_request_id"),
            "native journal reference derives only from the trusted Nginx request ID",
        )
        if journal_name.endswith(".json"):
            journal_name = journal_name[:-5]
        journal_raw = fixtures._private_file(BANK_ROOT / "evidence" / (journal_name + ".json"), _private_runtime_root(), maximum=4 * 1024 * 1024)
        checks.equal(hashlib.sha256(journal_raw).hexdigest(), native_ref["sha256"], "native bank journal exact bytes match the observation digest")
        from tools.contracts.canonical_encoding import load_json

        journal = load_json(journal_raw)
        checks.require(
            journal.get("run_id") == run["run_id"] and journal.get("packet_id") == actual.get("packet_id") and journal.get("request_id") == actual.get("client_request_id"),
            "native bank journal correlates to the exact owned Run and packet",
        )
        native = journal.get("native_result") or {}
        checks.require(native.get("operation") == "verify_batch" and len(native.get("items", [])) == 100, "real native verify_batch journal covers the full packet")
        checks.require(all(item.get("valid") is True for item in native.get("items", [])), "native verification journal matches accepted DB decisions")

    # Closed allowlist, exact binary content, DB-authoritative result, owner
    # isolation and traversal rejection are exercised through authenticated HTTP.
    from app.business.pqc.orchestration.artifacts import PUBLIC_ARTIFACT_IDS, PUBLIC_ARTIFACT_NAMES

    listing = _active_data(actor.request("GET", f"/runs/{run['run_id']}/artifacts"))
    metadata = listing.get("artifacts")
    checks.require(
        isinstance(metadata, list) and {item.get("name") for item in metadata} == set(PUBLIC_ARTIFACT_NAMES), "artifact HTTP list exposes exactly the closed public allowlist after DB result commit"
    )
    checks.require(
        isinstance(metadata, list) and len(metadata) == len(PUBLIC_ARTIFACT_IDS) and {item.get("artifact_id"): item.get("name") for item in metadata} == dict(PUBLIC_ARTIFACT_IDS),
        "artifact resource identifiers uniquely cover the exact basename allowlist",
    )
    artifact_bytes: dict[str, bytes] = {}
    if isinstance(metadata, list):
        for item in metadata:
            name = item.get("name")
            checks.require(name in PUBLIC_ARTIFACT_NAMES, "listed artifact basename belongs to the exact allowlist")
            artifact_id = item.get("artifact_id")
            checks.require(PUBLIC_ARTIFACT_IDS.get(artifact_id) == name, "listed resource identifier resolves only to its fixed basename")
            downloaded = _active_data(actor.request("GET", f"/runs/{run['run_id']}/artifacts/{artifact_id}"))
            checks.require(
                downloaded.get("artifact_id") == artifact_id and downloaded.get("name") == name and downloaded.get("run_id") == run["run_id"],
                "download response binds the exact Run, resource identifier and basename",
            )
            checks.require(downloaded.get("encoding") == "base64" and type(downloaded.get("size_bytes")) is int, "artifact response preserves exact bytes with base64 and a byte count")
            raw = base64.b64decode(downloaded.get("content_b64", ""), validate=True)
            checks.equal(len(raw), downloaded.get("size_bytes"), "downloaded base64 artifact decodes to the exact declared byte length")
            digest = hashlib.sha256(raw).hexdigest()
            checks.equal(digest, downloaded.get("sha256"), "downloaded artifact bytes match the HTTP SHA-256")
            checks.equal(digest, item.get("sha256"), "downloaded artifact bytes match the listing SHA-256")
            artifact_bytes[name] = raw
    from app.business.pqc.orchestration import runtime_files

    checks.equal(
        artifact_bytes.get("result.json"), runtime_files.json_bytes(result), "public result artifact exact bytes equal the committed authoritative DB result without parsed bool/integer equivalence"
    )
    key = _read_run_private(run["run_id"], "secrets/private-key", 64 * 1024 * 1024)
    token_material = [actor.token.encode("ascii"), actor.foreign_token.encode("ascii")]
    from profiles.tls import gateway

    client_headers, gateway_token_file = gateway.credential_files()
    token_material.extend((_read_private(client_headers, gateway.RUNTIME, 2048), _read_private(gateway_token_file, gateway.RUNTIME, 2048)))
    for name, raw in artifact_bytes.items():
        checks.require(key not in raw and all(secret not in raw for secret in token_material), f"public artifact {name} contains no private key, client JWT, or gateway credential")
        checks.require(b"Authorization:" not in raw and b"Bearer " not in raw, f"public artifact {name} contains no serialized authorization header")

    private_file = _run_root(run["run_id"]) / "secrets/private-key"
    private_info = private_file.stat(follow_symlinks=False)
    checks.require(
        stat.S_ISREG(private_info.st_mode) and private_info.st_uid == os.getuid() and stat.S_IMODE(private_info.st_mode) == 0o600, "native private key remains an owned mode-0600 Run secret"
    )
    checks.require("private-key" not in {item.get("name") for item in (metadata or [])}, "private key is absent from the public artifact allowlist")
    private_response = actor.request("GET", f"/runs/{run['run_id']}/artifacts/private-key")
    checks.require(private_response.status != 200 or private_response.body.get("code") != "0000", "direct private-key artifact request is rejected")
    traversal = "..%2Fsecrets%2Fprivate-key"
    traversal_response = actor.request("GET", f"/runs/{run['run_id']}/artifacts/{traversal}")
    checks.require(traversal_response.status != 200 or traversal_response.body.get("code") != "0000", "encoded path traversal cannot read a Run secret")
    foreign = fixtures.control_request("GET", f"/runs/{run['run_id']}/result", actor.foreign_token)
    foreign_code, foreign_error = _api_error(foreign)
    checks.require(foreign_code != "0000" and foreign_error == "RUN_NOT_FOUND", "separate authenticated user cannot read this owner's Run result")
    for artifact_id in ("result", "private-key"):
        foreign_artifact = fixtures.control_request("GET", f"/runs/{run['run_id']}/artifacts/{artifact_id}", actor.foreign_token)
        foreign_code, foreign_error = _api_error(foreign_artifact)
        checks.require(foreign_code != "0000" and foreign_error == "RUN_NOT_FOUND", "artifact ownership denial precedes resource lookup for a separate authenticated user")
    _assert_partition(checks, result)

    from app.business.pqc.domain.models import RunEventRecord
    from app.business.pqc.orchestration import repository as run_repository
    from worker.pqc.lease import SingleWorkerLease

    event_rows_before = await RunEventRecord.filter(run_id=UUID(run["run_id"])).all()
    seq_before = max((row.seq for row in event_rows_before), default=0)
    final_results_before = sum(row.event_snapshot.get("event_type") == "FINAL_RESULT" for row in event_rows_before)
    checks.equal(final_results_before, 1, "the completed real Run has exactly one durable FINAL_RESULT event before retry")
    checks.require(seq_before > 0, "the real Run event journal has a persisted terminal sequence before retry")
    checks.require(not (runtime_files.RUNS / "active-worker.json").exists(), "the original real worker exited and released its active-worker lease before retry")

    with SingleWorkerLease() as lease:
        checks.require(lease.previous is None, "the real worker flock is acquired without recovering another Run")
        retried = await run_repository.save_terminal(lease, run["run_id"], result)
        checks.equal(retried, result, "production save_terminal accepts an identical already-persisted RunResult idempotently")

    event_rows_after = await RunEventRecord.filter(run_id=UUID(run["run_id"])).all()
    seq_after = max((row.seq for row in event_rows_after), default=0)
    final_results_after = sum(row.event_snapshot.get("event_type") == "FINAL_RESULT" for row in event_rows_after)
    checks.equal(seq_after, seq_before, "idempotent result retry does not append another Run event")
    checks.equal(final_results_after, final_results_before, "idempotent result retry preserves the single FINAL_RESULT event")


async def _gate_g07(checks: Checks, actor: fixtures.LiveActor, APP_SETTINGS: Any) -> None:
    checks.require(APP_SETTINGS.GUARD_ENABLED is True, "framework Guard remains enabled in the private application settings")
    checks.require(
        type(APP_SETTINGS.GUARD_RATE_LIMIT) is int and APP_SETTINGS.GUARD_RATE_LIMIT > 0 and type(APP_SETTINGS.GUARD_RATE_LIMIT_WINDOW) is int and APP_SETTINGS.GUARD_RATE_LIMIT_WINDOW > 0,
        "global Guard rate-limit values remain positive and unchanged",
    )
    from app import fastapi_app
    from app.core.init_app import _make_guard_config

    config = _make_guard_config()
    limits = getattr(config, "endpoint_rate_limits", None)
    checks.require(
        isinstance(limits, dict) and limits.get("/api/v1/auth/login") == (5, 60) and limits.get("/api/v1/auth/refresh-token") == (10, 60),
        "existing login and token-refresh Guard throttles remain at their frozen limits",
    )
    guard_middleware = [item for item in fastapi_app.user_middleware if item.cls.__name__ == "SecurityMiddleware"]
    checks.require(bool(guard_middleware), "the live ASGI app retains its real SecurityMiddleware")

    success = actor.request("GET", "/capabilities")
    checks.require(success.status == 200 and success.body.get("code") == "0000", "authorized real JWT traverses framework authentication, Guard and API permission")
    denied = fixtures.control_request("GET", "/capabilities", actor.denied_token)
    denied_code, denied_error = _api_error(denied)
    checks.require(
        denied_code not in {None, "0000"} and denied_error in {None, "PERMISSION_DENIED"}, "JWT for a real enabled user without P07 API grants is refused by the actual permission dependency"
    )
    missing = fixtures.control_request("GET", "/capabilities", "")
    missing_code, _missing_error = _api_error(missing)
    checks.require(missing_code not in {None, "0000"}, "missing JWT is refused by the actual authentication dependency")

    capabilities = _active_data(success)
    algorithm = _select_algorithm(checks, capabilities, "ml-dsa", "65")
    dataset = await _new_dataset(checks, actor, 1000, 0x5070007)
    run_payload = {
        "datasetId": dataset["dataset_id"],
        "algorithm": {
            "algorithmId": algorithm["algorithm_id"],
            "parameterSetId": algorithm["parameter_set_id"],
            "implementationId": algorithm["implementation_id"],
        },
        "tlsProfileId": "tls-classical-v1",
        "packetSize": 100,
    }

    import threading

    reserved_slots = await asyncio.to_thread(fixtures.reserve_control_slots, 2)
    checks.equal(len(reserved_slots), 2, "the two simultaneous Run creates reserve exactly two global-Guard-budgeted control request slots")
    create_barrier = threading.Barrier(2)

    def submit_run(body: dict[str, Any], reserved_slot: Any) -> fixtures.Reply:
        create_barrier.wait(timeout=10)
        return actor.request("POST", "/runs", body, _reserved_slot=reserved_slot)

    # Two independent authenticated HTTP requests enter the API together; the
    # server-generated Run IDs, not request scheduling, define later FIFO order.
    try:
        replies = await asyncio.gather(
            asyncio.to_thread(submit_run, dict(run_payload), reserved_slots[0]),
            asyncio.to_thread(submit_run, dict(run_payload), reserved_slots[1]),
            return_exceptions=True,
        )
    except BaseException:
        # Cancelling an await cannot stop its HTTP threads. Their unique actor
        # and recovery marker must survive even if the rows are not visible yet.
        _cleanup_blocked(checks, "create-outcome-unconfirmed")
        raise
    created_runs = []
    create_failure: BaseException | None = None
    for reply in replies:
        try:
            if isinstance(reply, BaseException):
                raise fixtures.GateSetupError("CONCURRENT_CREATE_RESPONSE_UNCONFIRMED")
            created = _active_data(reply)
            _track_created_run(created)
            created_runs.append(created)
        except BaseException as error:
            _cleanup_blocked(checks, "create-outcome-unconfirmed")
            create_failure = error
    if create_failure is not None:
        raise create_failure
    for created_run in created_runs:
        checks.require(
            created_run.get("state") == "QUEUED" and created_run.get("config", {}).get("dataset_digest") == dataset["dataset_digest"],
            "each concurrent authenticated request creates a real queued Run bound to the frozen Dataset",
        )
        checks.equal(created_run.get("config", {}).get("packet_timeout_s"), 120, "each concurrent Run retains the frozen 120-second packet timeout")
    run_ids = [created_run["run_id"] for created_run in created_runs]
    checks.equal(len(set(run_ids)), 2, "the concurrent API requests return two distinct server-generated Run identities")

    from app.business.pqc.domain.models import RunMetadata

    rows = [await RunMetadata.get(run_id=UUID(run_id)) for run_id in run_ids]
    checks.require({str(row.run_id) for row in rows} == set(run_ids), "both returned Run identities map to their exact persisted rows")
    ordered_rows = sorted(rows, key=lambda row: (row.created_at, str(row.run_id)))
    ordered_run_ids = [str(row.run_id) for row in ordered_rows]
    checks.require(len(ordered_run_ids) == 2 and ordered_run_ids[0] != ordered_run_ids[1], "actual created_at/run_id values define a unique FIFO claim order")
    runs_by_id = {created_run["run_id"]: created_run for created_run in created_runs}
    first_run_id, second_run_id = ordered_run_ids
    checks.require(first_run_id in runs_by_id and second_run_id in runs_by_id, "FIFO order uses the two identities returned by the authenticated API")

    serving = await _start_worker(serve=True)
    await _wait_state(checks, actor, first_run_id, {"RUNNING"}, timeout_seconds=90)

    stop_sent = False
    try:
        pid = serving.identity["pid"]
        current = fixtures.safe_proc_identity(pid)
        checks.require(
            current == serving.identity and current.get("pgid") == pid and current.get("uid") == os.getuid() and serving.process.returncode is None,
            "SIGSTOP target still has the exact owned serving-worker PID/start-time/PGID/UID/command identity",
        )
        os.kill(pid, signal.SIGSTOP)
        stop_sent = True

        stop_deadline = time.monotonic() + 5
        stopped = False
        while time.monotonic() < stop_deadline:
            current = fixtures.safe_proc_identity(pid)
            checks.require(current == serving.identity, "serving-worker identity remains unchanged while waiting for SIGSTOP")
            if _proc_state(pid) == "T":
                stopped = True
                break
            await asyncio.sleep(0.02)
        checks.require(stopped and _proc_state(pid) == "T", "only the serving worker PID is stopped and /proc reports state T")

        lease = _read_lease()
        checks.require(
            lease.get("worker") == serving.identity and lease.get("run_id") == first_run_id,
            "the stopped worker owns the exact durable lease for the FIFO-first Run",
        )
        first_during = await _status(actor, first_run_id)
        second_during = await _status(actor, second_run_id)
        checks.equal(first_during.get("state"), "RUNNING", "the FIFO-first real Run remains active while its exact worker is stopped")
        checks.equal(second_during.get("state"), "QUEUED", "the other concurrently created Run remains queued behind the active Run")

        concurrent = await _start_worker(capture=True)
        concurrent_output = await _wait_worker(checks, concurrent, timeout_seconds=15, expect_code=1)
        concurrent_value = fixtures._strict_json(concurrent_output)
        checks.require(
            isinstance(concurrent_value, dict) and concurrent_value.get("error_code") == "INVALID_STATE_TRANSITION", "second actual worker process is refused by the cross-process single-worker lease"
        )
        first_during = await _status(actor, first_run_id)
        second_during = await _status(actor, second_run_id)
        checks.require(first_during.get("state") in ACTIVE and second_during.get("state") == "QUEUED", "one worker owns the active execution slot while the concurrent Run remains queued")
    finally:
        if stop_sent:
            current = fixtures.safe_proc_identity(serving.identity["pid"])
            checks.require(
                current == serving.identity and current.get("pgid") == serving.identity["pid"] and current.get("uid") == os.getuid(),
                "SIGCONT is restricted to the unchanged exact owned serving-worker identity",
            )
            os.kill(serving.identity["pid"], signal.SIGCONT)
            resume_deadline = time.monotonic() + 5
            resumed = False
            while time.monotonic() < resume_deadline:
                current = fixtures.safe_proc_identity(serving.identity["pid"])
                checks.require(current == serving.identity, "serving-worker identity remains unchanged while waiting for SIGCONT")
                if _proc_state(serving.identity["pid"]) != "T":
                    resumed = True
                    break
                await asyncio.sleep(0.02)
            checks.require(resumed, "the exact serving worker resumes after the serialized-claim probe")

    await _wait_terminal(checks, actor, first_run_id, timeout_seconds=660)
    await _wait_terminal(checks, actor, second_run_id, timeout_seconds=660)
    first_result = await _run_result(checks, actor, first_run_id)
    second_result = await _run_result(checks, actor, second_run_id)
    checks.require(first_result["state"] == "COMPLETED" and second_result["state"] == "COMPLETED", "serial worker eventually completes both genuine queued Runs")
    _signal_worker(serving, signal.SIGTERM)
    await _wait_worker(checks, serving, timeout_seconds=20)
    checks.require(fixtures.safe_proc_identity(serving.identity["pid"]) is None, "owned serving worker exits after the queue is drained")
    _assert_partition(checks, first_result)
    _assert_partition(checks, second_result)


async def _dispatch(gate_id: str, checks: Checks) -> None:
    checks.require(gate_id in GATE_IDS, "requested gate is one of the fixed P07 acceptance cases")
    _GATE_RUN_IDS.clear()
    APP_SETTINGS, bank_runtime, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(APP_SETTINGS, Tortoise)
    actor: fixtures.LiveActor | None = None
    try:
        await _assert_clean_gate_start(checks)
        actor = await fixtures.create_live_actor(API_NAMES, include_denied=gate_id == "P07-G07")
        checks.require(actor.user_id > 0 and actor.user_name.startswith("p07u"), "gate owns a unique framework user authenticated by a real signed JWT")
        runner = {
            "P07-G01": _gate_g01,
            "P07-G02": _gate_g02,
            "P07-G03": _gate_g03,
            "P07-G04": _gate_g04,
            "P07-G05": lambda value, owner: _gate_g05(value, owner, APP_SETTINGS, bank_runtime),
            "P07-G06": _gate_g06,
            "P07-G07": lambda value, owner: _gate_g07(value, owner, APP_SETTINGS),
        }[gate_id]
        await runner(checks, actor)
    finally:
        for cleanup in (
            lambda: _discover_owned_created_runs(actor),
            lambda: _release_registered_response_holds(checks),
            lambda: _cancel_registered_runs(checks, actor),
            lambda: _cleanup_owned_workers(checks),
            lambda: _close_registered_cancelled_runs(checks, actor),
            lambda: _clear_ready_response_holds(checks, actor),
        ):
            try:
                await cleanup()
            except Exception as error:
                _cleanup_blocked(checks, f"cleanup-stage-{type(error).__name__}")
        try:
            _cleanup_gate_workdirs(checks)
        except Exception as error:
            _cleanup_blocked(checks, f"private-workspace-cleanup-{type(error).__name__}")

        preserve_actor = _persist_cleanup_blocked_marker(checks, actor)
        try:
            if actor is not None and not preserve_actor:
                await fixtures.cleanup_live_actor(actor, APP_SETTINGS)
        except Exception as error:
            _cleanup_blocked(checks, "actor-cleanup-" + _safe_failure(error))
            _persist_cleanup_blocked_marker(checks, actor)
        finally:
            await fixtures.close_live_runtime(Tortoise)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", choices=GATE_IDS, required=True)
    args = parser.parse_args()
    checks = Checks(args.gate)
    # Framework/native output and subordinate process output are deliberately
    # captured; the only stdout record is the aggregate redacted JSON result.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            asyncio.run(_dispatch(args.gate, checks))
        except GateStop:
            pass
        except Exception as error:
            checks.failures.append("gate stopped safely after " + _safe_failure(error))
    result = {
        "gate_id": args.gate,
        "status": "PASS" if checks.assertions > 0 and not checks.failures else "FAIL",
        "assertions": checks.assertions,
        "skipped": 0,
        "failures": checks.failures,
    }
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
