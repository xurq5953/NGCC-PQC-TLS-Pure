"""Finite isolated startup probe; no application, browser, or business rows."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from uuid import UUID, uuid4
from deploy.phase1 import lifecycle, namespace
from deploy.phase1.gates import _exception_diagnostic
from profiles.tls import gateway

ROOT = Path(__file__).resolve().parents[1]
if sys.argv[1:] == ["__child"]:
    attempt = Path(os.environ["P10_FIXED_REDIS_PROBE"])
    assert attempt.parent == namespace._control_root(gateway)
    assert attempt.name.startswith("redis-preflight-") and UUID(attempt.name.removeprefix("redis-preflight-")).hex == attempt.name.removeprefix("redis-preflight-")
    namespace._private_directory(attempt, parent=attempt.parent)
    subprocess.run([str(namespace.IP), "link", "set", "dev", "lo", "up"], check=True, capture_output=True, timeout=5)
    checks = namespace.Checks()
    result = {"status": "STARTUP_NOT_OBSERVED", "formal_p10_pass": False}
    try:
        process, identity, digest, authenticated = namespace._start_private_redis(attempt, gateway.ROOT, gateway.RUNTIME, checks)
        result.update(status="AUTHENTICATED_STARTUP_OBSERVED", identity=identity, authenticated=authenticated, binary_sha256=digest)
        namespace._stop_private_redis(process, identity, lifecycle, checks)
    except BaseException as error:
        result.update(status="STARTUP_FAILED", diagnostic=_exception_diagnostic(error, ROOT))
    finally:
        pidfile = attempt / "redis.pid"
        if pidfile.exists():
            pid = int(namespace._private_file(pidfile, maximum=16).strip())
            try:
                actual = namespace._identity_value(lifecycle, pid)
            except (FileNotFoundError, ProcessLookupError):
                actual = None
            if actual is not None:
                binary, _ = namespace._locked_redis_binary(ROOT, gateway.RUNTIME)
                assert actual["uid"] == 1000 and actual["pgid"] == actual["session"] == pid
                assert actual["executable"] == str(binary) and actual["cwd"] == str(attempt / "redis-data")
                assert actual["netns_inode"] == os.stat("/proc/self/ns/net").st_ino
                fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
                assert int(fields[1]) == os.getpid()
                fd = os.pidfd_open(pid)
                try:
                    assert namespace._identity_value(lifecycle, pid) == actual
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                    poller = select.poll()
                    poller.register(fd, select.POLLIN)
                    assert poller.poll(5000)
                finally:
                    os.close(fd)
                try:
                    os.waitpid(pid, 0)
                except ChildProcessError:
                    pass
        result["cleanup_complete"] = not namespace._listener_identities(lifecycle, (16379,))["16379"]
        result["assertions"] = checks.count
        namespace._write_report_once(attempt / "result.json", result)
        print(json.dumps(result), flush=True)
else:
    assert not sys.argv[1:]
    control = namespace._control_root(gateway)
    attempt = control / ("redis-preflight-" + uuid4().hex)
    attempt.mkdir(mode=0o700)
    checks = namespace.Checks()
    baseline = namespace._stable_baseline(lifecycle, checks)
    environment = {key: os.environ[key] for key in ("HOME", "PATH", "PYTHONPATH") if key in os.environ}
    environment.update(PYTHONDONTWRITEBYTECODE="1", P10_FIXED_REDIS_PROBE=str(attempt))
    child = subprocess.run([str(namespace.UNSHARE), "--keep-caps", "--user", "--map-current-user", "--net", "--", sys.executable, "-B", str(Path(__file__).resolve()), "__child"], cwd=ROOT, env=environment, capture_output=True, timeout=40, start_new_session=True, umask=0o077)
    assert child.returncode == 0 and not child.stderr and len(child.stdout) <= 8192
    value = json.loads(child.stdout)
    namespace._verify_baseline(lifecycle, baseline, checks)
    assert value["cleanup_complete"] is True
    print(json.dumps({"attempt": attempt.name, "observation": value, "original_five_services_preserved": True, "business_rows_or_browser_touched": False}))
