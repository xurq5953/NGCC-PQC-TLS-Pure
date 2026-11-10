"""Build isolated official C reference modules, then exercise the ABI in WSL."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[2]))

import hashlib
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

from catalog import REGISTRY, ROOT, RUNTIME, SOURCES, declarations

from native import toolchain as subprocess
from native.platform_support import require_native_host

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(args: list[str], log: Path, timeout: int = 180) -> str:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
    log.write_text("$ " + " ".join(args) + "\n" + result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"{args[0]} exit {result.returncode}: {log}")
    return result.stdout


def prepare() -> None:
    for directory in ["lib", "logs", "build", "sources"]:
        (RUNTIME / directory).mkdir(parents=True, exist_ok=True)
    for name in ["kyber", "dilithium", "sphincsplus", "falcon"]:
        src = SOURCES[name]
        filename = "Falcon-impl-20211101.zip" if name == "falcon" else f"{name}-{src['commit']}.tar.gz"
        archive = RUNTIME / "downloads" / filename
        if not archive.exists() or sha256(archive) != src["archive_sha256"]:
            raise RuntimeError(f"Official archive missing or hash mismatch: {archive}; run the fetch recipe")
        destination = RUNTIME / "sources" / name
        if name == "falcon":
            with zipfile.ZipFile(archive) as compressed:
                for member in compressed.infolist():
                    if not (destination / member.filename).resolve().is_relative_to(destination.resolve()):
                        raise RuntimeError("Unsafe source archive path")
                compressed.extractall(destination)
        else:
            with tarfile.open(archive) as compressed:
                members = compressed.getmembers()
                for member in members:
                    member.name = "/".join(member.name.split("/")[1:])
                compressed.extractall(destination, members=[member for member in members if member.name], filter="data")
    source = ROOT / ".runtime/upstream/liboqs"
    data = subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(source), "archive", SOURCES["hqc"]["vendor_commit"]], capture_output=True, check=True).stdout
    if hashlib.sha256(data).hexdigest() != SOURCES["hqc"]["archive_sha256"]:
        raise RuntimeError("Pinned liboqs source archive hash mismatch")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        members = [member for member in archive.getmembers() if member.name.startswith("src/kem/hqc/")]
        archive.extractall(RUNTIME / "sources/hqc", members=members, filter="data")


def inputs(row: dict) -> tuple[list[Path], list[str], list[Path]]:
    family, parameter = row["family"], row["parameter_set"]
    source = RUNTIME / "sources" / row["source_key"]
    flags = []
    includes = []
    if family == "ML-DSA":
        source /= "ref"
        files = "sign packing polyvec poly ntt reduce rounding fips202 symmetric-shake".split()
        flags = ["-DNIST_MLDSA", f"-DDILITHIUM_MODE={ {'44': 2, '65': 3, '87': 5}[parameter] }"]
    elif family == "ML-KEM":
        source /= "ref"
        files = "kem indcpa polyvec poly ntt cbd reduce verify fips202 symmetric-shake".split()
        flags = ["-DNIST_MLKEM", "-DNIST_KEM", f"-DKYBER_K={ {'512': 2, '768': 3, '1024': 4}[parameter] }"]
    elif family == "SLH-DSA":
        source /= "ref"
        variant = parameter.split("-")[0]
        files = "address merkle wots wotsx1 utils utilsx1 fors sign".split()
        files += ["fips202" if variant == "shake" else "sha2", f"hash_{variant}", f"thash_{variant}_simple"]
        flags = ["-DNIST_SLHDSA", f"-DPARAMS=sphincs-{parameter}"]
    elif family == "Falcon":
        source /= "Falcon-impl-20211101"
        files = "codec common falcon fft fpr keygen rng shake sign vrfy".split()
        flags = [
            "-DNIST_FALCON",
            f"-DNIST_LOGN={9 if parameter == '512' else 10}",
            "-DFALCON_FPNATIVE=0",
            "-DFALCON_FPEMU=1",
            "-DFALCON_AVX2=0",
            "-DFALCON_FMA=0",
            "-DFALCON_ASM_CORTEXM4=0",
            "-DFALCON_KG_CHACHA20=0",
            "-DFALCON_UNALIGNED=0",
        ]
    elif family == "HQC":
        source /= row["reference_path"]
        files = "code crypto_memset fft gf gf2x hqc kem parsing reed_muller reed_solomon symmetric vector".split()
        flags = ["-DNIST_KEM", "-DHQC_ARCH_REF=1", "-DUSE_OQS_RANDOMBYTES", f"-DPQCHQC_NAMESPACE_PREFIX=PQCHQC_HQC{parameter}_C_"]
        includes = [HERE / "shims", RUNTIME / "sources/sphincsplus/ref"]
    else:
        raise ValueError(family)
    paths = [source / f"{name}.c" for name in files]
    if family == "HQC":
        paths.append(RUNTIME / "sources/sphincsplus/ref/fips202.c")
        paths.append(RUNTIME / "sources/dilithium/ref/fips202.c")
        paths.append(HERE / "hqc_hash.c")
    if family != "Falcon":
        paths.append(HERE / "randombytes.c")
    return paths, flags, [source, *includes]


def build(row: dict) -> None:
    paths, flags, includes = inputs(row)
    identity = row["descriptor_identity"]
    args = [
        "cc",
        "-shared",
        "-fPIC",
        "-O2",
        "-std=c99",
        "-fvisibility=hidden",
        "-fno-tree-vectorize",
        "-fno-tree-slp-vectorize",
        "-mno-avx",
        "-mno-avx2",
        "-mno-aes",
        "-mno-pclmul",
        "-Wl,-z,defs",
        "-Wl,-z,noexecstack",
    ]
    args += [
        *flags,
        f'-DNIST_FAMILY="{identity["algorithm_id"]}"',
        f'-DNIST_PARAMETER="{identity["parameter_id"]}"',
        f'-DNIST_IMPLEMENTATION="{identity["implementation_id"]}"',
        f"-DNIST_GETTER={row['getter']}",
    ]
    args += [f"-I{path}" for path in [ROOT / "ngcc-pilot/include", *includes]]
    args += [str(HERE / "adapter.c"), *map(str, paths), "-o", row["module"]]
    command(args, RUNTIME / "logs" / f"{row['id']}-build.log")
    row.update(build_status="pass", module_sha256=sha256(Path(row["module"])), build_command=args)
    row["source_files"] = [{"path": str(path.relative_to(ROOT)), "sha256": sha256(path)} for path in paths]


def check(row: dict) -> None:
    exports = command(["nm", "-D", "--defined-only", row["module"]], RUNTIME / "logs" / f"{row['id']}-exports.log")
    names = [line.split()[-1] for line in exports.splitlines() if line.split()]
    if names != [row["getter"]]:
        raise RuntimeError(f"Unexpected exported symbols for {row['id']}: {names}")
    linkage = command(["readelf", "-d", row["module"]], RUNTIME / "logs" / f"{row['id']}-linkage.log")
    if any(name in linkage for name in ["libcrypto", "liboqs"]):
        raise RuntimeError("Reference module unexpectedly links another cryptographic implementation")
    openssl_name = row["oqs_algorithm"] if row["family"] in ["ML-KEM", "ML-DSA"] else row["id"].upper().replace("SLHDSA", "SLH-DSA")
    if row["family"] in ["Falcon", "HQC"]:
        openssl_name = "-"
    evidence = command([str(RUNTIME / "build/probe"), row["module"], row["getter"], openssl_name], RUNTIME / "logs" / f"{row['id']}-probe.log", timeout=240)
    result = json.loads(evidence)
    row.update(result)
    row["primitive_checks"] += ["only descriptor getter exported", "no libcrypto/liboqs fallback"]
    row.update(primitive_status="pass", tls_eligible=True, blocked_reason=None)


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "build"
    require_native_host()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("C builds and tests must run in WSL")
    prepare()
    native = ROOT / ".runtime/crypto/install"
    command(
        [
            "cc",
            "-std=c99",
            "-O2",
            f"-I{ROOT / 'ngcc-pilot/include'}",
            f"-I{native / 'include'}",
            str(HERE / "probe.c"),
            f"-L{native / 'lib'}",
            f"-Wl,-rpath,{native / 'lib'}",
            "-lcrypto",
            "-ldl",
            "-o",
            str(RUNTIME / "build/probe"),
        ],
        RUNTIME / "logs/probe-build.log",
    )
    rows = declarations()
    if action == "check" and REGISTRY.exists():
        recorded = {row["id"]: row for row in json.loads(REGISTRY.read_text(encoding="utf-8"))["algorithms"]}
        for row in rows:
            row.update(recorded.get(row["id"], {}))
    for row in rows:
        try:
            if action == "build":
                build(row)
            else:
                row.update(build_status="pass", module_sha256=sha256(Path(row["module"])))
            check(row)
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as error:
            row.update(primitive_status="blocked", tls_eligible=False, blocked_reason=str(error))
        REGISTRY.write_text(
            json.dumps(
                {"schema_version": 1, "policy": "Official Reference C; no optimized sources, assembly, runtime dispatch or ICCS; empty TLS application context", "algorithms": rows},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        sys.stdout.write(f"{row['id']}: {row['primitive_status']} {row.get('blocked_reason') or ''}\n")
        sys.stdout.flush()
    if any(row["primitive_status"] != "pass" for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
