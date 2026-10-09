"""Four public lifecycle operations for the fixed main experiment."""

from __future__ import annotations

import argparse
import fcntl
import http.client
import json
import os
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from profiles.tls import gateway

from . import assets, manager
from . import lifecycle as life

URL = "http://127.0.0.1:19528"


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


@contextmanager
def _command_lock() -> Iterator[None]:
    manager._private_control()
    path = manager.CONTROL / "operator-command.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("Experiment command lock is not an owned private file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another experiment command is running; wait for it to finish") from error
        yield
    finally:
        os.close(descriptor)


def _just(justfile: str, action: str) -> None:
    log = manager.CONTROL / "operator.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "ab") as output:
        info = os.fstat(output.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("Experiment operation log is not an owned private file")
        output.write(f"\n[experiment] {justfile} {action}\n".encode())
        output.flush()
        result = subprocess.run(
            [str(gateway.ROOT / ".runtime/tools/just"), "--justfile", justfile, action],
            cwd=gateway.ROOT,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(f"{action} failed (exit {result.returncode}); inspect {log}")


def _owner_present() -> bool:
    if _exists(manager.MARKER):
        return True
    paths = [
        manager.SOCKET,
        gateway.RUNTIME / "application-p10-main/process.json",
        gateway.RUNTIME / "p10-main/services/static-ui/nginx.pid",
        gateway.RUNTIME / "runs-p10-main/active-worker.json",
        gateway.RUNTIME / "runs-p10-clean/active-worker.json",
    ]
    paths += [gateway.RUNTIME / f"p10-main/services/{role}.owner.json" for role in ("api", "serial-worker", "static-ui")]
    if any(_exists(path) for path in paths):
        raise RuntimeError("Main service records remain without a manager marker; ownership inspection is required")
    if _exists(manager.CONTROL / "namespace-demo.active.json"):
        raise RuntimeError("An isolated acceptance namespace is active; finish its owned lifecycle first")
    return False


def _recover_if_dead() -> None:
    if not _owner_present():
        return
    # This preliminary read grants no recovery authority. The recovery module
    # validates the full schema, provenance and every resource under its locks.
    record = json.loads(life._private_file(manager.MARKER, maximum=65536))
    if not isinstance(record, dict) or not isinstance(record.get("owner_identity"), dict):
        raise RuntimeError("Invalid manager marker schema; ownership inspection is required")
    pid = record["owner_identity"].get("pid")
    if type(pid) is not int or pid <= 1:
        raise RuntimeError("Invalid manager identity; manual ownership inspection is required")
    if not Path(f"/proc/{pid}").exists():
        from .recovery import recover_stale_main

        result = recover_stale_main()
        if result.get("status") == "BLOCKED":
            raise RuntimeError("Stale owner recovery blocked: " + result.get("reason", "ownership could not be established"))
        if result.get("status") != "EXACT_DEAD_OWNER_RECORDS_RETAINED":
            if result.get("status") == "unchanged":
                return
            raise RuntimeError("Stale owner recovery returned an unrecognized outcome")
        print("已归档经核验的失效运行记录：" + json.dumps(result, ensure_ascii=False), flush=True)
    else:
        owner = manager._read_manager_owner()
        if owner["profile_id"] != "main":
            raise RuntimeError("The clean acceptance profile is active; refusing to replace it")


def _config() -> life.InstanceConfig:
    manifest = assets._read_manifest()
    lock = json.loads((gateway.ROOT / ".plan/environment.lock.json").read_bytes())
    nginx = gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx"
    return life.InstanceConfig(
        repo_root=gateway.ROOT,
        data_root=gateway.RUNTIME.parent,
        runtime_root=gateway.RUNTIME,
        profile="main",
        instance_root=gateway.RUNTIME / "p10-main",
        dist_sha256=manifest["dist_sha256"],
        iconify_collections=assets.ICONS,
        nginx_binary=nginx,
        nginx_sha256=lock["native_artifact_sha256"][str(nginx)],
        python_binary=gateway.RUNTIME.parent / "framework/venv/bin/python",
    )


def _http_health() -> None:
    for port, path in ((20999, "/health"), (19528, "/login")):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            content = response.read(256 * 1024 + 1)
            if response.status != 200 or len(content) > 256 * 1024:
                raise RuntimeError(f"HTTP readiness failed at {port}{path}")
            if (port == 20999 and json.loads(content) != {"status": "ok"}) or (port == 19528 and b'id="app"' not in content):
                raise RuntimeError(f"Unexpected readiness response at {port}{path}")
        finally:
            connection.close()


def _redis_ready() -> None:
    from redis import Redis
    from redis.exceptions import RedisError

    raw = life._private_file(gateway.RUNTIME.parent / "framework/project/.env", maximum=65536).decode()
    values = [line.split("=", 1)[1] for line in raw.splitlines() if line.startswith("REDIS_URL=")]
    if len(values) != 1:
        raise RuntimeError("The private framework Redis configuration is missing or ambiguous")
    parsed = urlsplit(values[0])
    if parsed.scheme != "redis" or parsed.hostname != "127.0.0.1" or parsed.port != 16379 or not parsed.password or parsed.path != "/0":
        raise RuntimeError("Redis configuration differs from the fixed local dependency")
    client = Redis.from_url(values[0], socket_connect_timeout=3, socket_timeout=3)
    try:
        if not client.ping():
            raise RuntimeError("Redis dependency did not confirm readiness")
    except RedisError:
        raise RuntimeError("Redis dependency is unavailable; run experiment.sh start to restore it") from None
    finally:
        client.close()


def status() -> dict:
    if not _owner_present():
        return {"status": "stopped", "profile": "main", "url": URL}
    owner = manager._read_manager_owner()
    if owner["profile_id"] != "main":
        raise RuntimeError("The clean acceptance profile is active")
    state = manager.request("status")
    if state.get("status") != "running" or state.get("api") != "running" or state.get("tls") != "running":
        raise RuntimeError("Manager reports a partial or recovery lifecycle; inspect its private log")
    config = _config()
    api = manager.Api().status(config)
    tls = life.require_owned_tls_ports(manager.Gateway(), config)
    services = {"api": api["identity"]["pid"], "tls": tls["identity"]["pid"]}
    for role in ("serial-worker", "static-ui"):
        services[role] = life._verify_owned(config, role)[1].pid
    _redis_ready()
    _http_health()
    return {"status": "running", "profile": "main", "url": URL, "redis": "ready", "services": services}


def start() -> dict:
    _recover_if_dead()
    print("检查并启动 Redis 依赖……", flush=True)
    _just("scripts/bootstrap/framework/Justfile", "redis-start")
    if _owner_present():
        return status()
    if not _exists(assets.ASSETS):
        print("首次准备静态界面……", flush=True)
        _just("deploy/phase1/Justfile", "prepare-assets")
    completion = gateway.RUNTIME / "application-p10-main/p10-provisioned.json"
    if not _exists(completion):
        print("首次初始化独立实验实例……", flush=True)
        _just("deploy/phase1/Justfile", "provision-main")
    print("启动实验服务……", flush=True)
    manager.start("main")
    return status()


def stop() -> dict:
    _recover_if_dead()
    if not _owner_present():
        return {"status": "stopped", "profile": "main", "url": URL}
    print("安全停止实验，等待活动任务明确结束……", flush=True)
    result = manager.request("stop-demo")
    if result.get("status") != "stopped":
        reason = result.get("reason") or result.get("error_type") or "manager did not confirm stopped"
        raise RuntimeError(f"Safe stop is blocked: {reason}; service ownership and data have been retained")
    if _owner_present():
        raise RuntimeError("Manager stopped but owned service records remain")
    return {"status": "stopped", "profile": "main", "url": URL}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "restart", "stop", "status"))
    args = parser.parse_args()
    try:
        with _command_lock():
            if args.action == "restart":
                stop()
                result = start()
            else:
                result = {"start": start, "stop": stop, "status": status}[args.action]()
        print(json.dumps(result, ensure_ascii=False))
        if result["status"] == "running":
            print(f"实验入口：{URL}/login")
            print(f"本机账号文件：{gateway.RUNTIME}/application-p10-main/actor.json")
        else:
            print("实验已停止；数据和共享 Redis 保留。")
        return 0
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"BLOCKED: {error}")
        print("请查看 docs/phase1/USAGE.md 与私有 p10-control/operator.log、manager-main.log。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
