"""Build the pinned Tongsuo release in its own prefix under WSL."""

from __future__ import annotations

import json
import os
import tarfile
import tempfile
from functools import partial
from pathlib import Path

from native import toolchain as subprocess
from native.ngcc.registry import ROOT, digest
from native.platform_support import library_name, openssl_target
from native.tls_reference.build import MAX_CERTIFICATE_LIST_BYTES, build_lock
from native.tls_reference.build import run as build_command

RUNTIME = ROOT / ".runtime/tls-tongsuo"
PREFIX = RUNTIME / "install"
UPSTREAM = "https://github.com/Tongsuo-Project/Tongsuo.git"
TAG = "8.5.0"
COMMIT = "80cfbe3eb194a4d30da90742273c305ad4d096be"
ARCHIVE_SHA256 = "b607cfb9b56b33ff8eea4da6152820aab2bd6de25f2f4cf84394f5cfd212ee41"
FLAGS = [openssl_target(), "shared", "no-asm", "no-ml-kem", "no-ml-dsa", "no-slh-dsa", "no-tests"]
run = partial(build_command, runtime=RUNTIME)


def source_archive(stage: Path) -> Path:
    archive = RUNTIME / "tongsuo-source.tar"
    if archive.is_file() and digest(archive) == ARCHIVE_SHA256:
        return archive
    repo = stage / "git"
    run(["git", "init", "--bare", str(repo)], "source-init", stage)
    run(["git", "fetch", "--depth=1", UPSTREAM, "refs/tags/" + TAG], "source-fetch", repo)
    verified = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD^{commit}"], cwd=repo, text=True).strip()
    if verified != COMMIT:
        raise RuntimeError(f"Tongsuo {TAG} points to unexpected commit {verified}")
    tmp = archive.with_suffix(".tar.tmp")
    try:
        run(["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(tmp), COMMIT], "source-archive", repo)
        if digest(tmp) != ARCHIVE_SHA256:
            raise RuntimeError("Downloaded Tongsuo source archive checksum mismatch")
        tmp.replace(archive)
    finally:
        tmp.unlink(missing_ok=True)
    return archive


def build() -> dict:
    with build_lock(RUNTIME), tempfile.TemporaryDirectory(prefix="ngcc-tongsuo-") as stage:
        return _build(Path(stage))


def _build(stage: Path) -> dict:
    archive = source_archive(stage)
    source = stage / "src"
    source.mkdir()
    with tarfile.open(archive) as package:
        package.extractall(source, filter="data")
    header = source / "include/openssl/ssl.h.in"
    original = "# define SSL_MAX_CERT_LIST_DEFAULT (1024*100)"
    content = header.read_text()
    if content.count(original) != 1:
        raise RuntimeError("Unexpected Tongsuo certificate list limit")
    header.write_text(content.replace(original, f"# define SSL_MAX_CERT_LIST_DEFAULT ({MAX_CERTIFICATE_LIST_BYTES})"))
    flags = [*FLAGS, "--prefix=" + str(PREFIX), "--openssldir=" + str(PREFIX / "ssl"), "--libdir=lib", "-Wl,-rpath," + str(PREFIX / "lib")]
    run(["perl", "Configure", *flags], "configure", source)
    run(["make", "-j" + str(min(os.cpu_count() or 2, 16))], "compile", source)
    (RUNTIME / "build-report.json").unlink(missing_ok=True)
    run(["make", "install_sw"], "install", source)
    config = (PREFIX / "include/openssl/configuration.h").read_text()
    for macro in ("OPENSSL_NO_ASM", "OPENSSL_NO_ML_KEM", "OPENSSL_NO_ML_DSA", "OPENSSL_NO_SLH_DSA"):
        if "define " + macro not in config:
            raise RuntimeError(f"Missing Tongsuo configuration macro {macro}")
    binary = PREFIX / "bin/openssl"
    version = subprocess.check_output([str(binary), "version"], env={"LD_LIBRARY_PATH": str(PREFIX / "lib")}, text=True).strip()
    if f"Tongsuo {TAG}" not in version:
        raise RuntimeError("Unexpected TLS library: " + version)
    report = {
        "schema": "tls-tongsuo-build-1",
        "backend_id": "tongsuo",
        "source_url": UPSTREAM,
        "tongsuo_version": TAG,
        "tongsuo_commit": COMMIT,
        "version": version,
        "source_archive_sha256": ARCHIVE_SHA256,
        "configure_flags": flags,
        "max_certificate_list_bytes": MAX_CERTIFICATE_LIST_BYTES,
        "pqc_implementation_policy": "official-reference-c-only",
        "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in (binary, PREFIX / "lib/" / library_name("ssl", 3), PREFIX / "lib/" / library_name("crypto", 3))},
    }
    (RUNTIME / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
