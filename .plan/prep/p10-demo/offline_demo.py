"""P10 real-browser demo adapter draft; do not execute during preparation.

The fixed config, isolated services, static server and actor are owned by the
future deploy/phase1 implementation. Runs are submitted only through the real
browser UI and continue through worker.pqc.engine; this file only launches the
browser and independently reconciles its safe observation with the real ORM.
"""
from __future__ import annotations

import asyncio
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from typing import Any
from uuid import UUID

from native.core.process_control import stop_group


STATIC_ORIGIN = "http://127.0.0.1:19528"
DEMO_SCHEMA = "P10_OFFLINE_DEMO_PLAN_1"
OBSERVATION_SCHEMA = "P10_OFFLINE_BROWSER_OBSERVATION_1"
MAX_OBSERVATION_BYTES = 1024 * 1024
MAX_DRIVER_TIMEOUT_SECONDS = 3900
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
_PROFILE_PATH_KEYS = {
    "profile_id", "project_id", "runtime_root", "framework_root", "application",
    "database", "runs", "redis_database",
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
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_size > maximum
        ):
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
    if not isinstance(plan, dict) or set(plan) != {
        "dataset_seed_100", "dataset_seed_1000", "classical_algorithm", "pqc_algorithm"
    }:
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
        if set(triple) != {"algorithm_id", "parameter_set_id", "implementation_id"} or any(
            not isinstance(item, str) or not item or len(item) > 64 for item in triple.values()
        ):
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
    private_tools_parent = web_root / ".pqc-tooling"
    if private_tools_parent.is_symlink():
        raise DemoPreparationError("generated tooling root cannot be a symlink")
    private_tools_parent.mkdir(mode=0o700, exist_ok=True)
    parent_info = private_tools_parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid() or stat.S_IMODE(parent_info.st_mode) != 0o700:
        raise DemoPreparationError("private staged WEB tooling parent must be owned mode 0700")
    tooling_root = private_tools_parent / "p10"
    if tooling_root.is_symlink():
        raise DemoPreparationError("generated P10 tooling root cannot be a symlink")
    tooling_root.mkdir(mode=0o700, exist_ok=True)
    root_info = tooling_root.stat(follow_symlinks=False)
    if not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) != 0o700:
        raise DemoPreparationError("generated tooling root must be owned mode 0700")
    destination = tooling_root / attempt_root.name
    if not destination.is_absolute() or destination.is_symlink() or not destination.resolve().is_relative_to(tooling_root.resolve()):
        raise DemoPreparationError("browser tooling destination is outside its fixed workspace")
    destination.mkdir(mode=0o700, exist_ok=False)
    driver = repo_root / "deploy/phase1/browser_driver.mjs"
    boundary = repo_root / "web/src/service/pqc/generated/boundary.ts"
    for source in (driver, boundary):
        if source.is_symlink() or source.resolve(strict=True) != source or not source.is_file():
            raise DemoPreparationError("integrated browser driver or generated boundary source is not canonical")
    shutil.copyfile(driver, destination / "driver.mjs", follow_symlinks=False)
    shutil.copyfile(boundary, destination / "boundary.ts", follow_symlinks=False)
    for name in ("driver.mjs", "boundary.ts"):
        os.chmod(destination / name, 0o600)
    return destination


def _remove_browser_tooling(tooling: Path, web_root: Path) -> None:
    expected_parent = web_root / ".pqc-tooling/p10"
    if (
        tooling.is_symlink()
        or tooling.parent != expected_parent
        or tooling.resolve(strict=True).parent != expected_parent.resolve(strict=True)
    ):
        raise DemoPreparationError("private browser tooling cleanup path is not the owned P10 child")
    info = tooling.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise DemoPreparationError("private browser tooling cleanup identity changed")
    shutil.rmtree(tooling)
    if tooling.exists() or tooling.is_symlink():
        raise DemoPreparationError("private browser tooling cleanup did not complete")


def _browser_environment(paths: dict[str, Any], repo_root: Path, *, phase: str, output: Path, plan: Path, prior: Path | None) -> dict[str, str]:
    stage_root = Path(paths["framework_root"]) / "p08-stage"
    web_root = stage_root / "project/web"
    node = repo_root / ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
    browser_root = stage_root / "browsers"
    library_root = stage_root / "browser-libs/usr/lib/x86_64-linux-gnu"
    if not node.is_file() or not (web_root / "node_modules/@playwright/test/package.json").is_file():
        raise DemoPreparationError("locked Node or private staged Playwright dependency is unavailable")
    if not browser_root.is_dir() or not library_root.is_dir():
        raise DemoPreparationError("private offline browser or its locked library directory is unavailable")
    environment = {
        "HOME": str(Path.home()),
        "PATH": f"{node.parent}:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TZ": "UTC",
        "LD_LIBRARY_PATH": str(library_root),
        "PLAYWRIGHT_BROWSERS_PATH": str(browser_root),
        "PQFIN_P10_BROWSER_LIBRARY_PATH": str(library_root),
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


def _launch_browser(paths: dict[str, Any], repo_root: Path, *, phase: str, output: Path, tooling: Path, plan: Path, prior: Path | None) -> dict[str, Any]:
    environment = _browser_environment(paths, repo_root, phase=phase, output=output, plan=plan, prior=prior)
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
    try:
        stdout, _ = process.communicate(timeout=MAX_DRIVER_TIMEOUT_SECONDS)
    finally:
        if process.poll() is None:
            stop_group(process, kind="p10-offline-browser")
    if process.returncode != 0 or len(stdout) > 64 * 1024:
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
            "schema", "phase", "status", "formal_pass", "assertions", "run_ids", "dataset_ids",
            "request_counts", "max_outstanding_by_interface", "errors", "screenshots", "notes",
            "playwright_version", "demo", "repeat_query",
        } if phase == "repeat-query" else {
            "schema", "phase", "status", "formal_pass", "assertions", "run_ids", "dataset_ids",
            "request_counts", "max_outstanding_by_interface", "errors", "screenshots", "notes",
            "playwright_version", "demo",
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
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


async def _read_persisted_runs(user_id: int, run_records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from app.business.pqc.domain.models import Acceptance, AttemptRecord, Dataset, PaymentItem, RunContextRecord, RunMetadata
    from app.business.pqc.orchestration import runtime_files

    results: dict[str, dict[str, Any]] = {}
    for record in run_records:
        run_id = UUID(record["run_id"])
        run = await RunMetadata.filter(run_id=run_id, owner_id=str(user_id)).first()
        if run is None or run.result_snapshot is None:
            raise DemoPreparationError("browser Run is not persisted for the isolated demo actor")
        dataset = await Dataset.filter(dataset_id=run.dataset_id, owner_id=str(user_id)).first()
        if dataset is None or dataset.state != "FROZEN" or dataset.dataset_digest != run.dataset_digest:
            raise DemoPreparationError("Run is not bound to an actor-owned frozen Dataset")
        dataset_count = await PaymentItem.filter(dataset_id=dataset.dataset_id).count()
        if dataset_count != record["item_count"]:
            raise DemoPreparationError("persisted Dataset item count differs from the real browser selection")
        context_row = await RunContextRecord.filter(run_id=run_id).first()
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
        items = await Acceptance.filter(run_id=run_id).all()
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
        attempts = await AttemptRecord.filter(run_id=run_id).all()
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
        experiment = runtime_files.experiment(str(run_id))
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
        "tamper_100", "classical_1000", "hybrid_1000", "same_1000_dataset_id", "same_1000_dataset_digest",
        "create_run_posts", "history_path", "history_run_ids"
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
    return records


async def _run_complete_offline_browser_demo(profile_config: dict[str, Any]) -> dict[str, Any]:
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
    tooling = _prepare_browser_tooling(repo_root, web_root, attempt_root)

    database_open = False
    actor_id = 0
    try:
        # configure() has already bound APP_SETTINGS to the selected P10 DB.
        # This read-only ORM connection does not migrate or initialize data.
        from tortoise import Tortoise
        from app.core.config import APP_SETTINGS
        from app.system.models import User

        await Tortoise.init(config=APP_SETTINGS.TORTOISE_ORM)
        database_open = True
        from app.business.pqc.domain.models import Acceptance, AttemptRecord, Dataset, PaymentItem, RunMetadata

        actor = await User.filter(user_name=actor_name).first()
        if actor is None:
            raise DemoPreparationError("isolated demo actor no longer resolves in its owned database")
        actor_id = actor.id
        del actor
        if await RunMetadata.filter(owner_id=str(actor_id)).count() != 0 or await Dataset.filter(owner_id=str(actor_id)).count() != 0:
            raise DemoPreparationError("selected isolated profile already contains actor-owned demo business rows")

        _launch_browser(
            paths,
            repo_root,
            phase="create",
            output=create_output,
            tooling=tooling,
            plan=plan_path,
            prior=None,
        )
        created = _read_observation(create_output, phase="create")
        records = _assert_demo_shape(created, actor_id)
        before = await _read_persisted_runs(actor_id, records)
        if await RunMetadata.filter(owner_id=str(actor_id)).count() != 3:
            raise DemoPreparationError("actual UI demo did not create exactly three owned Runs")
        dataset_ids = {item["dataset"].dataset_id for item in before.values()}
        payment_total = 0
        for dataset_id in dataset_ids:
            payment_total += await PaymentItem.filter(dataset_id=dataset_id).count()
        if await Dataset.filter(owner_id=str(actor_id)).count() != 2 or len(dataset_ids) != 2 or payment_total != 1100:
            raise DemoPreparationError("actual UI demo did not retain exactly the two intended synthetic Datasets")
        if await Acceptance.filter(run_id__in=[UUID(key) for key in before]).count() != 2100:
            raise DemoPreparationError("actual Runs do not contain exactly 2100 unique item result rows")
        if await AttemptRecord.filter(run_id__in=[UUID(key) for key in before]).count() != 21:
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
        )
        repeated = _read_observation(repeat_output, phase="repeat-query")
        if repeated.get("repeat_query", {}).get("new_run_posts") != 0 or set(repeated.get("repeat_query", {}).get("run_ids", [])) != {
            records[1]["run_id"], records[2]["run_id"]
        }:
            raise DemoPreparationError("repeat history action was not restricted to the exact saved Runs")
        if any(key.startswith("POST ") for key in repeated["request_counts"]):
            raise DemoPreparationError("repeat query issued a business POST")

        after = await _read_persisted_runs(actor_id, records)
        for run_id, prior_state in before.items():
            if (
                after[run_id]["acceptance_counts"] != prior_state["acceptance_counts"]
                or after[run_id]["acceptance_fingerprint"] != prior_state["acceptance_fingerprint"]
                or after[run_id]["attempt_fingerprint"] != prior_state["attempt_fingerprint"]
                or after[run_id]["result_fingerprint"] != prior_state["result_fingerprint"]
            ):
                raise DemoPreparationError("read-only repeat query changed Acceptance, Attempt, or committed Result rows")
        if await RunMetadata.filter(owner_id=str(actor_id)).count() != 3:
            raise DemoPreparationError("repeat query changed the exact Run inventory")

        return {
            "status": "OBSERVED",
            "formal_pass": False,
            "run_ids": [item["run_id"] for item in records],
            "dataset_ids": sorted({item["dataset_id"] for item in records}),
            "all_real_run_counts_match_database": True,
            "distinct_run_keys_proven_by_public_context": True,
            "historical_gets_left_result_acceptance_attempts_unchanged": True,
            "private_browser_outputs": [str(create_output), str(repeat_output)],
            "credentials_exported": False,
            "http_bodies_or_tokens_exported": False,
        }
    finally:
        try:
            if database_open:
                await Tortoise.close_connections()
        finally:
            _remove_browser_tooling(tooling, web_root)
        # The actor file and synthetic business rows remain under the isolated
        # profile for the later P10 stop/restart/history gates. Only in-memory
        # credentials and the browser are closed by the driver. Exact private
        # cleanup belongs to the root-owned P10 profile clean action after all
        # gates have consumed this evidence.
        actor_id = 0
        actor_name = ""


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
