"""Byte-preserving local browser transport isolated from host route churn."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from native.core.process_control import stop_group

ROOT = Path(__file__).resolve().parents[2]


async def relay(reader, writer, upstream_reader, upstream_writer):
    async def copy(source, destination):
        try:
            while data := await source.read(65536):
                destination.write(data)
                await destination.drain()
        finally:
            destination.close()

    await asyncio.gather(copy(reader, upstream_writer), copy(upstream_reader, writer), return_exceptions=True)


async def host(path: str):
    async def handle(reader, writer):
        peer = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        if struct.unpack("3i", peer)[1] != os.getuid():
            writer.close()
            return
        try:
            upstream = await asyncio.open_connection("127.0.0.1", 20527)
            await relay(reader, writer, *upstream)
        except OSError:
            writer.close()

    server = await asyncio.start_unix_server(handle, path)
    os.chmod(path, 0o600)
    async with server:
        await server.serve_forever()


async def inside(path: str, argv: list[str]) -> int:
    subprocess.run(["/usr/sbin/ip", "link", "set", "lo", "up"], check=True)

    async def handle(reader, writer):
        try:
            upstream = await asyncio.open_unix_connection(path)
            await relay(reader, writer, *upstream)
        except OSError:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 20527)
    async with server:
        process = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL)
        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(number, lambda: process.terminate() if process.returncode is None else None)
        return await process.wait()


@contextlib.contextmanager
def isolated_frontend_network():
    directory = Path(tempfile.mkdtemp(prefix="ngcc-browser-", dir="/tmp"))
    endpoint = directory / "frontend.sock"
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "tests.experiments.browser_network", "host", str(endpoint)],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        umask=0o077,
    )
    try:
        deadline = time.monotonic() + 10
        while not endpoint.exists():
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Private browser bridge did not become ready")
            time.sleep(0.05)
        info = endpoint.stat(follow_symlinks=False)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("Private browser bridge ownership differs")
        yield ["/usr/bin/unshare", "--user", "--map-root-user", "--net", "--", sys.executable, "-B", "-m", "tests.experiments.browser_network", "inside", str(endpoint)]
    finally:
        stop_group(process, kind="owned-browser-unix-bridge")
        if endpoint.exists():
            endpoint.unlink()
        directory.rmdir()


if __name__ == "__main__":
    if sys.argv[1] == "host":
        asyncio.run(host(sys.argv[2]))
    elif sys.argv[1] == "inside":
        raise SystemExit(asyncio.run(inside(sys.argv[2], sys.argv[3:])))
    else:
        raise ValueError("Unknown browser network action")
