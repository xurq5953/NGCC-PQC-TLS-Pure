"""Build additional unmodified official Reference C branches."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import argparse
import ctypes
import json
import sys
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402
from build import write  # noqa: E402
from extract_review import ROOTS, extract  # noqa: E402

RECIPES = {
    "MAMBA-Frost": (
        "mamba-frost-128-shake",
        "kem",
        "-DNGCC_FROST -DNIX -D_AMD64_ -D_REFERENCE_ -D_SHAKE128_FOR_A_ -DNO_OPENSSL -DFROST_U16_STREAMING_MATMUL",
        "Frost/src/frost128.c Frost/src/util.c common/sha3/fips202.c common/aes/aes_c.c",
        "kem_adapter.c",
    ),
    "FLIT": ("flit-128-fips202", "kem", "-DNGCC_FLIT -DKEM_MODE=128", "kem.c ntt.c poly.c decode.c packing.c reduce.c verify.c fips202.c symmetric-shake.c indcpa.c", "kem_adapter.c"),
    "PolarLAC": (
        "polarlac-128-shake",
        "kem",
        "-DBIT_USE_SHAKE=1 -DRL_KEM_USE_CONJ_NTT_REJECTION=0 -D_DEFAULT_SOURCE -pthread",
        "fips202.c symmetric.c sample.c poly.c pke.c polar.c ntt.c fft.c KEM_AlgorithmInstance.c",
        "pike_adapter.c",
    ),
    "MAMBA-Viper": (
        "mamba-viper-128-shake",
        "kem",
        "-DNGCC_VIPER -DVIPER_LEVEL=128 -DVIPER_USE_E8_CODEC=0",
        "viper.c viper_arith.c viper_message_codec.c viper_e8.c fips202.c verify.c kem.c",
        "kem_adapter.c",
    ),
    "Weaver": (
        "weaver-128-shake",
        "kem",
        "-DNGCC_WEAVER -DWEAVER_MODE=1 -DWEAVER_USE_SHAKE",
        "kem_cca.c indcpa.c polyvec.c poly.c ntt.c cbd.c reduce.c verify.c msgenc.c bch_high.c bch_low.c poly_invq.c symmetric-shake.c fips202.c",
        "kem_adapter.c",
    ),
    "Scloud+": (
        "scloudplus-128-shake",
        "kem",
        "-DNGCC_SCLOUD -DSCLOUDPLUS_FAMILY_SHAKE -DSCLOUDPLUS_TIER_REFERENCE -DSCLOUDPLUS_REF_FAMILY_SHAKE",
        "_shared/scloudplus_core/common/encode.c _shared/scloudplus_core/common/hash_aes_shake.c _shared/scloudplus_core/common/kem.c "
        "_shared/scloudplus_core/ref/matrix_reference.c _shared/scloudplus_core/ref/pack_reference.c _shared/scloudplus_core/common/pke.c "
        "_shared/scloudplus_core/common/sample.c _shared/scloudplus_core/common/util.c",
        "kem_adapter.c",
    ),
    "Phoenix": (
        "phoenix-shake-128f",
        "signature",
        "-DPARAMS=phoenix-shake-128f -DALLOW_DEEP_TREES",
        "address.c counter.c hash_shake.c fips202.c merkle.c octopus.c sign.c tfors.c thash_shake_simple.c utils.c utilsx1.c gwots.c gwotsx1.c",
        "phoenix_adapter.c",
    ),
    "Lore": ("lore-l1-shake", "kem", "-DLORE_LEVEL=1", "kem.c pke.c indcpa.c polyvec.c poly.c ntt.c sampler.c reduce.c symmetric-shake.c fips202.c toomcook.c verify.c bch_codec.c", "kem_adapter.c"),
    "DKEM": (
        "dkem-128-sha3",
        "kem",
        "-DNGCC_DKEM -DDKE_FORCE_SCALAR -DDKE_HASH=2 -DDKE_MODE=128 -DDKE_RANDOM=1",
        "dke_hash.c dke_utils.c dkecca.c dkecpa.c ntt.c packing.c poly.c polyvec.c random_sampling.c reduce.c verify.c",
        "kem_adapter.c",
    ),
    "QCTM": ("qctm-128", "kem", "-DNGCC_QCTM -fcommon", "keccak.c kem.c m2e.c permutation.c gf.c poly.c goppa.c seeded_keygen.c qctm128_kem_api.c decode.c roots.c", "kem_adapter.c"),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--algorithm")
    args = parser.parse_args()
    sources = json.loads((PILOT / "catalogue-index.json").read_text())
    previous = json.loads((HERE / "more-result.json").read_text()) if (HERE / "more-result.json").exists() else []
    results = {r["family"]: r for r in previous}
    for family, (ident, kind, flags, names, wrapper) in RECIPES.items():
        if args.algorithm and args.algorithm != family:
            continue
        row = dict(next(r for r in sources if r["family"] == family))
        source = extract(family)
        output = HERE / "build" / ident
        output.mkdir(parents=True, exist_ok=True)
        getter = "ngcc_" + ident.replace("-", "_") + "_get_v1"
        module = output / "adapter.so"
        archive_hash = harness.digest(PILOT / row["archive"])
        row.update(
            id=ident,
            kind=kind,
            getter=getter,
            module=module.relative_to(PILOT).as_posix(),
            archive_sha256=archive_hash,
            archive_size_bytes=(PILOT / row["archive"]).stat().st_size,
            reference_path=ROOTS[family],
            implementation="Reference",
            build_recipe="adapters/full_reference/more.py",
            hash_variant="Official SHAKE/SHA3 branch",
            parameter_set=ident,
            claimed_security_bits=None,
            nist_level=None,
            signature_length_mode="variable" if family == "Phoenix" else "fixed",
            build_status="not_run",
            primitive_status="not_run",
            tls_eligible=False,
        )
        implementation = "official-" + archive_hash[:16] + "-reference"
        export = output / "exports.map"
        export.write_text("{ global: " + getter + "; local: *; };\n")
        command = [
            "gcc",
            "-std=c11",
            "-O3",
            "-march=x86-64",
            "-mno-avx",
            "-fPIC",
            "-fvisibility=hidden",
            "-shared",
            "-Wl,-z,defs",
            "-Wl,--version-script=" + str(export),
            "-I" + str(PILOT / "include"),
            "-I" + str(source),
            *flags.split(),
            "-DNGCC_GETTER=" + getter,
            '-DNGCC_ALGORITHM="' + family + '"',
            '-DNGCC_PARAMETER="' + ident + '"',
            '-DNGCC_IMPLEMENTATION="' + implementation + '"',
            str(HERE / wrapper),
            str(HERE / "os_random.c"),
            *[str(source / name) for name in names.split()],
            "-lm",
            "-o",
            str(module),
        ]
        if family == "Scloud+":
            command += ["-I" + str(source / part) for part in ("Reference_Implementation/Scloudplus-128/kem", "_shared/scloudplus_core/include", "_shared/scloudplus_core/common", "_shared/api_pkc")]
            row["reference_path"] += "/Reference_Implementation/Scloudplus-128/kem (plus official _shared/scloudplus_core/ref and common)"
        if family == "MAMBA-Frost":
            command += ["-I" + str(source / part) for part in ("Frost/src", "common/sha3", "common/random", "common/aes")]
            row["reference_path"] += "/Frost (OPT_LEVEL=REFERENCE, USE_OPENSSL=FALSE, MATRIX_A_BACKEND=SHAKE128)"
        if family in {"Lore", "Weaver", "Scloud+", "FLIT", "MAMBA-Viper", "PolarLAC", "MAMBA-Frost"}:
            row["rejection"] = "implicit"
        proc = subprocess.run(command, capture_output=True, text=True, timeout=180)
        evidence = dict(
            command=command,
            cwd=str(HERE),
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            source_sha256={name: harness.digest(source / name) for name in names.split()},
            algorithm_modified=False,
        )
        row["build_status"] = "pass" if proc.returncode == 0 else "fail"
        row["build_evidence"] = (output / "build.json").relative_to(PILOT).as_posix()
        write(PILOT / row["build_evidence"], evidence)
        if proc.returncode:
            row.update(primitive_status="blocked", blocked_code="reference_build_failure", blocked_reason="官方 Reference 构建失败；详见构建证据，未修改算法核心。")
        else:
            lib = ctypes.CDLL(str(module))
            fn = getattr(lib, getter)
            fn.restype = ctypes.POINTER(harness.Algorithm)
            descriptor = fn().contents
            row["sizes"] = {k: int(getattr(descriptor, k)) for k in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
            row["descriptor_identity"] = {k: getattr(descriptor, k).decode() for k in ("algorithm_id", "parameter_id", "implementation_id")}
            row["module_sha256"] = harness.digest(module)
            item = output / "input.json"
            write(item, row)
            try:
                test = subprocess.run([sys.executable, str(HERE / "build.py"), "--one", str(item)], capture_output=True, text=True, timeout=180)
                evidence = dict(exit_code=test.returncode, stdout=test.stdout, stderr=test.stderr)
                if test.returncode == 0:
                    primitive = json.loads(test.stdout.split("NGCC_RESULT=")[-1])
                    evidence["primitive"] = primitive
                    row.update(primitive_status="pass", tls_eligible=primitive["tls_field_size_necessary_conditions"], primitive_checks=primitive["checks"])
                else:
                    row.update(primitive_status="fail", blocked_code="upstream_primitive_failure", blocked_reason="官方 Reference 原语检查失败，未修改算法核心。")
            except subprocess.TimeoutExpired:
                evidence = {"timeout_seconds": 180}
                row.update(primitive_status="blocked", blocked_code="primitive_timeout", blocked_reason="Reference 原语检查超过 180 秒，未通过当前实验验收。")
            row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
            write(PILOT / row["primitive_evidence"], evidence)
        results[family] = row
        write(HERE / "more-result.json", list(results.values()))
        print(family, row["primitive_status"], row.get("sizes"), flush=True)


if __name__ == "__main__":
    main()
