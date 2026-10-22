"""Build the existing locked curl/Nginx sources against Reference TLS."""

from __future__ import annotations

import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from .build import PREFIX, ROOT, RUNTIME, digest, run


def export(name: str) -> Path:
    dependency = next(row for row in json.loads((ROOT / ".plan/environment.lock.json").read_text())["dependencies"] if row["id"] == name)
    archive = RUNTIME / (name + "-source.tar")
    run(["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(archive), dependency["commit"]], name + "-archive", ROOT / dependency["source_directory"])
    if digest(archive) != dependency["source_archive_sha256"]:
        raise RuntimeError(f"{name} source does not match lock")
    target = Path(tempfile.mkdtemp(prefix="ngcc-reference-" + name + "-"))
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as package:
        package.extractall(target, filter="data")
    return target


def build() -> dict:
    if not (PREFIX / "lib/libssl.so.3").exists():
        raise RuntimeError("Build Reference OpenSSL first")
    source = export("curl")
    build_dir = source / "reference-build"
    run(
        [
            "cmake",
            "-S",
            str(source),
            "-B",
            str(build_dir),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_INSTALL_PREFIX=" + str(PREFIX),
            "-DCMAKE_INSTALL_RPATH=" + str(PREFIX / "lib"),
            "-DOPENSSL_ROOT_DIR=" + str(PREFIX),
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
    run(["cmake", "--build", str(build_dir), "-j8"], "curl-build", ROOT)
    run(["cmake", "--install", str(build_dir)], "curl-install", ROOT)
    source = export("nginx")
    run(
        [
            "bash",
            "auto/configure",
            "--prefix=" + str(PREFIX / "nginx"),
            "--with-http_ssl_module",
            "--without-http_rewrite_module",
            "--without-http_gzip_module",
            "--with-cc-opt=-O2 -march=x86-64 -mno-avx -mno-avx2 -I" + str(PREFIX / "include"),
            "--with-ld-opt=-L" + str(PREFIX / "lib") + " -Wl,-rpath," + str(PREFIX / "lib"),
        ],
        "nginx-configure",
        source,
    )
    run(["make", "-j8"], "nginx-build", source)
    run(["make", "install"], "nginx-install", source)
    paths = [PREFIX / "bin/curl", PREFIX / "nginx/sbin/nginx"]
    env = {**os.environ, "LD_LIBRARY_PATH": str(PREFIX / "lib")}
    linkage = {}
    for path in paths:
        value = subprocess.check_output(["ldd", str(path)], env=env, text=True)
        if str(PREFIX / "lib/libssl.so.3") not in value or str(PREFIX / "lib/libcrypto.so.3") not in value:
            raise RuntimeError("Transport does not load Reference TLS libraries")
        linkage[path.name] = value
    report = {"schema": "reference-transport-1", "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in paths}, "linkage": linkage}
    (RUNTIME / "transport-build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
