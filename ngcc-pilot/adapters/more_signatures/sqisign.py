"""Build SQIsign2D-push12's supplied ref target with a no-assembly GMP."""

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))
import ctypes
import json
import sys

from build import HERE, PILOT, extract, harness, write

from native import toolchain as subprocess
from native.platform_support import cmake_exports, target_definition


def main() -> None:
    family = "SQIsign2D-push12"
    reference = "Implementations/sqisign2d_lvl1"
    row = dict(next(row for row in json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"] if row["family"] == family))
    source = extract(row, reference)
    ident = "sqisign2d-push12-lvl1-shake"
    output = HERE / "build" / ident
    output.mkdir(parents=True, exist_ok=True)
    getter = "ngcc_" + ident.replace("-", "_") + "_get_v1"
    module = output / "cmake/adapter.so"
    gmp = HERE / "build/gmp-install"
    if not (gmp / "lib/libgmp.a").is_file():
        raise RuntimeError("Run the gmp recipe first; system GMP assembly is excluded")
    export = output / "exports.map"
    export.write_text("{ global: " + getter + "; local: *; };\n")
    implementation = "official-" + row["archive_sha256"][:16] + "-reference"
    row.update(
        id=ident,
        getter=getter,
        module=module.relative_to(PILOT).as_posix(),
        reference_path=reference,
        implementation="Reference",
        parameter_set="lvl1",
        hash_variant="official SHAKE non-ICCS",
        build_recipe="adapters/more_signatures/sqisign.py",
        nist_level=None,
        claimed_security_bits=None,
        signature_length_mode="fixed",
        build_status="not_run",
        primitive_status="not_run",
        tls_eligible=False,
    )
    (output / "CMakeLists.txt").write_text(f'''cmake_minimum_required(VERSION 3.16)
project(NGCCSQISignAdapter C)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
add_subdirectory("{source}" upstream)
add_library(adapter SHARED "{HERE / "adapter.c"}")
set_target_properties(adapter PROPERTIES PREFIX "" SUFFIX ".so" OUTPUT_NAME "adapter")
target_include_directories(adapter PRIVATE "{PILOT / "include"}")
target_compile_definitions(adapter PRIVATE NGCC_SQISIGN NGCC_GETTER={getter} NGCC_ALGORITHM="{family}"
  NGCC_PARAMETER="lvl1" NGCC_IMPLEMENTATION="{implementation}" {target_definition()} RADIX_64 TARGET_OS_UNIX)
target_link_libraries(adapter PRIVATE sqisign_lvl1)
{cmake_exports("adapter", export)}
''')
    configure = [
        "cmake",
        "-S",
        str(output),
        "-B",
        str(output / "cmake"),
        "-DSQISIGN_BUILD_TYPE=ref",
        "-DENABLE_ICCS_KAT=OFF",
        "-DENABLE_TESTS=OFF",
        "-DENABLE_GMP_BUILD=OFF",
        "-DCMAKE_BUILD_TYPE=Debug",
        "-DCMAKE_C_FLAGS=-O2 -march=x86-64 -mno-avx -mno-avx2 -mno-aes -mno-pclmul -fno-tree-vectorize -fno-tree-slp-vectorize -fvisibility=hidden",
        f"-DGMP={gmp / 'lib/libgmp.a'}",
        f"-DGMP_INCLUDE={gmp / 'include'}",
    ]
    records = []
    try:
        for command in [configure, ["cmake", "--build", str(output / "cmake"), "--target", "adapter", "-j4"]]:
            proc = subprocess.run(command, capture_output=True, text=True, timeout=600)
            records.append(dict(command=command, exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr))
            if proc.returncode:
                raise RuntimeError("reference_build_failure")
        row["build_status"] = "pass"
        lib = ctypes.CDLL(str(module))
        fn = getattr(lib, getter)
        fn.restype = ctypes.POINTER(harness.Algorithm)
        descriptor = fn().contents
        row["sizes"] = {key: int(getattr(descriptor, key)) for key in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
        row["descriptor_identity"] = {key: getattr(descriptor, key).decode() for key in ("algorithm_id", "parameter_id", "implementation_id")}
        row["module_sha256"] = harness.digest(module)
        item = output / "input.json"
        write(item, row)
        proc = subprocess.run([sys.executable, str(HERE / "build.py"), "--one", str(item)], capture_output=True, text=True, timeout=180)
        primitive = dict(exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        if proc.returncode:
            row.update(primitive_status="fail", blocked_code="upstream_primitive_failure", blocked_reason="官方 SQIsign Reference 原语检查失败；未修复算法或关闭断言。")
        else:
            test = json.loads(proc.stdout.split("NGCC_RESULT=")[-1])
            primitive["primitive"] = test
            row.update(primitive_status="pass", tls_eligible=test["tls_field_size_necessary_conditions"], primitive_checks=test["checks"], blocked_reason=None)
        row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
        write(PILOT / row["primitive_evidence"], primitive)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        row.update(primitive_status="blocked", blocked_code=str(error), blocked_reason="官方 Reference 构建或原语检查未通过；未修改算法逻辑。")
    row["build_evidence"] = (output / "build.json").relative_to(PILOT).as_posix()
    write(PILOT / row["build_evidence"], dict(commands=records, algorithm_modified=False, gmp_archive_sha256="fd4829912cddd12f84181c3451cc752be224643e87fac497b69edddadc49b4f2", gmp_assembly=False))
    destination = HERE / "result.json"
    results = {item["family"]: item for item in json.loads(destination.read_text())} if destination.exists() else {}
    results[family] = row
    write(destination, list(results.values()))
    print(f"{family}: {row['primitive_status']}", flush=True)


if __name__ == "__main__":
    main()
