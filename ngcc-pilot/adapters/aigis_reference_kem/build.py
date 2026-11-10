"""Build unmodified official Aigis-Enc+ I Reference C with SHA3 and OS entropy."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import argparse
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
BUILD = HERE / "build"
EVIDENCE = HERE / "evidence"
PREFIX = "Implementations/Reference_Implementation/Aigis-Enc+-I/"
ARCHIVE = PILOT / "downloads/Aigis-Enc+.zip"
ARCHIVE_SHA256 = "1c053133175cd189fd9f0e058bde684168f55a6fc3871de2a755404a08990186"
SOURCES = ["cbd.c", "fips202.c", "poly.c", "reduce.c", "precomp.c", "ntt.c", "polyvec.c", "owcpa.c", "kem.c", "verify.c", "hashkdf.c", "gen_a.c", "pack.c"]
GETTER = "ngcc_aigis_enc_plus_i_reference_get_v1"
FLAGS = ["-O2", "-march=x86-64", "-mno-avx", "-mno-avx2", "-mno-aes", "-mno-pclmul", "-fno-tree-vectorize", "-fno-tree-slp-vectorize", "-fPIC", "-fvisibility=hidden", "-std=c11", "-Wall", "-Wextra"]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(name: str, data: dict) -> None:
    (EVIDENCE / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def prepare() -> tuple[Path, dict]:
    if digest(ARCHIVE) != ARCHIVE_SHA256:
        raise RuntimeError("Official archive SHA256 changed")
    stage = BUILD / "original-source"
    stage.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with zipfile.ZipFile(ARCHIVE) as archive:
        for name in archive.namelist():
            if not name.startswith(PREFIX) or name.endswith("/"):
                continue
            relative = PurePosixPath(name.removeprefix(PREFIX))
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError("Unsafe archive member")
            if relative.suffix != ".h" and relative.as_posix() not in SOURCES:
                continue
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
            hashes[relative.as_posix()] = digest(target)
    provenance = {
        "archive": ARCHIVE.relative_to(PILOT).as_posix(),
        "archive_sha256": ARCHIVE_SHA256,
        "reference_path": PREFIX.rstrip("/"),
        "source_files_sha256": hashes,
        "algorithm_source_changes": [],
        "patches": [],
        "patch_provenance": "No local-fix1 or other algorithm patch applied; compiled files are exact archive bytes.",
        "hash_backend": "USE_SHA3: official local fips202.c (SHA3/SHAKE), no ICCS helper linked",
        "excluded": ["Optimized_Implementation", "Additional_Implementation", "AVX2", "randombytes.c", "rng.c", "KAT and speed mains", "ICCS auxiliary-function objects"],
        "sources": SOURCES,
    }
    save("source-provenance.json", provenance)
    return stage, provenance


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stage, _ = prepare()
    compiler = shutil.which(os.environ.get("CC", "gcc"))
    if not compiler:
        raise RuntimeError("Linux C compiler unavailable")
    flags = FLAGS + (["-O1", "-fsanitize=address", "-fno-omit-frame-pointer", "-g"] if args.sanitize else [])
    base = [
        compiler,
        *flags,
        "-DPARAMS=1",
        "-DUSE_SHA3",
        "-DNGCC_AIGIS_ENC",
        "-I",
        str(PILOT / "include"),
        "-I",
        str(HERE),
        "-I",
        str(stage),
        *[str(stage / name) for name in SOURCES],
        str(HERE / "os_random.c"),
    ]
    suffix = "-asan" if args.sanitize else ""
    probe = BUILD / f"original-probe{suffix}"
    command = [*base, str(HERE / "probe.c"), "-o", str(probe)]
    built = subprocess.run(command, capture_output=True, text=True, check=False)
    (EVIDENCE / f"original-build{suffix}.log").write_text(built.stdout + built.stderr)
    if built.returncode:
        raise RuntimeError("Original probe compilation failed")
    env = {**os.environ, "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0"}
    tested = subprocess.run([str(probe)], capture_output=True, text=True, timeout=60, check=False, env=env)
    (EVIDENCE / f"original-probe{suffix}.log").write_text(tested.stdout + tested.stderr)
    record = {
        "unmodified_reference": True,
        "sanitizer": "address" if args.sanitize else None,
        "returncode": tested.returncode,
        "status": "pass" if tested.returncode == 0 else "fail",
        "command": command,
    }
    if tested.returncode == 0:
        record.update(json.loads(tested.stdout))
    save(f"original-probe{suffix}.json", record)
    print(json.dumps({key: value for key, value in record.items() if key != "command"}))
    if args.sanitize:
        return
    if tested.returncode:
        raise RuntimeError("Legitimate ciphertext roundtrip failed")
    module = BUILD / "libngcc_aigis_enc_plus_i_reference.so"
    command = [*base, str(HERE / "adapter.c"), "-shared", "-Wl,-z,defs", f"-Wl,--version-script={HERE / 'exports.map'}", "-o", str(module)]
    built = subprocess.run(command, capture_output=True, text=True, check=False)
    (EVIDENCE / "module-build.log").write_text(built.stdout + built.stderr)
    if built.returncode:
        raise RuntimeError("Adapter compilation failed")
    symbols = subprocess.run(["nm", "-D", "--defined-only", str(module)], capture_output=True, text=True, check=True).stdout
    exports = [line.split()[-1] for line in symbols.splitlines() if line.strip()]
    if exports != [GETTER]:
        raise RuntimeError(f"Unexpected exported symbols: {exports}")
    record = {
        "module": module.relative_to(PILOT).as_posix(),
        "module_sha256": digest(module),
        "getter": GETTER,
        "flags": flags,
        "defines": ["PARAMS=1", "USE_SHA3", "NGCC_AIGIS_ENC"],
        "exports": exports,
        "compiler": subprocess.run([compiler, "--version"], capture_output=True, text=True, check=True).stdout.splitlines()[0],
        "command": command,
    }
    save("module-build.json", record)
    print(json.dumps({key: record[key] for key in ("module", "module_sha256", "getter")}))


if __name__ == "__main__":
    main()
