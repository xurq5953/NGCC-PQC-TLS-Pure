"""Fixed same-parent lifecycle for the isolated, real P08 registry service."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from native.core.process_control import stop_group
from tests.runs.fixtures import safe_proc_identity


@contextmanager
def service(bank):
    report = bank.APPLICATION / "p08-g03-capability-lifecycle.json"
    if report.exists() or report.is_symlink():
        raise RuntimeError("P08 capability fixture needs exact prior lifecycle cleanup")
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 21999))
    argv = [str(bank.FRAMEWORK / "venv/bin/python"), "-B", "-m", "granian", "--interface", "asgi", "--host", "127.0.0.1", "--port", "21999", "--workers", "1", "tests.ui.pqc.capability_fixture:app"]
    env = dict(os.environ, P08_G03_APP_ROOT=str(bank.APPLICATION), P08_G03_REPORT_PATH=str(report))
    log = bank.APPLICATION / "p08-g03-capability.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "ab") as output:
        process = subprocess.Popen(argv, cwd=bank.APPLICATION, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True, umask=0o077)
    expected = hashlib.sha256(b"\0".join(os.fsencode(v) for v in argv) + b"\0").hexdigest()
    identity = None
    try:
        deadline = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + 45
        while time.clock_gettime(time.CLOCK_MONOTONIC_RAW) < deadline:
            actual = safe_proc_identity(process.pid)
            if actual and actual["pgid"] == process.pid and actual["uid"] == os.getuid() and actual["command_sha256"] == expected:
                if safe_proc_identity(process.pid) == actual:
                    identity = actual
            if process.poll() is not None:
                raise RuntimeError("P08 isolated capability service exited before readiness")
            if identity and report.exists():
                try:
                    state = json.loads(bank.read(report))
                except json.JSONDecodeError:
                    time.sleep(0.05)
                    continue
                if state.get("status") == "READY":
                    try:
                        with socket.create_connection(("127.0.0.1", 21999), timeout=1):
                            break
                    except (ConnectionRefusedError, TimeoutError):
                        pass  # The ASGI startup hook precedes the actual listen.
                if state.get("status") == "ERROR":
                    raise RuntimeError("P08 isolated registry startup failed: " + str(state.get("error_type")))
            time.sleep(0.05)
        else:
            raise RuntimeError("P08 isolated capability service readiness exceeded its limit")
        yield report, identity
    finally:
        current = safe_proc_identity(process.pid)
        if current is not None and identity is not None and current != identity:
            raise RuntimeError("P08 capability service cleanup identity changed")
        stop_group(process, kind="p08-capability")
        if report.exists():
            state = json.loads(bank.read(report))
            isolated_value = state.get("isolated_build_root")
            if isinstance(isolated_value, str):
                from tests.native.expansion.gates import CACHE_ROOT

                isolated = Path(isolated_value)
                if isolated.is_symlink() or isolated.resolve() != isolated or isolated.parent != CACHE_ROOT or not isolated.name.startswith("p04-isolated-build-"):
                    raise RuntimeError("P08 isolated registry cleanup path refused")
                if isolated.exists():
                    info = isolated.stat(follow_symlinks=False)
                    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                        raise RuntimeError("P08 isolated registry cleanup ownership refused")
                    shutil.rmtree(isolated)
            report.unlink()
