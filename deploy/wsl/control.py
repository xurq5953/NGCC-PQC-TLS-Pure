"""Own the pure WSL supervisor and its private service ports."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from deploy.portable import runtime
from deploy.wsl.frontend import publish_frontend, stage_frontend
from native.platform_support import PROJECT_ID, ROOT, WSL_BINDING, WSL_DATA, WSL_REPO_ALIAS, environment_lock, is_pure_wsl
from tools.transport.process import identity

OWNER = WSL_DATA / "supervisor.json"
WEB = f"http://127.0.0.1:{runtime.WEB_PORT}/pqc/benchmark"


def validate_binding() -> None:
    if not is_pure_wsl():
        raise RuntimeError("This launcher requires a prepared pure WSL instance")
    binding = json.loads(WSL_BINDING.read_text())
    lock = json.loads(environment_lock().read_text())
    expected = {
        "instance": "pure-wsl",
        "project_id": PROJECT_ID,
        "runtime_kind": "wsl",
        "wsl_distro": "Ubuntu-24.04",
        "runtime_repo_root": str(ROOT),
        "runtime_data_root": str(WSL_DATA),
    }
    if any(binding.get(key) != value or lock.get(key) != value for key, value in expected.items()):
        raise RuntimeError("The pure WSL binding or lock belongs to another instance")
    if Path(sys.prefix) != Path(binding["python_environment"]):
        raise RuntimeError("Python environment differs from the prepared WSL binding")
    runtime.private_directory(WSL_DATA)
    if "runtime_relocation" in lock and (not WSL_REPO_ALIAS.is_symlink() or WSL_REPO_ALIAS.resolve() != ROOT):
        raise RuntimeError("Pure WSL runtime path alias points outside this checkout")


def owner() -> dict | None:
    if not OWNER.exists():
        return None
    recorded = json.loads(runtime.read_private(OWNER))
    if identity(recorded["pid"]) != recorded:
        return None
    if recorded["uid"] != os.getuid() or recorded["pid"] != recorded["pgid"]:
        raise RuntimeError("The recorded supervisor is outside the pure WSL session")
    return recorded


def ready() -> bool:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(WEB, timeout=1) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def prepare_network() -> None:
    from benchmark.network import prepare_runtime

    try:
        facts = prepare_runtime()
    except (OSError, ValueError) as error:
        raise RuntimeError(f"WSL 网络助手初始化失败，请检查 docs/wsl-native.md 中的助手安装和内核模块。{error}") from error
    if facts.get("helper_version") != "network-lab-3":
        raise RuntimeError("WSL 网络助手需要 network-lab-3，请按 docs/wsl-native.md 更新助手。")


def start() -> None:
    if owner() is not None:
        if not ready():
            raise RuntimeError("The pure supervisor is running but the workbench is unavailable. See supervisor.log.")
        return
    if not (runtime.WEB_ROOT / "index.html").is_file():
        raise RuntimeError("The native WSL frontend has not been built")
    for port in (runtime.WEB_PORT, runtime.API_PORT, runtime.REDIS_PORT):
        with socket.socket() as probe:
            # Closed service connections can remain in TIME_WAIT after shutdown.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError as error:
                raise RuntimeError(f"Pure WSL port {port} is already in use") from error
    OWNER.unlink(missing_ok=True)
    with (WSL_DATA / "supervisor.log").open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "deploy.wsl.control", "serve"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Pure WSL startup failed. See {WSL_DATA / 'supervisor.log'}")
        recorded = owner()
        if recorded and recorded["pid"] == process.pid and ready():
            return
        time.sleep(0.25)
    process.terminate()
    raise RuntimeError(f"Pure WSL startup timed out. See {WSL_DATA / 'supervisor.log'}")


def stop() -> None:
    recorded = owner()
    if recorded is None:
        OWNER.unlink(missing_ok=True)
        return
    try:
        os.kill(recorded["pid"], signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if identity(recorded["pid"]) != recorded:
            OWNER.unlink(missing_ok=True)
            return
        time.sleep(0.25)
    raise RuntimeError("The pure WSL supervisor is still stopping. See supervisor.log.")


def serve() -> None:
    recorded = identity(os.getpid())
    if recorded is None or recorded["pgid"] != recorded["pid"]:
        raise RuntimeError("The supervisor must start in its own session")
    runtime.write_once(OWNER, json.dumps(recorded) + "\n")
    runtime.serve()


def operate(action: str) -> None:
    if action == "stop":
        stop()
    elif action in {"start", "restart"}:
        prepare_network()
        if action == "start" and owner() is not None:
            start()
        else:
            with stage_frontend() as dist:
                if action == "restart":
                    stop()
                if dist is not None:
                    publish_frontend(dist)
                start()


def print_status() -> None:
    alive = owner() is not None
    running = alive and ready()
    status = "运行中" if running else "无法访问" if alive else "已停止"
    print("NGCC · PQC 实验工作台")
    print(f"  运行状态  {status}")
    if running:
        print(f"  访问地址  {WEB}")
    print(f"  数据目录  {WSL_DATA}")
    print(f"  运行日志  {WSL_DATA / 'supervisor.log'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "restart", "stop", "status", "serve"))
    action = parser.parse_args().action
    os.umask(0o077)
    validate_binding()
    if action == "serve":
        serve()
        return
    with (WSL_DATA / "control.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            operate(action)
            print_status()
        except RuntimeError as error:
            parser.exit(1, f"操作失败  {error}\n")


if __name__ == "__main__":
    main()
