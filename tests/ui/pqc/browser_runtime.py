"""Same-parent private browser launch; output contains no authentication bytes."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import uuid
from pathlib import Path

from native.core.process_control import stop_group
from tests.ui.pqc.frontend import running_frontend
from tests.ui.pqc.runtime import NODE, ROOT, STAGE, WEB, environment, private_directory, sync_sources
from tests.experiments.browser_network import isolated_frontend_network


def observe(gate: str, output: Path, *, seed: int = 0x5080001) -> dict:
    if gate not in ("fixed", "P08-G01", "P08-G02", "P08-G03", "P08-G05", "P08-G06"):
        raise RuntimeError("P08 fixed browser case required")
    if output.resolve() != output or not output.is_relative_to(ROOT / ".plan"):
        raise RuntimeError("P08 browser observation output escaped Plan evidence")
    # Every browser case must exercise this invocation's repository sources,
    # including targeted cases that do not pass through the unit/build gates.
    sync_sources()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    tools = WEB / ".pqc-tooling/browser"
    if tools.exists():
        info = tools.stat(follow_symlinks=False)
        if tools.is_symlink() or tools.resolve() != tools or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError("P08 private browser tooling ownership refused")
        os.chmod(tools, 0o700)
    private_directory(tools)
    shutil.copyfile(ROOT / "tests/ui/pqc/browser/driver.mjs", tools / "driver.mjs")
    shutil.copyfile(ROOT / "tests/experiments/experiment-flow.mjs", tools / "experiment-flow.mjs")
    shutil.copyfile(ROOT / "web/src/service/pqc/generated/boundary.ts", tools / "boundary.ts")
    env = environment()
    from tests.ui.pqc.browser_fonts import font_config

    env["PQFIN_P08_FONT_CONFIG"] = font_config()
    env.update(PQFIN_P08_GATE=gate, PQFIN_P08_OUTPUT=str(output), PQFIN_P08_CREDENTIALS=str(STAGE / "actor.json"), PQFIN_P08_SEED=str(seed))
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    with running_frontend(capability_fixture=gate == "P08-G03") as identity, isolated_frontend_network() as prefix:
        process = subprocess.Popen(
            [*prefix, str(NODE), str(tools / "driver.mjs")], cwd=WEB, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, umask=0o077
        )
        try:
            stdout, stderr = process.communicate(timeout=1800 if gate == "P08-G05" else 1200)
        finally:
            if process.poll() is None:
                stop_group(process, kind="p08-browser-driver")
        returncode = process.returncode
        if not (output / "browser-observation.json").exists():
            # Retain bounded diagnostics before frontend cleanup can raise.
            # The driver exports safe observations only; redact credentials
            # defensively if Node fails before writing its normal report.
            credentials = json.loads((STAGE / "actor.json").read_text())
            diagnostics = {}
            for name, raw in (("stdout", stdout), ("stderr", stderr)):
                value = raw[-32768:].decode("utf-8", errors="replace")
                for key in ("user_name", "password", "token"):
                    secret = credentials.get(key)
                    if isinstance(secret, str) and secret:
                        value = value.replace(secret, "[REDACTED]")
                value = re.sub(r"Bearer\s+[^\s,;]+", "Bearer [REDACTED]", value, flags=re.I)
                value = re.sub(r"[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{32,}\.[A-Za-z0-9_-]{16,}", "[REDACTED_JWT]", value)
                diagnostics[name] = value
            (output / "driver-failure-diagnostic.json").write_text(json.dumps({"exit_code": returncode, **diagnostics}, indent=2) + "\n")
            raise RuntimeError("P08 browser exited without an observation; bounded sanitized driver diagnostics retained")
    value = json.loads((output / "browser-observation.json").read_text())
    value["frontend_identity"] = identity
    value["network_transport"] = dict(browser_loopback_namespace=True, private_unix_bridge=True, target="127.0.0.1:20527", traffic_modified=False, native_tls_namespace_changed=False)
    value["driver_exit_code"] = returncode
    (output / "browser-observation.json").write_text(json.dumps(value, indent=2) + "\n")
    if returncode or value.get("status") != "OBSERVED":
        raise RuntimeError("P08 browser observation failed; read its sanitized report: " + str(output))
    return value


def smoke() -> None:
    os.umask(0o077)
    output = ROOT / ".plan/reviews" / ("P08-browser-smoke-" + uuid.uuid4().hex)
    value = observe("fixed", output)
    print(json.dumps({"status": value["status"], "report": str(output), "assertions": len(value["assertions"]), "screenshots": value["screenshots"]}))
