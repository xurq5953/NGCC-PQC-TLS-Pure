"""Per-connection public-key timings for the benchmark's private TLS processes."""

from __future__ import annotations

import re
from pathlib import Path

from native import toolchain as subprocess

OPERATIONS = ("keygen", "sign", "verify", "encaps", "decaps", "derive")
TRACE = re.compile(rb"^NGCC_STAGE1 ([0-9a-f]{64}) ([01])((?: [0-9]{1,18}){6})$", re.MULTILINE)


def complete_operations(operations: dict) -> bool:
    """A public-key handshake includes authentication and an exchange on both peers."""
    return {"keygen", "sign", "verify"} <= operations.keys() and ({"encaps", "decaps"} <= operations.keys() or "derive" in operations)


def build_trace(directory: Path, prefix: Path, *, hitls: bool) -> None:
    """Compile before measurement, against the same ABI as the selected transport."""
    sources = Path(__file__).with_name("stage_timing")
    include = prefix / "include"
    lib = prefix / "lib"
    flags = ["-I" + str(include / "hitls" / name) for name in ("tls", "crypto", "bsl", "pki")] + ["-lhitls_tls", "-lhitls_crypto"] if hitls else ["-I" + str(include), "-lssl", "-lcrypto"]
    subprocess.run(
        [
            "cc",
            "-std=gnu11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-shared",
            "-fPIC",
            str(sources / ("hitls.c" if hitls else "openssl.c")),
            "-L" + str(lib),
            "-Wl,-rpath," + str(lib),
            "-Wl,-z,defs",
            "-Wl,--no-as-needed",
            *flags,
            "-ldl",
            "-o",
            str(directory / "stage-timing.so"),
        ],
        check=True,
        timeout=30,
    )


def connection_operations(client: bytes, server: bytes) -> dict[str, str] | None:
    """A fresh client and server may each enter the same handshake several times."""
    local = list(TRACE.finditer(client))
    identities = {row[1] for row in local}
    if len(identities) != 1:
        return None
    peer = [row for row in TRACE.finditer(server) if row[1] in identities]
    if not all(any(row[2] == b"1" for row in rows) for rows in (local, peer)):
        return None
    timings = [list(map(int, row[3].split())) for row in (*local, *peer)]
    totals = dict(zip(OPERATIONS, map(sum, zip(*timings, strict=True)), strict=True))
    observed = {key: str(value) for key, value in totals.items() if value}
    return observed if complete_operations(observed) else None


def read_operations(client: bytes, server_log: Path) -> dict[str, str] | None:
    if b"NGCC_STAGE1 " not in client:
        return None
    # The server completes TLS before serving the confirmed HTTP response.
    with server_log.open("rb") as source:
        source.seek(max(0, source.seek(0, 2) - 65536))
        return connection_operations(client, source.read(65536))
