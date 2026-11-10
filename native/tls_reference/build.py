"""Build locked OpenSSL without assembly or built-in PQC implementations."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import environment_lock, library_name, openssl_target, require_native_host
from profiles.tls.backends.provider import ProviderRuntime

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime/tls-reference"
PREFIX = RUNTIME / "install"
FLAGS = [openssl_target(), "shared", "no-asm", "no-ml-kem", "no-ml-dsa", "no-slh-dsa", "no-tests", "no-docs"]
MAX_CERTIFICATE_LIST_BYTES = 4 * 1024 * 1024


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def oqs_versions(backend: ProviderRuntime) -> dict[str, str]:
    """Attest both source-lock versions against the provider loaded by this TLS binary."""
    dependencies = json.loads(environment_lock().read_bytes())["dependencies"]
    versions = {row["id"]: row["tag"] for row in dependencies if row["id"] in {"oqs-provider", "liboqs"}}
    output = subprocess.check_output([str(backend.prefix() / "bin/openssl"), "list", "-providers", "-verbose"], env=backend.environment(), text=True, timeout=15)
    found = re.search(r"build info:\s+OQS Provider v\.(\S+)[^\n]* based on liboqs v\.(\S+)", output)
    if not found or (found[1], found[2]) != (versions["oqs-provider"], versions["liboqs"]):
        raise RuntimeError("Loaded OQS provider or liboqs version differs from the source lock")
    return {"oqs_provider_version": found[1], "liboqs_version": found[2]}


@contextmanager
def build_lock(runtime: Path) -> Iterator[None]:
    """Serialize installs into one prefix, while different TLS stacks build independently."""
    require_native_host()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Build TLS C code in WSL/Linux")
    import fcntl

    runtime.mkdir(parents=True, exist_ok=True)
    with (runtime / ".build.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def run(command: list[str], label: str, cwd: Path, *, runtime: Path = RUNTIME) -> None:
    logs = runtime / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / (label + ".log")).open("w") as log:
        result = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError(f"{label} failed; see {logs / (label + '.log')}")


def patch_provider(source: Path) -> None:
    """Allow oqs-provider ML-KEM only when OpenSSL's ML-KEM is compiled out.

    OQS 0.11.0 otherwise disables its ML-KEM unconditionally by OpenSSL version.
    This is an integration change; no algorithm or wire format is changed.
    """
    path = source / "oqsprov/oqsprov.c"
    content = path.read_text()
    marker = "/* NGCC_REFERENCE_OPENSSL_WITHOUT_MLKEM */"
    if marker in content:
        return
    old = '    if (strcmp("3.5.0", ossl_versionp) <= 0) {\n        sk_OPENSSL_STRING_push(rt_disabled_algs, "mlkem512");'
    new = marker + "\n#ifndef OPENSSL_NO_ML_KEM\n" + old
    if old not in content:
        raise RuntimeError("Locked OQS ML-KEM suppression block changed")
    content = content.replace(old, new, 1)
    end = '        sk_OPENSSL_STRING_push(rt_disabled_algs, "mldsa87_ed448");\n    }'
    if end not in content:
        raise RuntimeError("Locked OQS ML-KEM suppression block end changed")
    path.write_text(content.replace(end, end + "\n#endif", 1))


def patch_certificate_limit(source: Path) -> dict:
    """Allow large reference public keys without changing TLS wire encodings."""
    path = source / "include/openssl/ssl.h.in"
    original = "#define SSL_MAX_CERT_LIST_DEFAULT (1024 * 100)"
    content = path.read_text()
    if content.count(original) != 1:
        raise RuntimeError("Locked OpenSSL certificate-list default changed")
    before = digest(path)
    path.write_text(content.replace(original, f"#define SSL_MAX_CERT_LIST_DEFAULT ({MAX_CERTIFICATE_LIST_BYTES})"))
    return {"file": "include/openssl/ssl.h.in", "original_sha256": before, "adapted_sha256": digest(path), "max_certificate_list_bytes": MAX_CERTIFICATE_LIST_BYTES, "algorithm_modified": False}


def build() -> dict:
    with build_lock(RUNTIME):
        return _build()


def _build() -> dict:
    lock = json.loads(environment_lock().read_text())
    dependency = next(row for row in lock["dependencies"] if row["id"] == "openssl")
    RUNTIME.mkdir(parents=True, exist_ok=True)
    archive = RUNTIME / "openssl-source.tar"
    if not archive.is_file() or digest(archive) != dependency["source_archive_sha256"]:
        run(["git", "archive", "--format=tar", "--output=" + str(archive), dependency["commit"]], "archive", ROOT / dependency["source_directory"])
    if digest(archive) != dependency["source_archive_sha256"]:
        raise RuntimeError("Locked OpenSSL source checksum differs")
    stage = Path(tempfile.mkdtemp(prefix="ngcc-tls-reference-openssl-"))
    source = stage / "sources/openssl"
    source.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as package:
        package.extractall(source, filter="data")
    certificate_limit = patch_certificate_limit(source)
    build_dir = stage / "build/openssl"
    build_dir.mkdir(parents=True, exist_ok=True)
    flags = [*FLAGS, "--prefix=" + str(PREFIX), "--openssldir=" + str(PREFIX / "ssl"), "--libdir=lib", "-Wl,-rpath," + str(PREFIX / "lib")]
    run(["perl", str(source / "Configure"), *flags], "configure", build_dir)
    run(["make", "-j" + str(min(os.cpu_count() or 2, 8))], "build", build_dir)
    (RUNTIME / "build-report.json").unlink(missing_ok=True)
    run(["make", "install_sw"], "install", build_dir)
    config = (PREFIX / "include/openssl/configuration.h").read_text()
    for macro in ("OPENSSL_NO_ASM", "OPENSSL_NO_ML_KEM", "OPENSSL_NO_ML_DSA", "OPENSSL_NO_SLH_DSA"):
        if "define " + macro not in config:
            raise RuntimeError(f"Required build policy is absent: {macro}")
    report = {
        "schema": "tls-reference-build-1",
        "backend_id": "oqs-reference",
        "openssl_version": dependency["tag"],
        "openssl_commit": dependency["commit"],
        "source_archive_sha256": digest(archive),
        "configure_flags": flags,
        "built_in_pqc": False,
        "assembly": False,
        "certificate_limit_adaptation": certificate_limit,
        "pqc_implementation_policy": "official-reference-c-only",
        "prefix": str(PREFIX),
        "build_directory": str(build_dir),
        "provider_ready": False,
        "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in (PREFIX / "bin/openssl", PREFIX / "lib/" / library_name("ssl", 3), PREFIX / "lib/" / library_name("crypto", 3))},
    }
    (RUNTIME / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--patch-provider", type=Path)
    args = parser.parse_args()
    if args.patch_provider:
        patch_provider(args.patch_provider)
    else:
        print(json.dumps(build(), indent=2))


if __name__ == "__main__":
    main()
