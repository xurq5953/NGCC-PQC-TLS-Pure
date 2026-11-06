"""Link the socket adapter only to the installed openHiTLS TLS/PKI libraries."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from native.tls_reference.build import build_lock, digest

from .socket_api import LIB, ROOT, RUNTIME


def build() -> dict:
    prefix = LIB.parent
    source = Path(__file__).with_name("socket.c")
    path = LIB / "libngcc_hitls_socket.so"
    build_report = RUNTIME / "build-report.json"
    includes = prefix / "include/hitls"
    with build_lock(RUNTIME):
        command = [
            "cc",
            "-std=c11",
            "-O2",
            "-fPIC",
            "-shared",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wl,-z,defs",
            *["-I" + str(includes / sub) for sub in ("bsl", "crypto", "pki", "tls")],
            str(source),
            "-L" + str(LIB),
            "-Wl,-rpath," + str(LIB),
            "-lhitls_tls",
            "-lhitls_pki",
            "-lhitls_crypto",
            "-lhitls_bsl",
            "-o",
            str(path.with_suffix(".new")),
        ]
        subprocess.run(command, check=True)
        linkage = subprocess.check_output(["ldd", str(path.with_suffix(".new"))], text=True, env={**os.environ, "LD_LIBRARY_PATH": str(LIB)})
        for component in ("tls", "crypto", "pki", "bsl"):
            if str(LIB / f"libhitls_{component}.so") not in linkage:
                raise RuntimeError("Socket adapter loaded an unintended openHiTLS library")
        path.with_suffix(".new").replace(path)
        artifacts = (path, source.with_name("transport.py"), source.with_name("socket_api.py"))
        report = {
            "backend_id": "openhitls",
            "artifacts": {item.relative_to(ROOT).as_posix(): digest(item) for item in artifacts},
            "linkage": linkage,
            "tls_build_report_sha256": digest(build_report),
            "socket_source_sha256": digest(source),
        }
        (RUNTIME / "transport-build-report.json").write_text(json.dumps(report, indent=2) + "\n")
        return report


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
