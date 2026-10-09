"""Same-parent ownership of a private Vite session, with bounded cleanup."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from urllib.request import ProxyHandler, build_opener

from native.core.process_control import stop_group
from tests.runs.fixtures import safe_proc_identity
from tests.ui.pqc.runtime import NODE, ROOT, STAGE, WEB, environment, preflight, private_directory


@contextmanager
def running_frontend(*, capability_fixture: bool = False):
    preflight()
    tools = WEB / ".pqc-tooling"
    private_directory(tools)
    script = tools / "frontend.mjs"
    script.write_bytes((ROOT / "tests/ui/pqc/frontend.mjs").read_bytes())
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 20527))
    log = STAGE / "frontend.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "ab") as stream:
        env = environment()
        if capability_fixture:
            env["VITE_SERVICE_BASE_URL"] = "http://127.0.0.1:21999/api/v1"
        process = subprocess.Popen([str(NODE), str(script)], cwd=WEB, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, umask=0o077)
    argv_sha = hashlib.sha256((str(NODE) + "\0" + str(script) + "\0").encode()).hexdigest()
    identity = None
    registration_deadline = time.monotonic() + 5
    while time.monotonic() < registration_deadline:
        candidate = safe_proc_identity(process.pid)
        if candidate and candidate["pgid"] == process.pid and candidate["uid"] == os.getuid() and candidate["command_sha256"] == argv_sha:
            time.sleep(0.01)
            if safe_proc_identity(process.pid) == candidate:
                identity = candidate
                break
        time.sleep(0.01)
    try:
        if not identity:
            raise RuntimeError("P08 frontend session ownership unavailable")
        if (ROOT / ".plan/claims/measurement.lock").exists():
            # Formal browser gates own this measurement lock; preparation does not.
            claim = json.loads((ROOT / ".plan/claims/measurement.lock/owner.json").read_text())
            if claim["plan_id"] != "P08":
                raise RuntimeError("P08 frontend cannot overlap another Plan measurement")
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 90
        ready = False
        while time.monotonic() < deadline:
            if safe_proc_identity(process.pid) != identity:
                raise RuntimeError("P08 frontend process identity changed before readiness")
            try:
                with opener.open("http://127.0.0.1:20527/login", timeout=2) as reply:
                    ready = reply.status == 200 and b'id="app"' in reply.read(1024 * 1024)
                if ready:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        if not ready:
            raise RuntimeError("P08 frontend readiness deadline exceeded")
        yield identity
    finally:
        current = safe_proc_identity(process.pid)
        if current is not None and current != identity:
            raise RuntimeError("P08 frontend cleanup identity mismatch")
        stop_group(process, kind="p08-vite")


def generate_routes() -> None:
    with running_frontend() as identity:
        deadline = time.monotonic() + 30
        generated = ("src/router/elegant/imports.ts", "src/router/elegant/routes.ts", "src/typings/elegant-router.d.ts")
        while time.monotonic() < deadline:
            if all(all(key in (WEB / relative).read_text() for key in ("pqc_payment_workbench", "pqc_dashboard_cockpit")) for relative in generated):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("P08 original route generator did not discover both canonical page entries")
        value = {"status": "PRIVATE_ROUTER_PLUGIN_EXECUTED", "identity": identity, "formal_pass": False, "origin": "http://127.0.0.1:20527"}
    print(json.dumps(value))
