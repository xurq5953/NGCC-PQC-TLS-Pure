"""Build the existing locked curl/Nginx sources against Reference TLS."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tarfile
import tempfile
from functools import partial
from pathlib import Path

from profiles.tls.backends import reference, registered

from .build import ROOT, RUNTIME, build_lock, digest, run


def export(name: str, runtime: Path, stage: Path) -> Path:
    dependency = next(row for row in json.loads((ROOT / ".plan/environment.lock.json").read_text())["dependencies"] if row["id"] == name)
    archive = RUNTIME / (name + "-source.tar")
    if not archive.is_file() or digest(archive) != dependency["source_archive_sha256"]:
        archive = runtime / (name + "-source.tar")
        run(
            ["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(archive), dependency["commit"]], name + "-archive", ROOT / dependency["source_directory"], runtime=runtime
        )
    if digest(archive) != dependency["source_archive_sha256"]:
        raise RuntimeError(f"{name} source does not match lock")
    target = stage / name
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as package:
        package.extractall(target, filter="data")
    return target


def build(backend_id: str = reference.BACKEND_ID) -> dict:
    prefix = (RUNTIME if backend_id == reference.BACKEND_ID else RUNTIME.with_name("tls-tongsuo")) / "install"
    with build_lock(prefix.parent), tempfile.TemporaryDirectory(prefix="ngcc-tls-transport-") as stage:
        return build_transport(backend_id, prefix, Path(stage))


def build_transport(backend_id: str, prefix: Path, stage: Path) -> dict:
    runtime = prefix.parent
    execute = partial(run, runtime=runtime)
    if not (prefix / "lib/libssl.so.3").exists():
        raise RuntimeError(f"Build {backend_id} TLS first")
    tls_build = digest(runtime / "build-report.json")
    source = export("curl", runtime, stage)
    build_dir = source / "reference-build"
    execute(
        [
            "cmake",
            "-S",
            str(source),
            "-B",
            str(build_dir),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_INSTALL_PREFIX=" + str(prefix),
            "-DCMAKE_INSTALL_RPATH=" + str(prefix / "lib"),
            "-DOPENSSL_ROOT_DIR=" + str(prefix),
            "-DCURL_USE_OPENSSL=ON",
            "-DBUILD_SHARED_LIBS=OFF",
            "-DBUILD_TESTING=OFF",
            "-DCURL_USE_LIBPSL=OFF",
            "-DCURL_ZLIB=OFF",
            "-DCURL_BROTLI=OFF",
            "-DCURL_ZSTD=OFF",
            "-DUSE_LIBIDN2=OFF",
            "-DUSE_NGHTTP2=OFF",
            "-DCURL_USE_LIBSSH2=OFF",
            "-DCMAKE_C_FLAGS=-O2 -march=x86-64 -mno-avx -mno-avx2",
        ],
        "curl-configure",
        ROOT,
    )
    execute(["cmake", "--build", str(build_dir), "-j8"], "curl-build", ROOT)
    (runtime / "transport-build-report.json").unlink(missing_ok=True)
    execute(["cmake", "--install", str(build_dir)], "curl-install", ROOT)
    source = export("nginx", runtime, stage)
    execute(
        [
            "bash",
            "auto/configure",
            "--prefix=" + str(prefix / "nginx"),
            "--with-http_ssl_module",
            "--without-http_rewrite_module",
            "--without-http_gzip_module",
            "--with-cc-opt=-O2 -march=x86-64 -mno-avx -mno-avx2 -I" + str(prefix / "include"),
            "--with-ld-opt=-L" + str(prefix / "lib") + " -Wl,-rpath," + str(prefix / "lib"),
        ],
        "nginx-configure",
        source,
    )
    execute(["make", "-j8"], "nginx-build", source)
    execute(["make", "install"], "nginx-install", source)
    paths = [prefix / "bin/curl", prefix / "nginx/sbin/nginx"]
    env = {**os.environ, "LD_LIBRARY_PATH": str(prefix / "lib")}
    linkage = {}
    for path in paths:
        value = subprocess.check_output(["ldd", str(path)], env=env, text=True)
        if str(prefix / "lib/libssl.so.3") not in value or str(prefix / "lib/libcrypto.so.3") not in value:
            raise RuntimeError("Transport does not load Reference TLS libraries")
        linkage[path.name] = value
    report = {
        "schema": "reference-transport-1",
        "backend_id": backend_id,
        "tls_build_report_sha256": tls_build,
        "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in paths},
        "linkage": linkage,
    }
    (runtime / "transport-build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=registered(), default=reference.BACKEND_ID)
    print(json.dumps(build(parser.parse_args().backend), indent=2))
