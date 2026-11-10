"""Build QIMEN-PIKE's official reference SHAKE branch with an OS RNG bridge."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))

import ctypes
import json
import sys
from pathlib import Path

from build import write
from extract_review import ROOTS, extract

from native import toolchain as subprocess
from native.platform_support import target_definition

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402


def main() -> None:
    source = extract("QIMEN-PIKE")
    output = HERE / "build/pike-cmake"
    gmp = PILOT / "adapters/more_signatures/build/gmp-install"
    if not (gmp / "lib/libgmp.a").is_file():
        raise RuntimeError("Pure C GMP is required; run adapters/more_signatures/gmp.py first")
    row = dict(next(r for r in json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"] if r["family"] == "QIMEN-PIKE"))
    row.update(
        id="qimen-pike-1-shake",
        getter="ngcc_qimen_pike_1_shake_get_v1",
        module="adapters/full_reference/build/qimen-pike-1-shake.so",
        implementation="Reference",
        reference_path=ROOTS["QIMEN-PIKE"] + " (PIKE_BUILD_TYPE=ref)",
        parameter_set="NGCC-1-shake",
        claimed_security_bits=None,
        nist_level=None,
        hash_variant="PIKE_NGCC_XOF_BACKEND=shake",
        build_recipe="adapters/full_reference/pike.py",
        primitive_status="not_run",
        build_status="not_run",
        tls_eligible=False,
        rejection="explicit",
    )
    commands = [
        [
            "cmake",
            "-S",
            str(source),
            "-B",
            str(output),
            "-DENABLE_TESTS=OFF",
            "-DENABLE_NGCC_PIKE=OFF",
            "-DPIKE_BUILD_TYPE=ref",
            "-DPIKE_NGCC_XOF_BACKEND=shake",
            "-DENABLE_GMP_BUILD=OFF",
            "-DGMP=" + str(gmp / "lib/libgmp.a"),
            "-DGMP_INCLUDE=" + str(gmp / "include"),
            "-DCMAKE_C_FLAGS=-march=x86-64 -mno-avx -fPIC -fvisibility=hidden",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        ],
        ["cmake", "--build", str(output), "--target", "pike_pike_NGCC_1_compressed", "pike_common_sys", "-j2"],
    ]
    evidence = {"commands": [], "algorithm_modified": False, "gmp_assembly": False, "gmp_evidence": "adapters/more_signatures/build/gmp-configure.log"}
    try:
        for command in commands:
            proc = subprocess.run(command, capture_output=True, text=True, timeout=300)
            evidence["commands"].append(dict(command=command, exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr))
            if proc.returncode:
                raise RuntimeError("Official reference build failed")
        exports = output / "ngcc_exports.map"
        exports.write_text("{ global: " + row["getter"] + "; local: *; };\n")
        includes = ["src/ngcc/common", "src/pike/ref/pikex_compressed/include", "src/ec/ref/include", "src/gf/ref/include", "src/common/generic/include", "src/precomp/ref/NGCC_1/include", "include"]
        command = [
            "gcc",
            "-std=c11",
            "-O3",
            "-march=x86-64",
            "-mno-avx",
            "-fPIC",
            "-fvisibility=hidden",
            "-shared",
            "-pthread",
            "-D" + target_definition(),
            "-DRADIX_64",
            "-DTARGET_OS_UNIX",
            "-DNGCC_PIKE_LEVEL=1",
            "-DPIKE_XOF_BACKEND=1",
            '-DALGORITHM_INSTANCE="NGCC-1"',
            '-DNGCC_ALGORITHM="QIMEN-PIKE"',
            '-DNGCC_PARAMETER="NGCC-1-shake"',
            "-DNGCC_GETTER=" + row["getter"],
            '-DNGCC_IMPLEMENTATION="official-' + row["archive_sha256"][:16] + '-reference"',
            "-I" + str(PILOT / "include"),
            "-I" + str(gmp / "include"),
            *["-I" + str(source / path) for path in includes],
            str(HERE / "pike_adapter.c"),
            str(HERE / "pike_rng.c"),
            str(source / "src/ngcc/common/KEM_AlgorithmInstance.c"),
            "-Wl,--start-group",
            *[str(path) for path in sorted(output.rglob("*.a"))],
            "-Wl,--end-group",
            str(gmp / "lib/libgmp.a"),
            "-lm",
            "-Wl,-z,defs",
            "-Wl,--version-script=" + str(exports),
            "-o",
            str(PILOT / row["module"]),
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=180)
        evidence["commands"].append(dict(command=command, exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr))
        if proc.returncode:
            raise RuntimeError("Reference adapter link failed")
        row["build_status"] = "pass"
        lib = ctypes.CDLL(str(PILOT / row["module"]))
        getter = getattr(lib, row["getter"])
        getter.restype = ctypes.POINTER(harness.Algorithm)
        descriptor = getter().contents
        row["sizes"] = {k: int(getattr(descriptor, k)) for k in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
        row["descriptor_identity"] = {k: getattr(descriptor, k).decode() for k in ("algorithm_id", "parameter_id", "implementation_id")}
        row["module_sha256"] = harness.digest(PILOT / row["module"])
        item = output / "ngcc_input.json"
        write(item, row)
        proc = subprocess.run([sys.executable, str(HERE / "build.py"), "--one", str(item)], capture_output=True, text=True, timeout=180)
        evidence["primitive"] = dict(exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        if proc.returncode:
            row.update(primitive_status="fail", blocked_code="upstream_primitive_failure", blocked_reason="官方 Reference 原语检查失败；未修改算法核心。")
        else:
            result = json.loads(proc.stdout.split("NGCC_RESULT=")[-1])
            row.update(primitive_status="pass", tls_eligible=result["tls_field_size_necessary_conditions"], primitive_checks=result["checks"])
    except subprocess.TimeoutExpired:
        row.update(primitive_status="blocked", blocked_code="primitive_timeout", blocked_reason="官方 Reference 构建或原语检查超时；未修改算法核心。")
    except RuntimeError as error:
        row.update(build_status="fail", primitive_status="blocked", blocked_code="reference_build_failure", blocked_reason=str(error))
    row["build_evidence"] = "adapters/full_reference/evidence/qimen-pike.json"
    row["primitive_evidence"] = row["build_evidence"]
    write(PILOT / row["build_evidence"], evidence)
    write(HERE / "pike-result.json", [row])
    print(row["id"], row["primitive_status"], row.get("sizes"), flush=True)


if __name__ == "__main__":
    main()
