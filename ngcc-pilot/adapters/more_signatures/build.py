"""Compile exact official non-ICCS Reference sources and isolate primitive tests."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import argparse
import ctypes
import json
import sys
import zipfile
from pathlib import Path

from security_claims import apply_claim

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402 - The shared pilot ABI lives above this standalone build script.

SHAKE = "sha3/KeccakHash.c sha3/KeccakHashtimes4.c sha3/KeccakSponge.c sha3/KeccakSpongetimes4.c sha3/opt64/KeccakP-1600-opt64.c sha3/opt64/KeccakP-1600-times4-on1.c"
RECIPES = {
    "shuttle": {
        "id": "shuttle-128-sha3",
        "root": "Implementation codes and test vectors/Shuttle 算法实现源代码及测试向量/Implementations/Reference_Implementation/SHUTTLE-128",
        "flags": "-DSHUTTLE_MODE=128 -DSHA3_MODE",
        "includes": ["ntt/q15361n256"],
        "sources": "sign.c polyvec.c sampler.c sampler_u.c irs.c rounding.c packing.c poly.c poly_ntt.c reduce.c rans.c approx_exp.c approx_log.c symmetric.c fips202.c ntt/q15361n256/ntt_ref.c",
    },
    "GreatWall": {
        "id": "greatwall-128f-sha3",
        "root": "Implementations/Reference_Implementation/GreatWall128f",
        "flags": "-DNGCC_GREATWALL",
        "includes": [],
        "sources": (
            "api.c aes.c aes_impl.c block.c block_impl.c faest.c greatwall.c greatwall-128-matrix.c greatwall_impl.c hash.c "
            "KeccakHash.c KeccakP-1600-reference.c KeccakSponge.c owf_proof.c polynomials.c polynomials_impl.c prgs.c quicksilver.c "
            "small_vole.c transpose.c universal_hash.c util.c vector_com.c vole_check.c vole_commit.c"
        ),
    },
    "Rhyme": {
        "id": "rhyme-shake-128",
        "root": "Implementations and Test_Vectors/Implementations/Reference_Implementation/Rhyme-SHAKE/Rhyme-SHAKE-128",
        "flags": "-DRHYME_NO_AES -DRHYME_MODE=128",
        "includes": ["include", "src/keygen"],
        "sources": (
            "src/poly.c src/ntt.c src/ntt_tables.c src/sampler.c src/encoding.c src/packing.c src/sign.c src/zpntt.c "
            "src/symmetric-shake.c src/fips202.c rhyme_xof.c src/keygen/kg_main.c src/keygen/kg_solver.c src/keygen/kg_zint.c "
            "src/keygen/kg_ntt.c src/keygen/kg_primes.c"
        ),
    },
    "Lynxer": {
        "id": "lynxer-160f-shake",
        "root": "Implementations/Reference_Implementation/Lynxer-160f",
        "flags": "-DNGCC_SIG_API -DWITH_KECCAK_X4",
        "includes": ["sha3", "sha3/opt64"],
        "sources": "bavc.c enc.c prg.c fields.c instances.c lynx_matrices.c quicksilver.c owf.c random_oracle.c tccr.c universal_hashing.c utils.c voleith_impl.c vole.c SIG_AlgorithmInstance.c "
        + SHAKE,
    },
    "ReSolveD-alpha": {
        "id": "resolved-alpha-160f-shake",
        "root": "Implementations/Reference_Implementation/ReSolveD-alpha-160f",
        "flags": "-DNGCC_SIG_API -DWITH_KECCAK_X4",
        "includes": ["sha3", "sha3/opt64"],
        "sources": "bavc.c enc.c prg.c fields.c instances.c quicksilver.c rsd.c random_oracle.c tccr.c universal_hashing.c utils.c voleith_impl.c vole.c SIG_AlgorithmInstance.c " + SHAKE,
    },
}


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def extract(row: dict, reference: str) -> Path:
    archive_path = PILOT / row["archive"]
    if harness.digest(archive_path) != row["archive_sha256"]:
        raise RuntimeError("Official ZIP SHA256 mismatch")
    destination = HERE / "upstream" / row["family"]
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            if not member.filename.startswith(reference + "/"):
                continue
            if not (destination / member.filename).resolve().is_relative_to(destination.resolve()):
                raise RuntimeError("Unsafe official ZIP path")
            archive.extract(member, destination)
    return destination / reference


def build(row: dict, recipe: dict) -> dict:
    source = extract(row, recipe["root"])
    ident = recipe["id"]
    output = HERE / "build" / ident
    output.mkdir(parents=True, exist_ok=True)
    getter = "ngcc_" + ident.replace("-", "_") + "_get_v1"
    module = output / "adapter.so"
    implementation = "official-" + row["archive_sha256"][:16] + "-reference"
    row.update(
        id=ident,
        getter=getter,
        module=module.relative_to(PILOT).as_posix(),
        reference_path=recipe["root"],
        implementation="Reference",
        build_recipe="adapters/more_signatures/build.py",
        hash_variant="Official non-ICCS SHAKE/SHA3",
        parameter_set=ident,
        claimed_security_bits=None,
        nist_level=None,
        signature_length_mode="variable" if row["family"] == "Rhyme" else "fixed",
        build_status="not_run",
        primitive_status="not_run",
        tls_eligible=False,
    )
    apply_claim(row)
    export = output / "exports.map"
    export.write_text("{ global: " + getter + "; local: *; };\n")
    command = [
        "gcc",
        "-std=c11",
        "-O2",
        "-march=x86-64",
        "-mno-avx",
        "-mno-avx2",
        "-mno-aes",
        "-mno-pclmul",
        "-fno-tree-vectorize",
        "-fno-tree-slp-vectorize",
        "-fPIC",
        "-fvisibility=hidden",
        "-shared",
        "-Wl,-z,defs",
        "-Wl,--version-script=" + str(export),
        "-I" + str(PILOT / "include"),
        "-I" + str(source),
    ]
    command += ["-I" + str(source / inc) for inc in recipe["includes"]]
    command += recipe["flags"].split()
    command += ["-DNGCC_GETTER=" + getter, '-DNGCC_ALGORITHM="' + row["family"] + '"', '-DNGCC_PARAMETER="' + ident + '"', '-DNGCC_IMPLEMENTATION="' + implementation + '"']
    command += [str(HERE / "adapter.c"), str(HERE / "os_random.c"), *[str(source / name) for name in recipe["sources"].split()], "-lm", "-o", str(module)]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=180)
    row["build_evidence"] = (output / "build.json").relative_to(PILOT).as_posix()
    write(
        PILOT / row["build_evidence"],
        dict(
            command=command,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            source_sha256={name: harness.digest(source / name) for name in recipe["sources"].split()},
            algorithm_modified=False,
        ),
    )
    row["build_status"] = "pass" if proc.returncode == 0 else "fail"
    if proc.returncode:
        row.update(primitive_status="blocked", blocked_code="reference_build_failure", blocked_reason="官方 Reference 构建失败；未修改算法核心，详见构建记录。")
        return row
    lib = ctypes.CDLL(str(module))
    fn = getattr(lib, getter)
    fn.restype = ctypes.POINTER(harness.Algorithm)
    descriptor = fn().contents
    row["sizes"] = {key: int(getattr(descriptor, key)) for key in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
    row["descriptor_identity"] = {key: getattr(descriptor, key).decode() for key in ("algorithm_id", "parameter_id", "implementation_id")}
    row["module_sha256"] = harness.digest(module)
    item = output / "input.json"
    write(item, row)
    try:
        proc = subprocess.run([sys.executable, str(HERE / "build.py"), "--one", str(item)], capture_output=True, text=True, timeout=180)
        evidence = dict(exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        if proc.returncode == 0:
            primitive = json.loads(proc.stdout.split("NGCC_RESULT=")[-1])
            evidence["primitive"] = primitive
            row.update(primitive_status="pass", tls_eligible=primitive["tls_field_size_necessary_conditions"], primitive_checks=primitive["checks"], blocked_reason=None)
        else:
            row.update(primitive_status="fail", blocked_code="upstream_primitive_failure", blocked_reason="官方 Reference 原语验证失败；未修改算法核心。")
    except subprocess.TimeoutExpired:
        evidence = {"timeout_seconds": 180}
        row.update(primitive_status="blocked", blocked_code="primitive_timeout", blocked_reason="Reference 原语验证超过 180 秒。")
    row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
    write(PILOT / row["primitive_evidence"], evidence)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--algorithm", default="all")
    parser.add_argument("--one")
    args = parser.parse_args()
    if args.one:
        print("NGCC_RESULT=" + json.dumps(harness.primitive(json.loads(Path(args.one).read_text()))))
        return
    sources = json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"]
    destination = HERE / "result.json"
    results = {row["family"]: row for row in json.loads(destination.read_text())} if destination.exists() else {}
    for family, recipe in RECIPES.items():
        if args.algorithm not in ["all", family]:
            continue
        row = dict(next(row for row in sources if row["family"] == family))
        row = build(row, recipe)
        results[family] = row
        write(destination, list(results.values()))
        print(f"{family}: {row['primitive_status']} {row.get('sizes', {})}", flush=True)


if __name__ == "__main__":
    main()
