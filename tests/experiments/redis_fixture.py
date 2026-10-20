"""New isolated test Redis; never restarts or mutates the bound service."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

from tests.business.pqc import fixtures


@asynccontextmanager
async def isolated_redis():
    from app.core.config import APP_SETTINGS

    lock = json.loads((fixtures.ROOT / ".plan/environment.lock.json").read_text())
    binaries = [(Path(path), digest) for path, digest in lock["installed_tool_sha256"].items() if path.endswith("/bin/redis-server")]
    if len(binaries) != 1 or hashlib.sha256(binaries[0][0].read_bytes()).hexdigest() != binaries[0][1]:
        raise RuntimeError("Isolated Redis requires the exact P01-locked binary")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    secret = secrets.token_urlsafe(32)
    config = fixtures.TEST_ROOT / "redis.conf"
    config.write_text(f'bind 127.0.0.1\nport {port}\nprotected-mode yes\ndaemonize no\nsave ""\nappendonly no\nrequirepass {secret}\ndir {fixtures.TEST_ROOT}\n', encoding="utf-8")
    config.chmod(0o600)
    process = subprocess.Popen([str(binaries[0][0]), str(config)], cwd=fixtures.TEST_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    previous = APP_SETTINGS.REDIS_URL
    APP_SETTINGS.REDIS_URL = f"redis://:{secret}@127.0.0.1:{port}/15"
    from app import fastapi_app

    configurations = []
    for middleware in fastapi_app.user_middleware:
        config_object = middleware.kwargs.get("config")
        if config_object is not None and hasattr(config_object, "redis_url"):
            configurations.append((config_object, config_object.redis_url))
            config_object.redis_url = APP_SETTINGS.REDIS_URL
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Isolated Redis exited before readiness")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                await asyncio.sleep(0.05)
        else:
            raise RuntimeError("Isolated Redis readiness timed out")
        yield
    finally:
        APP_SETTINGS.REDIS_URL = previous
        for config_object, original in configurations:
            config_object.redis_url = original
        process.terminate()
        try:
            await asyncio.to_thread(process.wait, 10)
        except subprocess.TimeoutExpired:
            process.kill()
            await asyncio.to_thread(process.wait, 5)
