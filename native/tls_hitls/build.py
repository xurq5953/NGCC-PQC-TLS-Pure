"""Build the pinned openHiTLS library and its external NGCC ABI provider in WSL."""

from __future__ import annotations

import argparse
import json
import os
import tarfile
import tempfile
from functools import partial
from pathlib import Path

from native import toolchain as subprocess
from native.ngcc import registry
from native.ngcc.modules import module_spec, reference_modules
from native.nist import catalog as nist
from native.platform_support import IS_MACOS
from native.tls_reference.build import build_lock, digest, run

ROOT = registry.ROOT
RUNTIME = ROOT / ".runtime/tls-hitls"
PREFIX = RUNTIME / "install"
HERE = Path(__file__).resolve().parent
TAG = "openhitls-0.4.0-alpha17"
VERSION = "0.4.0-alpha17"
COMMIT = "75e368c20dbdaf63125e9ccb5937747e0f65eafb"
SHA256 = "ee786021ebc56e9ea145d0d4cfc5a589fb6b001169f061c41d044be834fd3a05"
UPSTREAM = "https://github.com/openHiTLS/openHiTLS.git"
REPORT = "build-report.json"
NATIVE = {"ML-KEM", "ML-DSA", "SLH-DSA"}
execute = partial(run, runtime=RUNTIME)


def source(stage: Path) -> Path:
    archive = RUNTIME / "openhitls-source.tar"
    if not archive.is_file() or digest(archive) != SHA256:
        repo = stage / "git"
        execute(["git", "init", "--bare", str(repo)], "source-init", stage)
        execute(["git", "fetch", "--depth=1", UPSTREAM, "refs/tags/" + TAG], "source-fetch", repo)
        if subprocess.check_output(["git", "rev-parse", "FETCH_HEAD^{commit}"], cwd=repo, text=True).strip() != COMMIT:
            raise RuntimeError("openHiTLS tag moved")
        with tempfile.NamedTemporaryFile(dir=RUNTIME, delete=False) as f:
            tmp = Path(f.name)
        try:
            execute(["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(tmp), COMMIT], "source-archive", repo)
            if digest(tmp) != SHA256:
                raise RuntimeError("openHiTLS source checksum mismatch")
            tmp.replace(archive)
        finally:
            tmp.unlink(missing_ok=True)
    with tarfile.open(archive) as package:
        package.extractall(stage / "src", filter="data")
    return stage / "src"


def library(stage: Path, src: Path) -> dict:
    patch = HERE / "mlkem-tls-key.patch"
    execute(["patch", "-p1", "--fuzz=0", "-i", str(patch)], "tls-mlkem-key", src)
    flags = [
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_C_FLAGS=-DHITLS_HS_BUFFER_SIZE_LIMIT=4194304",
        "-DHITLS_BUILD_PROFILE=full",
        "-DHITLS_BUILD_EXE=ON",
        "-DHITLS_BUILD_STATIC=OFF",
        "-DHITLS_BUILD_SHARED=ON",
        "-DHITLS_TLS_FEATURE_PROVIDER_DYNAMIC=ON",
        "-DHITLS_TLS_FEATURE_PROVIDER_HARD_CODING=OFF",
        "-DHITLS_BSL_OBJ_CUSTOM=ON",
        "-DCMAKE_INSTALL_PREFIX=" + str(PREFIX),
    ]
    if IS_MACOS:
        flags += ["-DCMAKE_TOOLCHAIN_FILE=" + str(src / "cmake/toolchain/arm64-darwin-apple-clang.cmake"), "-DHITLS_BSL_SAL_DARWIN=ON", "-DHITLS_BSL_SAL_LINUX=OFF"]
    build = stage / "build"
    execute(["cmake", "-S", str(src), "-B", str(build), "-G", "Ninja", *flags], "configure", stage)
    execute(["cmake", "--build", str(build), "-j", str(min(16, os.cpu_count() or 2))], "compile", stage)
    (RUNTIME / REPORT).unlink(missing_ok=True)
    # The upstream CLI installer computes hitls.hmac using paths relative to its cwd.
    execute(["cmake", "--install", str(build)], "install", build)
    paths = [PREFIX / "bin/hitls", *(PREFIX / "lib").glob("libhitls*.dylib" if IS_MACOS else "libhitls*.so")]
    return {
        "backend_id": "openhitls",
        "backend_version": VERSION,
        "source_url": UPSTREAM,
        "commit": COMMIT,
        "tag": TAG,
        "source_archive_sha256": SHA256,
        "tls_public_key_patch_sha256": digest(patch),
        "configure_flags": flags,
        "artifacts": {str(p.relative_to(ROOT)): digest(p) for p in paths},
    }


def implementations() -> list[dict]:
    nist_rows = nist.algorithms()
    shared = reference_modules([*registry.algorithms(), *(r for r in nist_rows if r["family"] not in NATIVE)])
    rows = [{**r, "implementation_source": "shared-module", "implementation_version": r.get("source_commit") or r["archive_sha256"]} for r in shared]
    for r in nist_rows:
        if r["family"] in NATIVE:
            fields = ("id", "canonical_id", "family", "kind", "parameter_set", "security_level", "oqs_level", "claimed_nist_level", "tls_name", "experimental_oid", "oid", "code_point", "sizes")
            native = {k: r[k] for k in fields}
            rows.append({
                **native,
                "source_url": UPSTREAM,
                "source_commit": COMMIT,
                "source_archive_sha256": SHA256,
                "implementation_source": "native",
                "implementation_version": VERSION,
                "tls_eligible": True,
            })
    return rows


def identifiers(row: dict) -> tuple[str, str, str]:
    family, param = row["family"], row.get("parameter_set", "")
    if row["implementation_source"] == "native":
        if family == "ML-KEM":
            return "CRYPT_PKEY_ML_KEM", "CRYPT_KEM_TYPE_MLKEM_" + param, "0"
        if family == "SLH-DSA":
            value = "CRYPT_SLH_DSA_" + param.replace("-", "_").upper()
            return "CRYPT_PKEY_SLH_DSA", value, value
        return "CRYPT_PKEY_ML_DSA", "CRYPT_MLDSA_TYPE_MLDSA_" + param, "BSL_CID_ML_DSA_" + param
    cid = str((0x20000 if row["kind"] == "signature" else 0x10000) + row["code_point"])
    return cid, "CRYPT_PKEY_PARAID_MAX", cid


def oid_content(oid: str) -> bytes:
    """Encode DER OID contents, including the project's 128-bit 2.25 arcs."""
    first, second, *rest = map(int, oid.split("."))
    if first not in (0, 1, 2) or second < 0 or (first < 2 and second > 39):
        raise ValueError("Invalid registered OID: " + oid)
    encoded = bytearray()
    for arc in [40 * first + second, *rest]:
        if arc < 0:
            raise ValueError("Negative OID arc")
        digits = [arc & 127]
        while arc > 127:
            arc >>= 7
            digits.append(128 | (arc & 127))
        encoded.extend(reversed(digits))
    return bytes(encoded)


def generate(rows: list[dict], path: Path) -> None:
    code = ['#include "provider.h"', '#include "crypt_algid.h"', "extern const CRYPT_EAL_Func ngcc_key_methods[], ngcc_sign_methods[], ngcc_kem_methods[];"]
    specs, keys, sigs, kems = [], [], [], []
    for index, row in enumerate(rows):
        native = row["implementation_source"] == "native"
        cid, para, sign = identifiers(row)
        spec = "NULL"
        if not native:
            code.append(f"static const ngcc_module_spec spec_{index} = {module_spec(row)};")
            spec = f"&spec_{index}"
            keys.append(f'    {{{cid}, ngcc_key_methods, "provider=ngcc"}},')
            if row["kind"] == "signature":
                sigs.append(f'    {{{cid}, ngcc_sign_methods, "provider=ngcc"}},')
            else:
                kems.append(f'    {{{cid}, ngcc_kem_methods, "provider=ngcc"}},')
        s = row["sizes"]
        # openHiTLS already registers ML-DSA's SignatureSchemes in its default provider.
        advertise = row.get("tls_eligible") and not (native and row["family"] == "ML-DSA")
        bits = row.get("security_bits") or row.get("claimed_security_bits") or {1: 128, 2: 128, 3: 192, 4: 192, 5: 256}[row["oqs_level"]]
        kind = "NGCC_KIND_SIGNATURE" if row["kind"] == "signature" else "NGCC_KIND_KEM"
        oid = oid_content(row["experimental_oid"])
        oid_literal = '"' + "".join(f"\\x{b:02x}" for b in oid) + '"'
        specs.append(
            f"    {{{spec}, {json.dumps(row['tls_name'])}, {oid_literal}, {len(oid)}, {cid}, {para}, {sign}, {row['code_point']}, {bits}, "
            f"{kind}, {s['public_key_bytes']}, {s['shared_secret_bytes']}, {s['ciphertext_bytes']}, {str(bool(advertise)).lower()}}},"
        )
    code.extend(["const hitls_ngcc_algorithm hitls_ngcc_algorithms[] = {", *specs, "};", "const size_t hitls_ngcc_count = sizeof(hitls_ngcc_algorithms) / sizeof(hitls_ngcc_algorithms[0]);"])
    for name, entries in (("ngcc_keys", keys), ("ngcc_kems", kems), ("ngcc_signatures", sigs)):
        code.extend([f"CRYPT_EAL_AlgInfo {name}[] = {{", *entries, "    CRYPT_EAL_ALGINFO_END", "};"])
    path.write_text("\n".join(code) + "\n")


def provider(stage: Path, src: Path) -> dict:
    receipt = RUNTIME / REPORT
    if json.loads(receipt.read_bytes()).get("commit") != COMMIT:
        raise RuntimeError("Build the pinned openHiTLS library first")
    rows = implementations()
    generated = stage / "ngcc_algorithms.c"
    generate(rows, generated)
    so = PREFIX / "lib/libngcc_provider.so"
    tmp = so.with_suffix(".pending.so")
    includes = [HERE, registry.PILOT / "include", *(PREFIX / "include/hitls").iterdir(), src / "crypto/codecskey/include", src / "bsl/asn1/include", src / "config/macro_config"]
    args = ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-DHITLS_CRYPTO_CODECSKEY", "-DHITLS_CRYPTO_KEY_DECODE", *("-I" + str(p) for p in includes)]
    try:
        execute(
            [
                *args,
                str(generated),
                str(HERE / "provider.c"),
                str(HERE / "codec.c"),
                "-L" + str(PREFIX / "lib"),
                "-Wl,-rpath," + str(PREFIX / "lib"),
                "-lhitls_crypto",
                "-lhitls_bsl",
                "-ldl",
                "-Wl,-z,defs",
                "-o",
                str(tmp),
            ],
            "provider",
            stage,
        )
        tmp.replace(so)
    finally:
        tmp.unlink(missing_ok=True)
    artifacts = {str(so.relative_to(ROOT)): digest(so)}
    artifacts.update({str(Path(r["module"]).relative_to(ROOT)): r["module_sha256"] for r in rows if r["implementation_source"] == "shared-module"})
    return {"backend_id": "openhitls", "backend_version": VERSION, "tls_build_report_sha256": digest(receipt), "algorithms": rows, "artifacts": artifacts}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=("library", "provider"))
    target = parser.parse_args().target
    with build_lock(RUNTIME), tempfile.TemporaryDirectory(prefix="ngcc-openhitls-") as directory:
        stage = Path(directory)
        src = source(stage)
        name, fn = (REPORT, library) if target == "library" else ("provider-build-report.json", provider)
        result = fn(stage, src)
        tmp = RUNTIME / (name + ".pending")
        tmp.write_text(json.dumps(result, indent=2) + "\n")
        tmp.replace(RUNTIME / name)
        print(VERSION, name, len(result.get("algorithms", ())))


if __name__ == "__main__":
    main()
