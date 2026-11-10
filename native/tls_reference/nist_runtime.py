"""Build a side-by-side runtime with the TLS library's native NIST primitives."""

from __future__ import annotations

import argparse
import json
import os
import tarfile
import tempfile
from functools import partial
from pathlib import Path

from native import toolchain as subprocess
from native.nist.catalog import declarations
from native.platform_support import environment_lock, library_name, openssl_target
from native.tls_tongsuo import build as tongsuo
from profiles.tls.backends.provider import NATIVE_POLICY

from .build import MAX_CERTIFICATE_LIST_BYTES, ROOT, RUNTIME, build_lock, digest, run

NATIVE_FAMILIES = {"ML-KEM", "ML-DSA", "SLH-DSA"}
RUNTIMES = {"oqs-reference": RUNTIME.with_name("tls-reference-native"), "tongsuo": tongsuo.RUNTIME.with_name("tls-tongsuo-native")}


def native_algorithm(row: dict, version: str) -> dict:
    """Canonical IDs survive switching between Reference modules and native EVP."""
    param = row["parameter_set"]
    evp_name = f"{row['family']}-{param}"
    if row["family"] == "SLH-DSA":
        hash_family, strength = param.split("-", 1)
        evp_name = f"SLH-DSA-{hash_family.upper()}-{strength}"
    name = "MLKEM" + param if row["family"] == "ML-KEM" else row["tls_name"]
    result = {key: row[key] for key in ("id", "canonical_id", "kind", "family", "parameter_set", "code_point", "oid", "experimental_oid", "security_level", "oqs_level")}
    return {**result, "openssl_name": evp_name, "tls_name": name, "implementation_source": "native", "implementation_version": version, "tls_eligible": True}


def add_slh_tls_schemes(source: Path) -> None:
    """Expose the existing SLH-DSA implementation using the registry's private TLS code points."""
    path = source / "providers/common/capabilities.c"
    content = path.read_text()
    marker = "static const TLS_SIGALG_CONSTANTS sigalg_constants_list[3] = {"
    entry = 'TLS_SIGALG_ENTRY("mldsa87", "ML-DSA-87", "2.16.840.1.101.3.4.3.19", 2),'
    if content.count(marker) != 1 or content.count(entry) != 1:
        raise RuntimeError("Pinned native TLS signature capability table changed")
    rows = [native_algorithm(row, "") for row in declarations() if row["family"] == "SLH-DSA"]
    end = content.index("\n};", content.index(marker))
    strength_bits = {1: 128, 3: 192, 5: 256}
    constants = [f"    {{ {row['code_point']:#06x}, {strength_bits[row['security_level']]}, TLS1_3_VERSION, 0, -1, -1 }}," for row in rows]
    content = content[:end] + "\n" + "\n".join(constants) + content[end:]
    entries = [f'    TLS_SIGALG_ENTRY("{row["tls_name"]}", "{row["openssl_name"]}", "{row["oid"]}", {index}),' for index, row in enumerate(rows, 3)]
    path.write_text(content.replace(marker, marker.replace("[3]", "[]")).replace(entry, entry + "\n" + "\n".join(entries)))


def source_archive(backend_id: str, stage: Path) -> tuple[Path, str, str]:
    if backend_id == "tongsuo":
        with build_lock(tongsuo.RUNTIME):
            return tongsuo.source_archive(stage), tongsuo.COMMIT, tongsuo.TAG
    lock = json.loads(environment_lock().read_text())
    dependency = next(row for row in lock["dependencies"] if row["id"] == "openssl")
    archive = RUNTIME / "openssl-source.tar"
    if not archive.exists() or digest(archive) != dependency["source_archive_sha256"]:
        archive = stage / "openssl-source.tar"
        run(
            ["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(archive), dependency["commit"]],
            "archive",
            ROOT / dependency["source_directory"],
            runtime=RUNTIMES[backend_id],
        )
        if digest(archive) != dependency["source_archive_sha256"]:
            raise RuntimeError("Pinned OpenSSL source checksum mismatch")
    return archive, dependency["commit"], dependency["tag"]


def build_library(backend_id: str) -> dict:
    runtime = RUNTIMES[backend_id]
    prefix = runtime / "install"
    execute = partial(run, runtime=runtime)
    with build_lock(runtime), tempfile.TemporaryDirectory(prefix=f"ngcc-{backend_id}-native-") as tmp:
        stage = Path(tmp)
        archive, commit, tag = source_archive(backend_id, stage)
        source = stage / "src"
        source.mkdir()
        with tarfile.open(archive) as package:
            package.extractall(source, filter="data")
        header = source / "include/openssl/ssl.h.in"
        original = "# define SSL_MAX_CERT_LIST_DEFAULT (1024*100)" if backend_id == "tongsuo" else "#define SSL_MAX_CERT_LIST_DEFAULT (1024 * 100)"
        content = header.read_text()
        if content.count(original) != 1:
            raise RuntimeError("Pinned certificate list limit changed")
        header.write_text(content.replace(original, f"#define SSL_MAX_CERT_LIST_DEFAULT ({MAX_CERTIFICATE_LIST_BYTES})"))
        add_slh_tls_schemes(source)
        flags = [openssl_target(), "shared", "no-asm", "no-tests", "--prefix=" + str(prefix), "--openssldir=" + str(prefix / "ssl"), "--libdir=lib", "-Wl,-rpath," + str(prefix / "lib")]
        execute(["perl", "Configure", *flags], "configure", source)
        execute(["make", "-j" + str(min(os.cpu_count() or 2, 12))], "compile", source)
        (runtime / "build-report.json").unlink(missing_ok=True)
        execute(["make", "install_sw"], "install", source)
        binary = prefix / "bin/openssl"
        version = subprocess.check_output([str(binary), "version"], env={"LD_LIBRARY_PATH": str(prefix / "lib"), "OPENSSL_CONF": "/dev/null"}, text=True).strip()
        report = {
            "backend_id": backend_id,
            "pqc_implementation_policy": NATIVE_POLICY,
            "source_commit": commit,
            "source_archive_sha256": digest(archive),
            "release": tag,
            "version": version,
            "built_in_pqc": True,
            "configure_flags": flags,
            "slh_tls_codepoints": "project-registry",
            "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in (binary, prefix / "lib/" / library_name("ssl", 3), prefix / "lib/" / library_name("crypto", 3))},
        }
        (runtime / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=RUNTIMES)
    parser.add_argument("action", choices=("build", "provider", "transport", "verify"))
    parser.add_argument("--pair", nargs=2, action="append", metavar=("SIGNATURE_ID", "KEM_ID"))
    args = parser.parse_args()
    if args.action == "build":
        report = build_library(args.backend)
    elif args.action == "provider":
        from .provider import build

        report = build(runtime=RUNTIMES[args.backend], backend_id=args.backend)
    elif args.action == "transport":
        from .transport_build import build_transport

        runtime = RUNTIMES[args.backend]
        with build_lock(runtime), tempfile.TemporaryDirectory(prefix="ngcc-native-transport-") as tmp:
            report = build_transport(args.backend, runtime / "install", Path(tmp))
    else:
        from .nist_verify import verify

        report = verify(args.backend, [(sig, kem) for sig, kem in args.pair or ()])
    print(json.dumps({key: value for key, value in report.items() if key in ("backend_id", "version", "tls_available_ids", "failures")}, indent=2))
    if report.get("failures"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
