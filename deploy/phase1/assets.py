"""P10 offline assets, bound to current UI evidence and frozen build inputs.

Preparation draft only. ``prepare`` is an explicit offline build operation;
normal service startup only validates the already-published asset tree.
"""

from __future__ import annotations

import ctypes
import fcntl
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path
from typing import Any

from deploy.phase1 import lifecycle as life
from profiles.tls import gateway

ROOT = gateway.ROOT
DATA = gateway.RUNTIME.parent
RUNTIME = gateway.RUNTIME
ASSETS = RUNTIME / "p10-assets"
STAGE_WEB = DATA / "framework/p08-stage/project/web"
TOOLS = ROOT / ".runtime/tools"
P08_EVIDENCE = ROOT / ".plan/evidence/P08.json"
EXPERIMENT_EVIDENCE = ROOT / ".plan/evidence/experiment-settings-01.json"
ROUTE_PLAN = ROOT / "Plan/tools/route_plan.py"
NODE_REL = ".runtime/tools/node-v24.16.0-linux-x64/bin/node"
PNPM_REL = ".runtime/tools/pnpm"
JUST_REL = ".runtime/tools/just"
ICONS = (
    "ant-design",
    "carbon",
    "heroicons",
    "ic",
    "line-md",
    "majesticons",
    "material-symbols",
    "mdi",
    "ph",
)
_DIR_MODE = 0o700
_FILE_MODE = 0o600
_MAX_MANIFEST = 1024 * 1024
_MAX_EVIDENCE = 16 * 1024 * 1024
_MAX_LOG = 128 * 1024 * 1024
_INPUT_IGNORED_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "dist-ssr",
    "coverage",
    "test-results",
    "playwright-report",
    ".pqc-tooling",
}
_BUILD_SETTINGS = {
    "entry": "just build frontend",
    "base": "/api/v1",
    "vite_base": "/",
    "iconify": "http://127.0.0.1:19528/iconify",
    "http_proxy": "N",
    "storage_prefix": "SOY_P10_",
}


def _pairs_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise RuntimeError("P10 JSON contains a duplicate key")
        value[key] = item
    return value


def _read_regular(path: Path, *, maximum: int) -> bytes:
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
        raise RuntimeError("A fixed P10 input is not a bounded regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise RuntimeError("A fixed P10 input changed while opening")
        chunks: list[bytes] = []
        size = 0
        while block := os.read(fd, min(1024 * 1024, maximum + 1 - size)):
            size += len(block)
            if size > maximum:
                raise RuntimeError("A fixed P10 input exceeds its size limit")
            chunks.append(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, opened.st_size):
            raise RuntimeError("A fixed P10 input changed while reading")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _load_json(path: Path, *, maximum: int) -> tuple[dict[str, Any], bytes]:
    raw = _read_regular(path, maximum=maximum)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("A fixed P10 JSON input is malformed") from exc
    if not isinstance(value, dict):
        raise RuntimeError("A fixed P10 JSON input must be an object")
    return value, raw


def _digest_file(path: Path, *, private: bool = False, maximum: int | None = None) -> str:
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise RuntimeError("A P10 digest input is not a regular file")
    if maximum is not None and before.st_size > maximum:
        raise RuntimeError("A P10 digest input exceeds its size limit")
    if private and (before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != _FILE_MODE):
        raise RuntimeError("A P10 private file does not match its ownership, mode, or link policy")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    digest = hashlib.sha256()
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("A P10 digest input changed while opening")
        if private and (opened.st_uid != os.getuid() or opened.st_nlink != 1 or stat.S_IMODE(opened.st_mode) != _FILE_MODE):
            raise RuntimeError("A P10 private file changed its ownership, mode, or link policy")
        total = 0
        while block := os.read(fd, 1024 * 1024):
            total += len(block)
            if maximum is not None and total > maximum:
                raise RuntimeError("A P10 digest input exceeds its size limit")
            digest.update(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, opened.st_size):
            raise RuntimeError("A P10 digest input changed while reading")
        return digest.hexdigest()
    finally:
        os.close(fd)


def _canonical_json_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _raise_walk_error(error: OSError) -> None:
    raise error


def _input_tree_sha256(root: Path) -> str:
    """Hash copied frontend inputs; ignored runtime outputs match P08 staging."""
    if root.is_symlink() or root.resolve(strict=True) != root or not root.is_dir():
        raise RuntimeError("The frontend build input root is not canonical")
    digest = hashlib.sha256()
    for directory, folders, names in os.walk(root, topdown=True, followlinks=False, onerror=_raise_walk_error):
        base = Path(directory)
        folders[:] = sorted(name for name in folders if name not in _INPUT_IGNORED_DIRS)
        if base.is_symlink():
            raise RuntimeError("Frontend build inputs contain a symlinked directory")
        digest.update(b"D\0" + base.relative_to(root).as_posix().encode("utf-8") + b"\n")
        for name in folders:
            if (base / name).is_symlink():
                raise RuntimeError("Frontend build inputs contain a symlinked directory")
        for name in sorted(names):
            if name.startswith(".env") and name.endswith(".local"):
                continue
            path = base / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise RuntimeError("Frontend build inputs contain a non-regular file")
            digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
            digest.update(bytes.fromhex(_digest_file(path)))
            digest.update(b"\n")
    return digest.hexdigest()


def _output_tree_sha256(root: Path) -> str:
    if root.is_symlink() or root.resolve(strict=True) != root or not root.is_dir():
        raise RuntimeError("A prepared asset tree is not canonical")
    digest = hashlib.sha256()
    for directory, folders, names in os.walk(root, topdown=True, followlinks=False, onerror=_raise_walk_error):
        base = Path(directory)
        directory_info = base.lstat()
        if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_uid != os.getuid() or stat.S_IMODE(directory_info.st_mode) != _DIR_MODE:
            raise RuntimeError("Prepared assets contain a directory outside the private policy")
        folders.sort()
        if any((base / name).is_symlink() for name in folders):
            raise RuntimeError("Prepared assets contain a symlinked directory")
        for name in sorted(names):
            path = base / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != _FILE_MODE:
                raise RuntimeError("Prepared assets contain a file outside the private policy")
            digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
            digest.update(bytes.fromhex(_digest_file(path, private=True)))
            digest.update(b"\n")
    return digest.hexdigest()


def _p08_source_snapshot() -> tuple[dict[str, Any], str, str]:
    """Require the current formal P08 evidence and its exact route snapshot."""
    evidence, raw = _load_json(P08_EVIDENCE, maximum=_MAX_EVIDENCE)
    if (
        evidence.get("plan_id") != "P08"
        or evidence.get("status") != "PASS"
        or evidence.get("project_id") != life.PROJECT_ID
        or evidence.get("pack_version") != "1.0.0"
        or not isinstance(evidence.get("source_snapshot"), dict)
    ):
        raise RuntimeError("A current formal P08 source snapshot is required before preparing assets")
    if ROUTE_PLAN.is_symlink() or ROUTE_PLAN.resolve(strict=True) != ROUTE_PLAN:
        raise RuntimeError("The frozen P08 source snapshot tool path is not canonical")
    spec = importlib.util.spec_from_file_location("_p10_route_plan", ROUTE_PLAN)
    if spec is None or spec.loader is None:
        raise RuntimeError("The fixed P08 source snapshot tool is unavailable")
    route_plan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(route_plan)
    index = route_plan.read_json(ROOT / "Plan/plan_index.json")
    p08 = next((entry for entry in index["plans"] if entry.get("id") == "P08"), None)
    if p08 is None:
        raise RuntimeError("The fixed plan index has no P08 entry")
    repo_map = route_plan.read_json(ROOT / ".plan/repo-map.json")
    scopes = repo_map.get("scopes")
    if not isinstance(scopes, dict) or repo_map.get("project_id") != life.PROJECT_ID:
        raise RuntimeError("The frozen repository scope map does not match this project")
    current = {key: route_plan.snapshot_paths(ROOT, scopes[key]) for key in p08["scope_keys"]}
    current["_gate_registration"] = route_plan.snapshot_paths(ROOT, [".plan/gates/P08.json"])
    recorded = evidence["source_snapshot"]
    if recorded != current:
        raise RuntimeError("The recorded P08 source snapshot is stale")
    return recorded, hashlib.sha256(raw).hexdigest(), _canonical_json_sha256(recorded)


def _benchmark_source_inputs() -> dict[str, Any]:
    """Register bench-1 sources as a new build, without claiming legacy PASS."""
    scopes = (
        "benchmark",
        "applications",
        "app/business/pqc",
        "worker/pqc",
        "profiles",
        "native",
        "contracts/v1",
        "tools/contracts",
        "web/src/service/pqc",
        "web/src/views/pqc",
        "web/src/features",
        "tools/transport",
        "scripts/network_lab",
    )
    rows = []
    for scope in scopes:
        base = ROOT / scope
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and not any(part in {"__pycache__", ".pytest_cache", "node_modules", ".git"} for part in path.relative_to(ROOT).parts):
                rows.append({"path": path.relative_to(ROOT).as_posix(), "sha256": _digest_file(path)})
    snapshot = {"release_id": "benchmark-1", "files": rows}
    assembly = {name: os.environ.get(name, "true") for name in ("PQC_PAYMENT_ENABLED", "PQC_LEGACY_HISTORY_ENABLED")}
    if any(value not in {"true", "false"} for value in assembly.values()):
        raise RuntimeError("Optional assembly flags must be explicit booleans")
    return {
        "release_id": "benchmark-1",
        "ui_source_snapshot": snapshot,
        "ui_source_snapshot_sha256": _canonical_json_sha256(snapshot),
        "optional_assembly": assembly,
        "experimental_validation": "NOT_VERIFIED",
    }


def _expected_build_inputs(release_id: str = "legacy") -> dict[str, Any]:
    if release_id not in {"legacy", "benchmark-1"}:
        raise RuntimeError("Unregistered frontend release")
    lock, lock_raw = _load_json(ROOT / ".plan/environment.lock.json", maximum=8 * 1024 * 1024)
    if lock.get("project_id") != life.PROJECT_ID or lock.get("status") != "FROZEN":
        raise RuntimeError("The P10 build requires the frozen project environment lock")
    tools = lock.get("installed_tool_sha256")
    required_tool_paths = (JUST_REL, NODE_REL, PNPM_REL)
    if not isinstance(tools, dict):
        raise RuntimeError("The frozen environment lock does not declare its tool digests")
    actual_tools: dict[str, str] = {}
    for relative in required_tool_paths:
        expected = tools.get(relative)
        actual = _digest_file(ROOT / relative)
        if not isinstance(expected, str) or actual != expected:
            raise RuntimeError("A P10 build tool differs from its frozen environment digest")
        actual_tools[relative] = actual
    pnpm_lock_sha = _digest_file(ROOT / "web/pnpm-lock.yaml")
    lockfiles = lock.get("framework_lockfiles")
    if not isinstance(lockfiles, dict) or lockfiles.get("web/pnpm-lock.yaml") != pnpm_lock_sha:
        raise RuntimeError("The frontend lockfile differs from the frozen environment lock")
    if release_id == "legacy":
        snapshot, evidence_sha, snapshot_sha, evidence_plan = _ui_source_snapshot()
        source_inputs = {"ui_source_snapshot": snapshot, "ui_evidence_sha256": evidence_sha, "ui_source_snapshot_sha256": snapshot_sha, "ui_evidence_plan_id": evidence_plan}
    else:
        source_inputs = _benchmark_source_inputs()
    return {
        **source_inputs,
        "frontend_source_sha256": _input_tree_sha256(ROOT / "web"),
        "justfile_sha256": _digest_file(ROOT / "justfile"),
        "frontend_lock_sha256": pnpm_lock_sha,
        "environment_lock_sha256": hashlib.sha256(lock_raw).hexdigest(),
        "locked_tools_sha256": actual_tools,
        "frontend_build": dict(_BUILD_SETTINGS),
        "iconify_prefixes": list(ICONS),
    }


def _ui_source_snapshot() -> tuple[dict[str, Any], str, str, str]:
    if not EXPERIMENT_EVIDENCE.exists():
        snapshot, evidence_sha, snapshot_sha = _p08_source_snapshot()
        return snapshot, evidence_sha, snapshot_sha, "P08"
    evidence, raw = _load_json(EXPERIMENT_EVIDENCE, maximum=_MAX_EVIDENCE)
    if evidence.get("plan_id") != "EXPERIMENT-SETTINGS-01" or evidence.get("status") != "PASS":
        raise RuntimeError("Current experiment-settings acceptance must pass before preparing assets")
    gates = evidence.get("gates", [])
    if {item.get("id") for item in gates if item.get("status") == "PASS"} != {f"G{number:02}" for number in range(1, 11)}:
        raise RuntimeError("Experiment-settings acceptance gates are incomplete")
    recorded = evidence.get("source_snapshot", {}).get("files")
    if not isinstance(recorded, list):
        raise RuntimeError("Experiment-settings acceptance has no source inventory")
    # Lifecycle/build tooling has its own regression checks. Do not relabel
    # historic P08 evidence or treat those checks as new crypto execution.
    scopes = ("app/business/pqc/", "worker/pqc/", "profiles/", "contracts/v1/", "tools/contracts/", "web/src/service/pqc/", "web/src/views/pqc/")
    rows = [row for row in recorded if isinstance(row, dict) and isinstance(row.get("path"), str) and row["path"].startswith(scopes)]
    names = {row["path"] for row in rows}
    current = set()
    for scope in scopes:
        for path in (ROOT / scope).rglob("*"):
            if path.is_file() and not any(part in {"__pycache__", ".pytest_cache"} for part in path.parts):
                current.add(path.relative_to(ROOT).as_posix())
    if not rows or len(names) != len(rows) or names != current:
        raise RuntimeError("Experiment-settings acceptance source inventory is incomplete or stale")
    for row in rows:
        path = ROOT / row["path"]
        if path.resolve(strict=True) != path or _digest_file(path) != row.get("sha256"):
            raise RuntimeError("Experiment-settings accepted production source changed: " + row["path"])
    snapshot = {"plan_id": "EXPERIMENT-SETTINGS-01", "files": rows}
    return snapshot, hashlib.sha256(raw).hexdigest(), _canonical_json_sha256(snapshot), "EXPERIMENT-SETTINGS-01"


def _verify_staged_sources(project: Path, inputs: dict[str, Any]) -> None:
    if _input_tree_sha256(project / "web") != inputs["frontend_source_sha256"]:
        raise RuntimeError("Private staged frontend source differs from the frozen project source")
    if _digest_file(project / "justfile") != inputs["justfile_sha256"]:
        raise RuntimeError("Private staged Justfile differs from the frozen project build entry")
    for row in inputs.get("ui_source_snapshot", {}).get("files", []):
        if row["path"].startswith("applications/") and row["path"].endswith(".ts") and _digest_file(project / row["path"]) != row["sha256"]:
            raise RuntimeError("Private staged application encoder differs from its build input")


def _sync_private_frontend(runtime) -> None:
    """Copy only frontend build inputs without P08 helper review-file writes."""
    source_web = ROOT / "web"
    _input_tree_sha256(source_web)
    if runtime.WEB.exists() or runtime.WEB.is_symlink():
        _input_tree_sha256(runtime.WEB)

    ignored_names = set(_INPUT_IGNORED_DIRS)

    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in ignored_names or (name.startswith(".env") and name.endswith(".local"))}

    shutil.copytree(source_web, runtime.WEB, ignore=ignore, dirs_exist_ok=True, symlinks=True)
    if (ROOT / "applications").exists():
        shutil.copytree(ROOT / "applications", runtime.PROJECT / "applications", ignore=ignore, dirs_exist_ok=True, symlinks=True)
    os.chmod(runtime.WEB, _DIR_MODE)
    raw_justfile = _read_regular(ROOT / "justfile", maximum=4 * 1024 * 1024)
    staged_justfile = runtime.PROJECT / "justfile"
    fd = os.open(staged_justfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, _FILE_MODE)
    try:
        os.fchmod(fd, _FILE_MODE)
        view = memoryview(raw_justfile)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_log_file(path: Path, *, append: bool = False) -> int:
    flags = os.O_WRONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    if append:
        flags |= os.O_APPEND
        fd = os.open(path, flags)
    else:
        flags |= os.O_CREAT | os.O_EXCL
        fd = os.open(path, flags, _FILE_MODE)
        os.fchmod(fd, _FILE_MODE)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != _FILE_MODE:
        os.close(fd)
        raise RuntimeError("P10 build diagnostics are outside the private-file policy")
    return fd


def _copy_tree_no_follow(source: Path, destination: Path) -> None:
    """Copy a regular directory tree without ever following a source symlink."""
    if source.is_symlink() or source.resolve(strict=True) != source or not source.is_dir():
        raise RuntimeError("A source asset directory is not a canonical directory")
    destination.mkdir(mode=_DIR_MODE)
    os.chmod(destination, _DIR_MODE)
    for entry in os.scandir(source):
        source_path = source / entry.name
        target_path = destination / entry.name
        info = entry.stat(follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise RuntimeError("A source asset tree contains a symlink")
        if stat.S_ISDIR(info.st_mode):
            _copy_tree_no_follow(source_path, target_path)
            continue
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError("A source asset tree contains a special file")
        source_fd = os.open(source_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
        target_fd = os.open(target_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _FILE_MODE)
        try:
            opened = os.fstat(source_fd)
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise RuntimeError("A source asset changed while copying")
            os.fchmod(target_fd, _FILE_MODE)
            while block := os.read(source_fd, 1024 * 1024):
                view = memoryview(block)
                while view:
                    written = os.write(target_fd, view)
                    view = view[written:]
            os.fsync(target_fd)
        finally:
            os.close(source_fd)
            os.close(target_fd)
    directory_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _make_iconify_tree(runtime, destination: Path, log_path: Path) -> None:
    destination.mkdir(mode=_DIR_MODE)
    os.chmod(destination, _DIR_MODE)
    node_script = (
        "const fs=require('node:fs'),p=require('node:path');"
        "const prefixes=" + json.dumps(list(ICONS)) + ";"
        "const base=p.dirname(require.resolve('@iconify/json/package.json'));"
        "for(const prefix of prefixes){const value=JSON.parse(fs.readFileSync(p.join(base,'json',prefix+'.json'),'utf8'));"
        "if(value.prefix!==prefix||!value.icons)throw Error('invalid locked icon collection');"
        "fs.writeFileSync(p.join(process.argv[1],prefix+'.json'),JSON.stringify(value),{mode:0o600,flag:'wx'});}"
    )
    log_fd = _write_log_file(log_path, append=True)
    with os.fdopen(log_fd, "ab") as output:
        subprocess.run(
            [str(runtime.NODE), "-e", node_script, str(destination)],
            cwd=runtime.WEB,
            env=_build_environment(runtime),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=30,
        )
        output.flush()
        os.fsync(output.fileno())


def _build_environment(runtime) -> dict[str, str]:
    env = runtime.environment()
    for name in tuple(env):
        if name.startswith("VITE_") or name in {"NODE_OPTIONS", "NODE_PATH"}:
            env.pop(name, None)
        elif name.startswith("NPM_CONFIG_") or name.startswith("npm_config_"):
            env.pop(name, None)
    env.update(
        VITE_SERVICE_BASE_URL="/api/v1",
        VITE_PQC_PAYMENT_ENABLED=os.environ.get("PQC_PAYMENT_ENABLED", "true"),
        VITE_PQC_LEGACY_HISTORY_ENABLED=os.environ.get("PQC_LEGACY_HISTORY_ENABLED", "true"),
        VITE_BASE_URL="/",
        VITE_HTTP_PROXY="N",
        VITE_ICONIFY_URL=_BUILD_SETTINGS["iconify"],
        VITE_STORAGE_PREFIX=_BUILD_SETTINGS["storage_prefix"],
        NPM_CONFIG_USERCONFIG="/dev/null",
        NPM_CONFIG_CACHE=str(runtime.STAGE / "npm-cache"),
        npm_config_store_dir=str(runtime.DATA / "framework/pnpm-store"),
        npm_config_offline="true",
    )
    return env


def _verify_private_directory(path: Path, *, expected: tuple[int, int] | None = None) -> os.stat_result:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("P10 temporary path is not canonical")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != _DIR_MODE or (expected is not None and (info.st_dev, info.st_ino) != expected):
        raise RuntimeError("P10 temporary directory ownership or identity changed")
    return info


def _create_stage() -> tuple[Path, str, tuple[int, int]]:
    gateway._private_dir(RUNTIME, boundary=RUNTIME.parent)
    for _ in range(8):
        token = uuid.uuid4().hex
        path = RUNTIME / f".p10-assets-stage-{token}"
        try:
            os.mkdir(path, _DIR_MODE)
        except FileExistsError:
            continue
        created = path.lstat()
        if not stat.S_ISDIR(created.st_mode) or created.st_uid != os.getuid():
            raise RuntimeError("New P10 staging path is not a current-owner directory")
        identity = (created.st_dev, created.st_ino)
        fd: int | None = None
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
            os.fchmod(fd, _DIR_MODE)
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != _DIR_MODE:
                raise RuntimeError("New P10 staging directory is outside the private policy")
            current = path.lstat()
            if (current.st_dev, current.st_ino) != identity or (info.st_dev, info.st_ino) != identity:
                raise RuntimeError("New P10 staging directory changed identity")
        except BaseException:
            if fd is not None:
                os.close(fd)
                fd = None
            _cleanup_stage(path, identity)
            raise
        if fd is not None:
            os.close(fd)
        return path, token, identity
    raise RuntimeError("Could not allocate an exclusive P10 staging directory")


def _check_private_entry(info: os.stat_result, *, device: int, directory: bool) -> None:
    if directory:
        valid = stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == _DIR_MODE
    else:
        valid = stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == _FILE_MODE
    if not valid or info.st_uid != os.getuid() or info.st_dev != device:
        raise RuntimeError("P10 staging entry is outside the private cleanup policy")


def _remove_contents(directory_fd: int, *, device: int) -> None:
    for name in os.listdir(directory_fd):
        if not name or name in {".", ".."} or "/" in name or "\x00" in name:
            raise RuntimeError("P10 staging entry has an invalid name")
        before = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if stat.S_ISDIR(before.st_mode):
            _check_private_entry(before, device=device, directory=True)
            child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=directory_fd)
            try:
                opened = os.fstat(child_fd)
                if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                    raise RuntimeError("P10 staging subdirectory changed identity")
                _remove_contents(child_fd, device=device)
            finally:
                os.close(child_fd)
            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
                raise RuntimeError("P10 staging subdirectory changed before removal")
            os.rmdir(name, dir_fd=directory_fd)
            continue
        _check_private_entry(before, device=device, directory=False)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0), dir_fd=directory_fd)
        try:
            opened = os.fstat(fd)
            _check_private_entry(opened, device=device, directory=False)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise RuntimeError("P10 staging file changed identity")
        finally:
            os.close(fd)
        current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise RuntimeError("P10 staging file changed before removal")
        os.unlink(name, dir_fd=directory_fd)


def _cleanup_stage(path: Path, expected: tuple[int, int]) -> None:
    if not path.exists() and not path.is_symlink():
        return
    prefix = ".p10-assets-stage-"
    suffix = path.name[len(prefix) :] if path.name.startswith(prefix) else ""
    if path.parent != RUNTIME or len(suffix) != 32 or any(character not in "0123456789abcdef" for character in suffix):
        raise RuntimeError("P10 cleanup target is outside its unique staging child")
    _verify_private_directory(path, expected=expected)
    parent_fd = os.open(RUNTIME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        root_fd = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=parent_fd)
        try:
            root_info = os.fstat(root_fd)
            if (root_info.st_dev, root_info.st_ino) != expected:
                raise RuntimeError("P10 cleanup directory changed identity")
            _remove_contents(root_fd, device=root_info.st_dev)
        finally:
            os.close(root_fd)
        current = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != expected:
            raise RuntimeError("P10 cleanup directory changed before removal")
        os.rmdir(path.name, dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def _archive_build_log(stage: Path, token: str) -> None:
    source = stage / "build.log"
    if not source.exists() and not source.is_symlink():
        return
    info = source.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != _FILE_MODE:
        raise RuntimeError("P10 build diagnostics changed identity and were retained in staging")
    archive = RUNTIME / f"p10-assets-build-{token}.log"
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        archive_fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _FILE_MODE)
    except BaseException:
        os.close(source_fd)
        raise
    try:
        os.fchmod(archive_fd, _FILE_MODE)
        opened = os.fstat(source_fd)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise RuntimeError("P10 build diagnostics changed while archiving")
        while block := os.read(source_fd, 1024 * 1024):
            view = memoryview(block)
            while view:
                written = os.write(archive_fd, view)
                view = view[written:]
        os.fsync(archive_fd)
    except BaseException:
        archive_identity = os.fstat(archive_fd)
        os.close(source_fd)
        os.close(archive_fd)
        try:
            current = archive.lstat()
            if (
                not stat.S_ISLNK(current.st_mode)
                and stat.S_ISREG(current.st_mode)
                and (current.st_dev, current.st_ino) == (archive_identity.st_dev, archive_identity.st_ino)
                and current.st_uid == os.getuid()
                and current.st_nlink == 1
                and stat.S_IMODE(current.st_mode) == _FILE_MODE
            ):
                archive.unlink()
        except FileNotFoundError:
            pass
        raise
    else:
        os.close(source_fd)
        os.close(archive_fd)
    parent_fd = os.open(RUNTIME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def _rename_noreplace(source: Path, destination: Path) -> None:
    """Use Linux atomic RENAME_NOREPLACE; never replace an existing release."""
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RuntimeError("This bound Linux runtime has no atomic no-replace directory rename")
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


def _manifest_at(path: Path, expected_inputs: dict[str, Any]) -> dict[str, Any]:
    if path.parent != RUNTIME or (path.name != ASSETS.name and not path.name.startswith(".p10-assets-stage-")):
        raise RuntimeError("Prepared release assets are outside the fixed runtime child")
    gateway._private_dir(path, boundary=RUNTIME)
    entries = {entry.name for entry in os.scandir(path)}
    if entries != {"dist", "iconify", "manifest.json", "build.log"}:
        raise RuntimeError("Prepared release asset tree is incomplete or contains unexpected entries")
    manifest_raw = life._private_file(path / "manifest.json", maximum=_MAX_MANIFEST)
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Prepared release manifest is malformed") from exc
    required = {
        "schema_version",
        "project_id",
        "build_inputs",
        "dist_sha256",
        "iconify_sha256",
        "build_log_sha256",
        "offline_from_scratch_compilation",
        "runtime_platform",
    }
    if (
        not isinstance(manifest, dict)
        or set(manifest) != required
        or manifest.get("schema_version") != "1.0.0"
        or manifest.get("project_id") != life.PROJECT_ID
        or manifest.get("build_inputs") != expected_inputs
        or manifest.get("offline_from_scratch_compilation") != "NOT_VERIFIED"
        or manifest.get("runtime_platform") != "BOUND_UBUNTU_24_04_WSL"
    ):
        raise RuntimeError("Prepared release manifest is not bound to the current frozen inputs")
    dist_digest = _output_tree_sha256(path / "dist")
    icon_digest = _output_tree_sha256(path / "iconify")
    log_digest = _digest_file(path / "build.log", private=True, maximum=_MAX_LOG)
    if manifest.get("dist_sha256") != dist_digest or manifest.get("iconify_sha256") != icon_digest or manifest.get("build_log_sha256") != log_digest:
        raise RuntimeError("Prepared release output differs from its manifest")
    icon_entries = {entry.name for entry in os.scandir(path / "iconify")}
    if icon_entries != {f"{prefix}.json" for prefix in ICONS}:
        raise RuntimeError("Prepared Iconify tree differs from the fixed collection allowlist")
    return manifest


def _read_manifest(*, require_current_sources: bool = True) -> dict[str, Any]:
    manifest, _ = _load_json(ASSETS / "manifest.json", maximum=_MAX_MANIFEST)
    release_id = manifest.get("build_inputs", {}).get("release_id", "legacy")
    if release_id not in {"legacy", "benchmark-1"}:
        raise RuntimeError("Unregistered frontend release")
    # Stopping validates the running artifact and exact process ownership. A
    # working-tree edit must not prevent the existing safe-stop proof running.
    inputs = _expected_build_inputs(release_id) if require_current_sources else manifest.get("build_inputs")
    if not isinstance(inputs, dict):
        raise RuntimeError("Running release has no build inputs")
    return _manifest_at(ASSETS, inputs)


def _check_measurement_owner() -> None:
    lock = ROOT / ".plan/claims/measurement.lock"
    if not lock.exists() and not lock.is_symlink():
        return
    if lock.is_symlink() or not lock.is_dir():
        raise RuntimeError("The Plan measurement claim is not a canonical directory")
    owner, _ = _load_json(lock / "owner.json", maximum=65536)
    if owner.get("plan_id") != "P10":
        raise RuntimeError("Release build cannot overlap another Plan measurement")


def _new_manifest(stage: Path, build_inputs: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_id": life.PROJECT_ID,
        "build_inputs": build_inputs,
        "dist_sha256": _output_tree_sha256(stage / "dist"),
        "iconify_sha256": _output_tree_sha256(stage / "iconify"),
        "build_log_sha256": _digest_file(stage / "build.log", private=True, maximum=_MAX_LOG),
        "offline_from_scratch_compilation": "NOT_VERIFIED",
        "runtime_platform": "BOUND_UBUNTU_24_04_WSL",
    }


def prepare(release_id: str = "legacy") -> dict[str, Any]:
    """Build in a private unique directory and publish atomically, without replacement."""
    _check_measurement_owner()
    from tests.ui.pqc import runtime

    runtime.preflight()
    _sync_private_frontend(runtime)
    inputs = _expected_build_inputs(release_id)
    _verify_staged_sources(runtime.PROJECT, inputs)
    if ASSETS.exists() or ASSETS.is_symlink():
        return {"status": "PREPARED", "manifest": _manifest_at(ASSETS, inputs), "reused": True}

    stage, token, stage_identity = _create_stage()
    published = False
    original_error: BaseException | None = None
    try:
        env = _build_environment(runtime)
        log_path = stage / "build.log"
        log_fd = _write_log_file(log_path)
        with os.fdopen(log_fd, "ab") as output:
            result = subprocess.run(
                [str(runtime.TOOLS / "just"), "build", "frontend"],
                cwd=runtime.PROJECT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=900,
            )
            output.flush()
            os.fsync(output.fileno())
        if result.returncode:
            raise RuntimeError("The original locked frontend build failed; private diagnostics are retained")

        _copy_tree_no_follow(runtime.WEB / "dist", stage / "dist")
        _make_iconify_tree(runtime, stage / "iconify", log_path)
        manifest = _new_manifest(stage, inputs)
        life._write_new_private(stage / "manifest.json", manifest)
        _manifest_at(stage, inputs)
        try:
            _rename_noreplace(stage, ASSETS)
            published = True
            parent_fd = os.open(RUNTIME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
            return {"status": "PREPARED", "manifest": manifest, "reused": False}
        except OSError:
            # A concurrent complete preparation may win the no-replace race;
            # reuse only if every current input and published output matches.
            if ASSETS.exists() or ASSETS.is_symlink():
                existing = _manifest_at(ASSETS, inputs)
                return {"status": "PREPARED", "manifest": existing, "reused": True}
            raise
    except BaseException as exc:
        original_error = exc
        raise
    finally:
        if not published and (stage.exists() or stage.is_symlink()):
            try:
                _archive_build_log(stage, token)
                _cleanup_stage(stage, stage_identity)
            except Exception as cleanup_error:
                if original_error is None:
                    raise RuntimeError("P10 private staging cleanup was blocked; diagnostics remain in staging") from cleanup_error
                raise RuntimeError("P10 preparation failed and safe staging cleanup was blocked") from original_error


def refresh(release_id: str = "legacy", *, force: bool = False) -> dict[str, Any]:
    """Retain a verified old build before an explicit offline rebuild, while stopped."""
    from . import manager

    manager._private_control()
    descriptor = os.open(manager.CONTROL / "deployment.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    archive = None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("P10 deployment lock is not private")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if manager.MARKER.exists() or manager.MARKER.is_symlink() or manager.SOCKET.exists() or manager.SOCKET.is_symlink():
            raise RuntimeError("Stop and recover the P10 manager before refreshing assets")
        for profile in ("main", "clean"):
            if any(
                (RUNTIME / relative).exists() or (RUNTIME / relative).is_symlink()
                for relative in (
                    f"application-p10-{profile}/process.json",
                    f"runs-p10-{profile}/active-worker.json",
                    *(f"p10-{profile}/services/{role}.owner.json" for role in ("api", "serial-worker", "static-ui")),
                )
            ):
                raise RuntimeError("P10 service ownership remains; refusing to refresh assets")
        inputs = _expected_build_inputs(release_id)
        if ASSETS.exists() or ASSETS.is_symlink():
            prior, _ = _load_json(ASSETS / "manifest.json", maximum=_MAX_MANIFEST)
            _manifest_at(ASSETS, prior.get("build_inputs"))
            if prior["build_inputs"] == inputs and not force:
                return {"status": "PREPARED", "manifest": prior, "reused": True}
            archive = RUNTIME / ("p10-assets-retained-" + uuid.uuid4().hex)
            _rename_noreplace(ASSETS, archive)
        try:
            return prepare(release_id)
        except BaseException:
            if archive is not None and not ASSETS.exists() and not ASSETS.is_symlink():
                _rename_noreplace(archive, ASSETS)
            raise
    finally:
        os.close(descriptor)


def instance_config(profile: str, *, for_stop: bool = False) -> life.InstanceConfig:
    if profile not in {"main", "clean"}:
        raise RuntimeError("Release profile must be main or clean")
    manifest = _read_manifest(require_current_sources=False) if for_stop else _read_manifest()
    lock, _ = _load_json(ROOT / ".plan/environment.lock.json", maximum=8 * 1024 * 1024)
    nginx = ROOT / ".runtime/crypto/install/nginx/sbin/nginx"
    config = life.InstanceConfig(
        repo_root=ROOT,
        data_root=DATA,
        runtime_root=RUNTIME,
        profile=profile,
        instance_root=RUNTIME / f"p10-{profile}",
        dist_sha256=manifest["dist_sha256"],
        iconify_collections=ICONS,
        nginx_binary=nginx,
        nginx_sha256=lock["native_artifact_sha256"][str(nginx)],
        python_binary=DATA / "framework/venv/bin/python",
    )
    life._private_tree(config.instance_root, boundary=RUNTIME)
    life._private_tree(config.service_root, boundary=config.instance_root)
    life._private_tree(config.nginx_root, boundary=config.instance_root)
    if config.iconify_root.exists() or config.iconify_root.is_symlink():
        if _output_tree_sha256(config.iconify_root) != manifest["iconify_sha256"]:
            raise RuntimeError("Profile-local icon assets differ from the release manifest")
    else:
        _copy_tree_no_follow(ASSETS / "iconify", config.iconify_root)
    if _output_tree_sha256(config.iconify_root) != manifest["iconify_sha256"]:
        raise RuntimeError("Profile-local icon assets differ from the release manifest")
    template = _read_regular(ROOT / "deploy/phase1/web.conf.template", maximum=1024 * 1024).decode("utf-8")
    for directory in (config.nginx_root, config.dist_root, config.iconify_root):
        if any(character in str(directory) for character in ('"', "$", ";", "{", "}", "\r", "\n")):
            raise RuntimeError("Fixed static-host path contains Nginx configuration metacharacters")
    restricted = {".map", ".pem", ".key", ".sqlite", ".sqlite3", ".db", ".log", ".conf", ".sh", ".py", ".toml"}
    for path in config.dist_root.rglob("*"):
        if path.is_symlink() or any(part.startswith(".") for part in path.relative_to(config.dist_root).parts) or path.suffix.lower() in restricted:
            raise RuntimeError("Prepared dist contains a hidden, linked or restricted static file")
    mapping = "\n".join(
        f"        location = /iconify/{prefix}.json {{\n"
        f'            alias "{config.iconify_root}/{prefix}.json";\n'
        "            default_type application/json;\n"
        '            add_header Cache-Control "public, max-age=86400" always;\n'
        "        }"
        for prefix in ICONS
    )
    content = template.replace("@NGINX_ROOT@", str(config.nginx_root)).replace("@DIST_ROOT@", str(config.dist_root)).replace("@ICONIFY_LOCATIONS@", mapping).encode()
    if config.nginx_conf.exists() or config.nginx_conf.is_symlink():
        if life._private_file(config.nginx_conf) != content:
            raise RuntimeError("The fixed profile static-host config changed")
    else:
        descriptor = os.open(config.nginx_conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        parent_fd = os.open(config.nginx_conf.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    return config
