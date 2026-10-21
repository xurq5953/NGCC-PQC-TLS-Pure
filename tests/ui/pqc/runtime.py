"""Project-shaped private frontend staging through the original Just recipes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOCK = json.loads((ROOT / ".plan/environment.lock.json").read_text())
BINDING = json.loads((ROOT / ".plan/repo_binding.local.json").read_text())
DATA = Path(LOCK["runtime_data_root"])
STAGE = DATA / "framework/p08-stage"
PROJECT = STAGE / "project"
WEB = PROJECT / "web"
TOOLS = ROOT / ".runtime/tools"
NODE = TOOLS / "node-v24.16.0-linux-x64/bin/node"
GENERATED = ("src/router/elegant/imports.ts", "src/router/elegant/routes.ts", "src/router/elegant/transform.ts", "src/typings/elegant-router.d.ts")


def private_directory(path: Path) -> None:
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(DATA):
        raise RuntimeError("P08 private directory binding refused")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("P08 private directory ownership/mode refused")


def preflight() -> None:
    if os.name != "posix" or str(ROOT) != LOCK["runtime_repo_root"] or BINDING["runtime_repo_root"] != str(ROOT):
        raise RuntimeError("P08 requires the exact frozen WSL repository")
    if BINDING["runtime_data_root"] != str(DATA) or str(DATA).startswith("/mnt/"):
        raise RuntimeError("P08 private Linux data binding refused")
    private_directory(DATA)
    private_directory(STAGE)
    private_directory(PROJECT)
    for name in (".runtime/tools/just", ".runtime/tools/uv", ".runtime/tools/pnpm", ".runtime/tools/node-v24.16.0-linux-x64/bin/node"):
        path = ROOT / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != LOCK["installed_tool_sha256"][name]:
            raise RuntimeError("P08 frozen tool digest refused: " + name)


def environment() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        PATH=f"{TOOLS}:{NODE.parent}:" + env.get("PATH", ""),
        NPM_CONFIG_USERCONFIG="/dev/null",
        NPM_CONFIG_CACHE=str(STAGE / "npm-cache"),
        npm_config_store_dir=str(DATA / "framework/pnpm-store"),
        PNPM_HOME=str(TOOLS / "pnpm-home"),
        SKIP_INSTALL_SIMPLE_GIT_HOOKS="1",
        VITE_SERVICE_BASE_URL="http://127.0.0.1:20999/api/v1",
        VITE_ICONIFY_URL="http://127.0.0.1:20527/iconify",
        VITE_HTTP_PROXY="Y",
        VITE_PROXY_LOG="N",
        VITE_STORAGE_PREFIX="SOY_P08_",
        VITE_BASE_URL="/",
        VITE_APP_TITLE="模拟付款实验",
        VITE_AUTH_ROUTE_MODE="dynamic",
        VITE_AUTOMATICALLY_DETECT_UPDATE="N",
        PLAYWRIGHT_BROWSERS_PATH=str(STAGE / "browsers"),
        PQFIN_P08_BROWSER_LIBRARY_PATH=str(STAGE / "browser-libs/usr/lib/x86_64-linux-gnu"),
    )
    return env


def call(argv: list[str], *, cwd: Path = WEB, capture: bool = False, timeout: float = 900) -> str:
    result = subprocess.run(argv, cwd=cwd, env=environment(), check=True, text=True, capture_output=capture, timeout=timeout)
    return result.stdout if capture else ""


def sync_sources() -> None:
    preflight()
    shutil.copyfile(ROOT / "justfile", PROJECT / "justfile")

    def ignored(_directory: str, names: list[str]) -> set[str]:
        return {
            name for name in names if name in {"node_modules", "dist", "dist-ssr", "coverage", ".git", "test-results", "playwright-report"} or (name.startswith(".env") and name.endswith(".local"))
        }

    shutil.copytree(ROOT / "web", WEB, ignore=ignored, dirs_exist_ok=True)
    if (ROOT / "applications").exists():
        shutil.copytree(ROOT / "applications", PROJECT / "applications", ignore=ignored, dirs_exist_ok=True)
    os.chmod(WEB, 0o700)
    # This obsolete view helper was copied by this stage before the assigned
    # view owner consolidated its types into the unique service boundary.
    stale = WEB / "src/views/pqc/dashboard/modules/observed-run-details.ts"
    source = ROOT / "web/src/views/pqc/dashboard/modules/observed-run-details.ts"
    if stale.exists() and not source.exists():
        info = stale.stat(follow_symlinks=False)
        if stale.resolve() != stale or not stale.is_relative_to(WEB) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise RuntimeError("P08 stale private source cleanup refused")
        digest = hashlib.sha256(stale.read_bytes()).hexdigest()
        stale.unlink()
        (ROOT / ".plan/reviews/P08-stale-private-view-cleanup.json").write_text(json.dumps({"target": str(stale), "sha256": digest, "source_absent": True, "private_stage_only": True}) + "\n")


def prepare() -> None:
    sync_sources()
    lock_before = hashlib.sha256((WEB / "pnpm-lock.yaml").read_bytes()).hexdigest()
    call([str(TOOLS / "pnpm"), "install", "--offline", "--frozen-lockfile"])
    if hashlib.sha256((WEB / "pnpm-lock.yaml").read_bytes()).hexdigest() != lock_before:
        raise RuntimeError("P08 staging changed frozen pnpm lock")
    print(json.dumps({"status": "PREPARED_OFFLINE", "project": str(PROJECT), "lock_sha256": lock_before}))


def inspect_tools() -> None:
    preflight()
    script = """const {chromium}=require('@playwright/test'); const fs=require('node:fs');
const p=chromium.executablePath();
console.log(JSON.stringify({playwright:require('@playwright/test/package.json').version, chromium_path:p, chromium_exists:fs.existsSync(p)}));"""
    value = json.loads(call([str(NODE), "-e", script], capture=True))
    if value["chromium_exists"]:
        browser = Path(value["chromium_path"])
        value["chromium_sha256"] = hashlib.sha256(browser.read_bytes()).hexdigest()
    shells = sorted((STAGE / "browsers").glob("chromium_headless_shell-*/chrome-linux/headless_shell"))
    value["headless_shells"] = [{"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in shells if path.is_file() and not path.is_symlink()]
    value.update(node=call([str(NODE), "--version"], capture=True).strip(), pnpm=call([str(TOOLS / "pnpm"), "--version"], capture=True).strip(), metadata_only=True)
    (ROOT / ".plan/reviews/P08-actual-browser-preflight.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))


def export_routes() -> None:
    preflight()
    if (ROOT / ".plan/claims/measurement.lock").exists():
        raise RuntimeError("P08 route export requires development barrier")
    for relative in GENERATED:
        source = WEB / relative
        target = ROOT / "web" / relative
        if not source.is_file() or source.is_symlink():
            raise RuntimeError("P08 generated route is missing")
        shutil.copyfile(source, target)
    print(json.dumps({"status": "ROOT_GENERATED_ROUTES_EXPORTED", "files": list(GENERATED)}))


def unit(report: Path | None = None) -> None:
    sync_sources()
    destination = PROJECT / "tests/ui/pqc/unit"
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copytree(ROOT / "tests/ui/pqc/unit", destination, dirs_exist_ok=True)
    # Resolve the original locked frontend dependencies from the project-shaped
    # test tree; this is an internal link, with no install or dependency change.
    dependencies = PROJECT / "node_modules"
    expected = WEB / "node_modules"
    if dependencies.is_symlink():
        if dependencies.resolve() != expected.resolve():
            raise RuntimeError("P08 test dependencies escaped the private frontend")
    elif dependencies.exists():
        raise RuntimeError("P08 project dependency entry already exists")
    else:
        dependencies.symlink_to(expected, target_is_directory=True)
    argv = [str(TOOLS / "pnpm"), "exec", "vitest", "run", "--config", str(destination / "vitest.config.ts")]
    if report is not None:
        if report.resolve() != report or not report.is_relative_to(ROOT / ".plan/evidence/raw/P08"):
            raise RuntimeError("P08 unit report escaped registered evidence")
        argv += ["--reporter=json", "--outputFile", str(report)]
    call(argv, timeout=180)


def install_status() -> None:
    from tests.runs.fixtures import safe_proc_identity

    rows = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            cmd = (proc / "cmdline").read_bytes()
            if not (b"playwright" in cmd or str(WEB / ".pqc-tooling/frontend.mjs").encode() in cmd) or (proc / "cwd").resolve() != WEB:
                continue
            value = safe_proc_identity(int(proc.name))
            if value and value["uid"] == os.getuid():
                fields = (proc / "stat").read_text().split(") ", 1)[1].split()
                rows.append(
                    dict(
                        value,
                        state=fields[0],
                        parent_pid=int(fields[1]),
                        command_arguments=[part.decode(errors="replace") for part in cmd.split(b"\x00") if part],
                        wait_channel=(proc / "wchan").read_text().strip(),
                    )
                )
        except (OSError, ValueError):
            continue
    files = [{"relative": p.relative_to(STAGE / "browsers").as_posix(), "size": p.stat().st_size} for p in (STAGE / "browsers").glob("*/*") if p.is_file() and not p.is_symlink()]
    value = {"metadata_only": True, "owned_cwd": str(WEB), "processes": rows, "browser_files": files}
    log = STAGE / "frontend.log"
    if log.exists():
        value["frontend_startup_log"] = log.read_text(errors="replace")[-12000:]
    (ROOT / ".plan/reviews/P08-owned-leftover-process-diagnostic.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))


def framework_diagnostic() -> None:
    import re

    from tests.runs.fixtures import safe_proc_identity

    logs = DATA / "framework/logs"
    values = []
    for path in sorted(logs.glob("*backend*.log")):
        raw = path.read_text(errors="replace")[-64000:]
        frames = re.findall(r'File "([^"]+)", line ([0-9]+)', raw)
        exceptions = re.findall(r"(?m)^([A-Za-z_.]*(?:Error|Exception)):", raw)
        values.append({
            "file": path.name,
            "size": path.stat().st_size,
            "last_frames": frames[-12:],
            "exception_types": exceptions[-8:],
            "missing_modules": re.findall(r"No module named '([A-Za-z0-9_.]+)'", raw)[-5:],
        })
    metadata = DATA / "framework/data/backend.pid.meta"
    process = None
    if metadata.exists():
        saved = metadata.read_text().splitlines()
        if len(saved) != 5 or not saved[0].isdecimal():
            raise RuntimeError("Baseline process metadata shape differs")
        pid = int(saved[0])
        proc = Path("/proc") / str(pid)
        process = {
            "saved_pid": pid,
            "saved_start": saved[1],
            "saved_executable": saved[2],
            "saved_command_sha256": hashlib.sha256(saved[3].encode()).hexdigest(),
            "saved_cwd": saved[4],
            "live_identity": safe_proc_identity(pid),
        }
        if proc.exists():
            parts = (proc / "stat").read_text().split(") ", 1)[1].split()
            process.update(state=parts[0], pgid=int(parts[2]), start_time=parts[19], current_command_sha256=hashlib.sha256((proc / "cmdline").read_bytes()).hexdigest())
    value = {"metadata_only": True, "private_backend_diagnostics": values, "baseline_process": process}
    (ROOT / ".plan/reviews/P01-failed-restart-runtime-diagnostic.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))


def cleanup_frontend_start_failure() -> None:
    from native.core.process_control import _live_group
    from tests.runs.fixtures import safe_proc_identity

    value = json.loads((ROOT / ".plan/reviews/P08-owned-leftover-process-diagnostic.json").read_text())
    expected_argv = [str(NODE), str(WEB / ".pqc-tooling/frontend.mjs")]
    candidates = [row for row in value["processes"] if row["command_arguments"] == expected_argv]
    if len(candidates) != 1:
        raise RuntimeError("P08 failed-start cleanup requires exactly the recorded owned Vite process")
    row = candidates[0]
    identity = {key: row[key] for key in ("pid", "pgid", "start_time", "uid", "command_sha256")}
    pid = row["pid"]
    if identity["pgid"] != pid or identity["uid"] != os.getuid() or safe_proc_identity(pid) != identity:
        raise RuntimeError("P08 failed-start cleanup exact identity refused")
    proc = Path("/proc") / str(pid)
    if (proc / "exe").resolve() != NODE.resolve() or (proc / "cwd").resolve() != WEB or safe_proc_identity(pid) != identity:
        raise RuntimeError("P08 failed-start cleanup executable/cwd identity refused")
    os.killpg(pid, signal.SIGTERM)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and _live_group(pid):
        time.sleep(0.1)
    if _live_group(pid):
        raise RuntimeError("P08 owned failed-start group did not exit gracefully")
    result = {"status": "EXACT_OWNED_FAILED_START_GROUP_STOPPED", "identity": identity, "group_live": False}
    (ROOT / ".plan/reviews/P08-owned-failed-start-cleanup.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "prepare",
            "sync",
            "unit",
            "smoke",
            "framework-diagnostic",
            "typecheck",
            "build",
            "tool-inspect",
            "export-routes",
            "generate-routes",
            "browser-install",
            "browser-curl-install",
            "browser-diagnose",
            "browser-library",
            "seed-actor",
            "seed-reconcile",
            "actor-cleanup",
            "install-status",
            "cleanup-failed-start",
        ),
    )
    args = parser.parse_args()
    os.umask(0o077)
    preflight()
    if args.action == "prepare":
        prepare()
    elif args.action == "sync":
        sync_sources()
        print(json.dumps({"status": "PRIVATE_SOURCE_COPY_UPDATED"}))
    elif args.action == "unit":
        unit()
    elif args.action == "smoke":
        from tests.ui.pqc.browser_runtime import smoke

        smoke()
    elif args.action == "tool-inspect":
        inspect_tools()
    elif args.action == "export-routes":
        export_routes()
    elif args.action == "browser-install":
        private_directory(STAGE / "browsers")
        call([str(TOOLS / "pnpm"), "exec", "playwright", "install", "--only-shell", "chromium"])
        inspect_tools()
    elif args.action in ("seed-actor", "actor-cleanup", "seed-reconcile"):
        from tests.ui.pqc.actor import main as actor_main

        actor_main(args.action)
    elif args.action == "install-status":
        install_status()
    elif args.action == "framework-diagnostic":
        framework_diagnostic()
    elif args.action == "generate-routes":
        from tests.ui.pqc.frontend import generate_routes

        generate_routes()
    elif args.action == "cleanup-failed-start":
        cleanup_frontend_start_failure()
    elif args.action == "browser-curl-install":
        from tests.ui.pqc.browser_install import main as install_browser

        install_browser()
    elif args.action == "browser-diagnose":
        from tests.ui.pqc.browser_install import diagnose_extracted

        diagnose_extracted()
    elif args.action == "browser-library":
        from tests.ui.pqc.browser_library import main as library_main

        library_main()
    else:
        call([str(TOOLS / "just"), args.action, "frontend"], cwd=PROJECT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
