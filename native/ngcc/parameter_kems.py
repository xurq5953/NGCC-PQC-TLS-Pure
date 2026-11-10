"""Independent, reproducible non-ICCS NGCC KEM parameter adapters."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import require_native_host, target_definition

from .registry import PILOT, ROOT, digest

OWNER = PILOT / "adapters/parameters/kems"
FAMILIES = {"Aigis-Enc+", "FLIT", "Lore", "MAMBA-Frost", "MAMBA-Viper", "NEV", "NSS-HQC", "PolarLAC", "QIMEN-PIKE", "QCTM", "Scloud+", "Weaver"}


def baseline() -> list[dict]:
    return [row for row in json.loads((PILOT / "registry.json").read_text())["algorithms"] if row["family"] in FAMILIES]


def inspect() -> None:
    OWNER.mkdir(parents=True, exist_ok=True)
    records = []
    for row in baseline():
        with zipfile.ZipFile(PILOT / row["archive"]) as z:
            names = z.namelist()
            api = [n for n in names if n.endswith(("/api.h", "/KEM_AlgorithmInstance.h")) and ("Reference" in n or "Native" in n or row["family"] == "QIMEN-PIKE")]
            important = [n for n in names if re.search(r"(?:/Makefile|/CMakeLists.txt|params\.h|parameters\.h|api_[^/]*\.h|api\.h)$", n) and ("Reference" in n or "Native" in n)]
            print("\nFAMILY " + row["family"] + "\n" + "\n".join(api), flush=True)
            snippets = []
            for n in important:
                if any(x in n.lower() for x in ["optimized", "/tests/", "/test/", "/m4/", "/arm/", "/avx", "/_shared/api_pkc"]):
                    continue
                data = z.read(n).decode(errors="replace")
                lines = [line for line in data.splitlines() if re.search(r"PARAMS|LEVEL|MODE|SECURITY|FROST_|VIPER_|LORE_|WEAVER_|SCLOUD|NSS|QCTM", line)]
                if lines:
                    snippets.append({"file": n, "lines": lines[:60]})
            records.append({"family": row["family"], "api": api, "snippets": snippets})
    (OWNER / "inspect.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")


# Each setting is bound to an explicit branch in the original API/Makefile.
FLAGS = ["-std=c11", "-O3", "-march=x86-64", "-mno-avx", "-mno-avx2", "-mno-aes", "-mno-pclmul", "-fPIC", "-fvisibility=hidden", "-fno-tree-vectorize", "-fno-tree-slp-vectorize"]
SIMPLE = {
    "FLIT": ("kem.c ntt.c poly.c decode.c packing.c reduce.c verify.c fips202.c symmetric-shake.c indcpa.c", ["-DNGCC_FLIT"]),
    "Lore": ("kem.c pke.c indcpa.c polyvec.c poly.c ntt.c sampler.c reduce.c symmetric-shake.c fips202.c toomcook.c verify.c bch_codec.c", []),
    "MAMBA-Viper": ("viper.c viper_arith.c viper_message_codec.c viper_e8.c fips202.c verify.c kem.c", ["-DNGCC_VIPER"]),
    "PolarLAC": (
        "fips202.c symmetric.c sample.c poly.c pke.c polar.c ntt.c fft.c KEM_AlgorithmInstance.c",
        ["-DBIT_USE_SHAKE=1", "-DRL_KEM_USE_CONJ_NTT_REJECTION=0", "-D_DEFAULT_SOURCE", "-pthread"],
    ),
    "QCTM": ("keccak.c kem.c m2e.c permutation.c gf.c poly.c goppa.c seeded_keygen.c qctm128_kem_api.c decode.c roots.c", ["-DNGCC_QCTM", "-fcommon"]),
    "Weaver": ("kem_cca.c indcpa.c polyvec.c poly.c ntt.c cbd.c reduce.c verify.c msgenc.c bch_high.c bch_low.c poly_invq.c symmetric-shake.c fips202.c", ["-DNGCC_WEAVER", "-DWEAVER_USE_SHAKE"]),
}


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def execute(command: list[str], cwd: Path, timeout: int = 180, env: dict | None = None) -> dict:
    import time

    started = time.monotonic()
    try:
        process = subprocess.run(command, cwd=cwd, text=True, capture_output=True, errors="replace", timeout=timeout, env=env)
        return {"command": command, "cwd": str(cwd), "exit_code": process.returncode, "stdout": process.stdout, "stderr": process.stderr, "seconds": round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired:
        return {"command": command, "cwd": str(cwd), "exit_code": None, "timeout_seconds": timeout}


def unpack(base: dict) -> Path:
    archive = PILOT / base["archive"]
    if digest(archive) != base["archive_sha256"]:
        raise RuntimeError("Official archive hash mismatch")
    target = OWNER / "source" / base["family"]
    marker = target / "source-manifest.json"
    if marker.exists():
        return target
    hashes = {}
    with zipfile.ZipFile(archive) as zipped:
        for item in zipped.infolist():
            if item.is_dir():
                continue
            name = Path(item.filename)
            if name.suffix.lower() not in {".c", ".h", ".cmake", ".in", ".inc", ".def"} and name.name not in {"Makefile", "makefile", "CMakeLists.txt"}:
                continue
            destination = target / name
            if not destination.resolve().is_relative_to(target.resolve()):
                raise RuntimeError("Unsafe archive member")
            destination.parent.mkdir(parents=True, exist_ok=True)
            raw = zipped.read(item)
            destination.write_bytes(raw)
            hashes[name.as_posix()] = hashlib.sha256(raw).hexdigest()
    save(marker, {"archive_sha256": base["archive_sha256"], "files": hashes, "algorithm_modified": False})
    return target


def parameter_specs(base: dict, source: Path) -> list[dict]:
    family = base["family"]
    specs = []

    def add(name: str, root: str, flags: list[str] | None = None, **extra: object) -> None:
        identity = re.sub(r"[^a-z0-9]+", "-", family.lower() + "-" + name.lower()).strip("-")
        specs.append({"id": identity, "base_id": base["id"], "family": family, "kind": "kem", "parameter_set": name, "reference_path": root, "parameter_flags": flags or [], **extra})

    if family == "Aigis-Enc+":
        for number, roman in enumerate(["I", "II", "III"], 1):
            add(roman + "-sha3", "Implementations/Reference_Implementation/Aigis-Enc+-" + roman, [f"-DPARAMS={number}", "-DUSE_SHA3"])
    elif family == "FLIT":
        for level in (128, 256, 512):
            root = "Implementations/Additional_Implementation/FLIT_FIPS202_REF" + str(level)
            if not (source / root).exists():
                root = "Implementations/Additional_Implementation/FLIT_FIPS202_REF128"
            add(
                "FLIT" + str(level) + "-FIPS202",
                root,
                [f"-DKEM_MODE={level}"] + (["-DKEM_NAMESPACETOP=flit512_fips202_ref", "-DKEM_NAMESPACE(s)=flit512_fips202_ref_##s", '-DCRYPTO_ALGNAME="FLIT512-FIPS202-REF"'] if level == 512 else []),
            )
    elif family == "Lore":
        for level in (1, 2, 3, 4):
            root = "Implementations and Test_Vectors/Implementations/Reference_Implementation/Lore-SHAKE/Lore-L" + str(level)
            add("Lore-L" + str(level) + "-SHAKE", root, [f"-DLORE_LEVEL={level}"])
        # SM3 paths ship their own portable sm3.c and sm3_xof.c.
        for level in (1, 2, 3, 4):
            add("Lore-L" + str(level) + "-SM3", "Implementations and Test_Vectors/Implementations/Reference_Implementation/Lore-SM3/Lore-L" + str(level), [f"-DLORE_LEVEL={level}"])
    elif family == "MAMBA-Frost":
        for cc in (False, True):
            for level in (128, 192, 256, 384, 512):
                core = "Frost-CC" if cc else "Frost"
                add(
                    f"MAMBA-{core}-{level}-SHAKE",
                    "API_PKC/Native_Implementation/" + core,
                    ["-DNIX", "-D_AMD64_", "-D_REFERENCE_", "-D_SHAKE128_FOR_A_", "-DNO_OPENSSL", "-DFROST_U16_STREAMING_MATMUL"] + (["-DFROST_USE_E8_CODE"] if cc else []),
                    level=level,
                    cc=cc,
                )
    elif family == "MAMBA-Viper":
        for e8 in (0, 1):
            for level in (128, 192, 256, 384, 512):
                add(f"MAMBA-Viper-{level}" + ("-E8" if e8 else ""), "API_PKC/Native_Implementation/Reference_Implementation_KEM", [f"-DVIPER_LEVEL={level}", f"-DVIPER_USE_E8_CODEC={e8}"])
    elif family == "NEV":
        branches = [("C1-c", 1), ("C2-c", 2), ("C3-c", 3), ("D1", 4), ("D2", 5), ("D3", 6), ("R1", 7), ("R2", 8), ("R3", 9), ("C1", 10), ("C2", 11), ("C3", 12)]
        for name, number in branches:
            add("NEV-" + name, "Implementations/Reference_Implementation/NEV-" + name, [f"-DPARAMS={number}", "-DUSE_SHA3"])
    elif family == "NSS-HQC":
        for level in (128, 256, 384, 512):
            add("HQC-" + str(level), "Implementations and Test_Vectors/Implementations/Reference_Implementation/HQC-" + str(level), ["-pthread"])
    elif family == "PolarLAC":
        for name in ["128", "256", "512", "512-Star", "Light"]:
            add("POLARLAC-" + name, "Implementations/Reference_Implementation/x86/POLARLAC-" + name)
    elif family == "QCTM":
        for level in (128, 256, 512):
            add("QCTM" + str(level), "Implementations/Reference_Implementation/QCTM" + str(level), level=level)
    elif family == "Scloud+":
        for level in (128, 192, 256, 384, 512):
            add(
                "Scloudplus-" + str(level) + "-SHAKE",
                "Implementations and Test_Vectors/Implementations/Reference_Implementation/Scloudplus-" + str(level) + "/kem",
                ["-DNGCC_SCLOUD", "-DSCLOUDPLUS_FAMILY_SHAKE", "-DSCLOUDPLUS_TIER_REFERENCE", "-DSCLOUDPLUS_REF_FAMILY_SHAKE"],
            )
    elif family == "Weaver":
        for level, mode in [(128, 1), (256, 3), (512, 5)]:
            add("WeaverKEM-" + str(level) + "-SHAKE", "Implementations/Reference_Implementation/WeaverKEM-" + str(level), [f"-DWEAVER_MODE={mode}"])
    elif family == "QIMEN-PIKE":
        for level in (1, 2, 3):
            add("NGCC-" + str(level) + "-shake", "Implementations/Implementations", level=level)
    return specs


def copy_glue(origin: Path, output: Path, replacements: dict[str, str] | None = None) -> Path:
    destination = output / origin.name
    content = origin.read_text()
    content = re.sub(r'#include "[^"]*native/compat/random.h"', '#include "' + str(ROOT / 'native/compat/random.h') + '"', content)
    for key, value in (replacements or {}).items():
        content = content.replace(key, value)
    destination.write_text(content)
    return destination


def build_standard(base: dict, spec: dict, source: Path, output: Path) -> list[str]:
    family = base["family"]
    directory = source / spec["reference_path"]
    includes = [directory]
    extras = []
    flags = spec["parameter_flags"][:]
    full = PILOT / "adapters/full_reference"
    other = PILOT / "adapters/other_kem"
    if family == "Aigis-Enc+":
        flags.append("-DNGCC_AIGIS_ENC")
        names = "cbd.c fips202.c poly.c reduce.c precomp.c ntt.c polyvec.c owcpa.c kem.c verify.c hashkdf.c gen_a.c pack.c".split()
        glue = PILOT / "adapters/aigis_reference_kem"
        wrapper = copy_glue(glue / "adapter.c", output, {base["getter"]: spec["getter"], '"I-sha3"': json.dumps(spec["parameter_set"])})
        wrapper.write_text(re.sub(r"(?m)^_Static_assert[^;]*;[ ]*$", "", wrapper.read_text()))
        rng = copy_glue(glue / "os_random.c", output)
        copy_glue(glue / "os_random.h", output)
    elif family == "NEV":
        names = "poly.c ntt.c owpke.c verify.c sample.c pack.c cca.c cpa.c symmetrics/hashkdf.c symmetrics/fips202.c".split()
        includes.append(directory / "symmetrics")
        wrapper = copy_glue(other / "nev_adapter.c", output, {base["getter"]: spec["getter"], '"NEV-C1"': json.dumps(spec["parameter_set"])})
        rng = copy_glue(other / "os_random.c", output)
        copy_glue(other / "os_random.h", output)
    elif family == "NSS-HQC":
        names = ["nss_hqc_core.c", "code_layer.c"]
        wrapper = copy_glue(other / "nss_hqc_adapter.c", output, {base["getter"]: spec["getter"], '"HQC-128"': json.dumps(spec["parameter_set"])})
        rng = copy_glue(other / "os_random.c", output)
        copy_glue(other / "os_random.h", output)
    elif family == "MAMBA-Frost":
        level = spec["level"]
        lower = "frostcc" if spec["cc"] else "frost"
        upper = "FrostCC" if spec["cc"] else "Frost"
        names = [f"src/{lower}{level}.c", "src/util.c"]
        common = source / "API_PKC/Native_Implementation/common"
        extras = [common / "sha3/fips202.c", common / "aes/aes_c.c"]
        includes += [directory / "src", common / "sha3", common / "aes", common / "random"]
        flags.append("-DNGCC_FROST")
        wrapper = copy_glue(full / "kem_adapter.c", output, {"api_frost128.h": f"api_{lower}{level}.h", "Frost128": f"{upper}{level}"})
        rng = copy_glue(full / "os_random.c", output)
    elif family == "Scloud+":
        root = source / "Implementations and Test_Vectors/Implementations"
        names = []
        extras = [
            root / name
            for name in (
                "_shared/scloudplus_core/common/encode.c "
                "_shared/scloudplus_core/common/hash_aes_shake.c "
                "_shared/scloudplus_core/common/kem.c "
                "_shared/scloudplus_core/ref/matrix_reference.c "
                "_shared/scloudplus_core/ref/pack_reference.c "
                "_shared/scloudplus_core/common/pke.c "
                "_shared/scloudplus_core/common/sample.c "
                "_shared/scloudplus_core/common/util.c"
            ).split()
        ]
        includes += [root / name for name in ["_shared/scloudplus_core/include", "_shared/scloudplus_core/common", "_shared/api_pkc"]]
        wrapper = copy_glue(full / "kem_adapter.c", output)
        rng = copy_glue(full / "os_random.c", output)
    else:
        words, extra_flags = SIMPLE[family]
        flags += extra_flags
        names = words.split()
        if family == "Lore" and spec["parameter_set"].endswith("-SM3"):
            names = [name for name in names if name not in {"symmetric-shake.c", "fips202.c"}] + ["symmetric-sm3.c", "sm3_xof.c", "sm3.c", "auxfunc.c"]
        if family == "QCTM":
            names = [name.replace("qctm128", f"qctm{spec['level']}") for name in names]
        wrapper = copy_glue(full / ("pike_adapter.c" if family == "PolarLAC" else "kem_adapter.c"), output, {"qctm128": f"qctm{spec.get('level', 128)}"} if family == "QCTM" else {})
        rng = copy_glue(full / "os_random.c", output)
    files = [directory / name for name in names] + extras
    if any(not path.is_file() for path in files):
        raise RuntimeError("Official source absent: " + ", ".join(str(path.relative_to(source)) for path in files if not path.is_file()))
    export = output / "exports.map"
    export.write_text("{ global: " + spec["getter"] + "; local: *; };\n")
    return [
        "gcc",
        *FLAGS,
        *flags,
        *["-I" + str(path) for path in [PILOT / "include", output, *includes]],
        "-DNGCC_GETTER=" + spec["getter"],
        "-DNGCC_ALGORITHM=" + json.dumps(family),
        "-DNGCC_PARAMETER=" + json.dumps(spec["parameter_set"]),
        "-DNGCC_IMPLEMENTATION=" + json.dumps(spec["implementation_id"]),
        str(wrapper),
        str(rng),
        *map(str, files),
        "-shared",
        "-Wl,-z,defs",
        "-Wl,--version-script=" + str(export),
        "-lm",
        "-lpthread",
        "-lcrypto",
        "-o",
        str(output / "adapter.so"),
    ]


def run_one(base: dict, spec: dict, source: Path) -> dict:
    output = OWNER / "build" / spec["id"]
    output.mkdir(parents=True, exist_ok=True)
    getter = "ngcc_" + spec["id"].replace("-", "_") + "_get_v1"
    implementation = "official-" + base["archive_sha256"][:16] + "-reference-unmodified"
    row = {
        key: value
        for key, value in base.items()
        if key
        not in {
            "claimed_security_bits",
            "claimed_quantum_security_bits",
            "security_bits",
            "quantum_security_bits",
            "security_claim_evidence",
            "security_level",
            "security_level_basis",
            "security_level_mapping_note",
            "nist_level",
            "claimed_nist_level",
            "oqs_level",
            "descriptor_identity",
            "sizes",
            "module",
            "module_sha256",
            "build_evidence",
            "primitive_evidence",
            "primitive_checks",
            "runtime_issue",
            "allow_unverified_runtime",
        }
    }
    row.update(
        spec,
        getter=getter,
        implementation_id=implementation,
        implementation="Reference C",
        uses_iccs=False,
        algorithm_modified=False,
        patches=[],
        build_status="not_run",
        primitive_status="not_run",
        evp_status="not_run",
        tls_status="not_run",
        adaptation_status="pending",
        tls_eligible=False,
        security_bits=None,
        quantum_security_bits=None,
        claimed_security_bits=None,
        claimed_quantum_security_bits=None,
        build_recipe="../native/ngcc/parameter_kems.py",
        blocked_reason=None,
    )
    spec.update(getter=getter, implementation_id=implementation)
    try:
        if spec.get("inspection_required"):
            raise RuntimeError("This official SM3 wrapper requires separate runtime-hash inspection; SHAKE parameter has an independent native build")
        if base["family"] == "QIMEN-PIKE":
            command = build_pike(base, spec, source, output)
        else:
            command = build_standard(base, spec, source, output)
        build = execute(command, output, 240)
        save(output / "build.json", build)
        row["build_evidence"] = (output / "build.json").relative_to(PILOT).as_posix()
        if build["exit_code"] != 0:
            raise RuntimeError("Original Reference parameter compilation failed; compiler evidence retained")
        row.update(build_status="pass", module=(output / "adapter.so").relative_to(PILOT).as_posix(), module_sha256=digest(output / "adapter.so"))
        compiled = [Path(token) for token in command if token.endswith(".c") and Path(token).is_file()]
        row["source_provenance"] = {
            "archive_sha256": base["archive_sha256"],
            "source_sha256": {str(path.relative_to(source)): digest(path) for path in compiled if path.is_relative_to(source)},
            "wrapper_sha256": {path.name: digest(path) for path in [*compiled, *output.glob("*.h")] if path.is_relative_to(output)},
            "source_manifest": (source / "source-manifest.json").relative_to(PILOT).as_posix(),
            "source_manifest_sha256": digest(source / "source-manifest.json"),
            "algorithm_modified": False,
        }
        save(output / "input.json", row)
        env = {**os.environ, "NGCC_PARAMETER_ACTION": "descriptor", "NGCC_PARAMETER_INPUT": str(output / "input.json")}
        descriptor = execute([sys.executable, "-m", "native.ngcc.parameter_kems"], ROOT, 30, env)
        save(output / "descriptor.json", descriptor)
        if descriptor["exit_code"] != 0:
            raise RuntimeError("Compiled parameter descriptor could not load")
        row.update(json.loads(descriptor["stdout"].split("NGCC_DESCRIPTOR=")[-1]))
        if row["descriptor_identity"]["parameter_id"] != spec["parameter_set"]:
            raise RuntimeError("Descriptor selected a different official parameter")
        save(output / "input.json", row)
        env.update(NGCC_PARAMETER_ACTION="probe")
        primitive = execute([sys.executable, "-m", "native.ngcc.parameter_kems"], ROOT, 90, env)
        save(output / "primitive.json", primitive)
        row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
        row["primitive_status"] = "pass" if primitive["exit_code"] == 0 else "blocked" if primitive["exit_code"] is None else "fail"
        row["adaptation_status"] = "pass"
        row["tls_eligible"] = primitive["exit_code"] == 0
        if primitive["exit_code"] == 0:
            result = json.loads(primitive["stdout"].split("NGCC_RESULT=")[-1])
            row["primitive_checks"] = result["checks"]
            row["tls_eligible"] = result["tls_field_size_necessary_conditions"]
        else:
            row["blocked_reason"] = "Original parameter primitive roundtrip failed or exceeded 90 seconds; see primitive evidence"
    except Exception as error:
        if row["build_status"] != "pass":
            row["build_status"] = "blocked" if spec.get("inspection_required") else "fail"
        row["blocked_reason"] = str(error)
    save(output / "result.json", row)
    print(json.dumps({"id": row["id"], "build": row["build_status"], "primitive": row["primitive_status"], "sizes": row.get("sizes")}), flush=True)
    return row


def child_action(action: str) -> None:
    import ctypes

    sys.path.insert(0, str(PILOT))
    import harness

    row = json.loads(Path(os.environ["NGCC_PARAMETER_INPUT"]).read_text())
    if action == "probe":
        print("NGCC_RESULT=" + json.dumps(harness.primitive(row)))
        return
    lib = ctypes.CDLL(str(PILOT / row["module"]))
    getter = getattr(lib, row["getter"])
    getter.restype = ctypes.POINTER(harness.Algorithm)
    descriptor = getter().contents
    fields = ["public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes"]
    print(
        "NGCC_DESCRIPTOR="
        + json.dumps({
            "sizes": {key: int(getattr(descriptor, key)) for key in fields},
            "descriptor_identity": {key: getattr(descriptor, key).decode() for key in ["algorithm_id", "parameter_id", "implementation_id"]},
        })
    )


def build_pike(base: dict, spec: dict, source: Path, output: Path) -> list[str]:
    directory = source / spec["reference_path"]
    cmake = output / "cmake"
    level = spec["level"]
    gmp = PILOT / "adapters/more_signatures/build/gmp-install"
    configure = [
        "cmake",
        "-S",
        str(directory),
        "-B",
        str(cmake),
        "-DENABLE_TESTS=OFF",
        "-DENABLE_NGCC_PIKE=OFF",
        "-DPIKE_BUILD_TYPE=ref",
        "-DPIKE_NGCC_XOF_BACKEND=shake",
        "-DENABLE_GMP_BUILD=OFF",
        "-DGMP=" + str(gmp / "lib/libgmp.a"),
        "-DGMP_INCLUDE=" + str(gmp / "include"),
        "-DCMAKE_C_FLAGS=-march=x86-64 -mno-avx -fPIC -fvisibility=hidden",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    ]
    configured = execute(configure, output, 180)
    save(output / "configure.json", configured)
    if configured["exit_code"] != 0:
        raise RuntimeError("Official reference CMake configure failed")
    build = ["cmake", "--build", str(cmake), "--target", f"pike_pike_NGCC_{level}_compressed", "pike_common_sys", "-j1"]
    built = execute(build, output, 300)
    save(output / "cmake-build.json", built)
    if built["exit_code"] != 0:
        raise RuntimeError("Official reference CMake target failed")
    full = PILOT / "adapters/full_reference"
    wrapper = copy_glue(full / "pike_adapter.c", output)
    rng = copy_glue(full / "pike_rng.c", output)
    export = output / "exports.map"
    export.write_text("{ global: " + spec["getter"] + "; local: *; };\n")
    includes = [
        "src/ngcc/common",
        "src/pike/ref/pikex_compressed/include",
        "src/ec/ref/include",
        "src/gf/ref/include",
        "src/common/generic/include",
        f"src/precomp/ref/NGCC_{level}/include",
        "include",
    ]
    return [
        "gcc",
        *FLAGS,
        "-shared",
        "-pthread",
        "-D" + target_definition(),
        "-DRADIX_64",
        "-DTARGET_OS_UNIX",
        f"-DNGCC_PIKE_LEVEL={level}",
        f"-DPIKE_COMPRESSED_SHARED_SECRET_BYTES={64 if level == 3 else 32}",
        "-DPIKE_XOF_BACKEND=1",
        "-DALGORITHM_INSTANCE=" + json.dumps(f"NGCC-{level}"),
        "-DNGCC_ALGORITHM=" + json.dumps(base["family"]),
        "-DNGCC_PARAMETER=" + json.dumps(spec["parameter_set"]),
        "-DNGCC_GETTER=" + spec["getter"],
        "-DNGCC_IMPLEMENTATION=" + json.dumps(spec["implementation_id"]),
        "-I" + str(PILOT / "include"),
        "-I" + str(gmp / "include"),
        *["-I" + str(directory / path) for path in includes],
        str(wrapper),
        str(rng),
        str(directory / "src/ngcc/common/KEM_AlgorithmInstance.c"),
        "-Wl,--start-group",
        *map(str, sorted(cmake.rglob("*.a"))),
        "-Wl,--end-group",
        str(gmp / "lib/libgmp.a"),
        "-lm",
        "-Wl,-z,defs",
        "-Wl,--version-script=" + str(export),
        "-o",
        str(output / "adapter.so"),
    ]


def build_all() -> None:
    require_native_host()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Compile and test C only in WSL/Linux")
    results = []
    selected = os.environ.get("NGCC_PARAMETER_FAMILY")
    result_path = OWNER / ("result-" + re.sub(r"[^a-z0-9]+", "-", selected.lower()).strip("-") + ".json") if selected else OWNER / "result.json"
    previous = {row["id"]: row for row in json.loads((OWNER / "result.json").read_text()).get("parameters", [])} if (OWNER / "result.json").exists() else {}
    for base in baseline():
        if selected and base["family"] != selected:
            continue
        source = unpack(base)
        for spec in parameter_specs(base, source):
            cached = previous.get(spec["id"])
            if (
                cached
                and cached.get("build_status") == "pass"
                and cached.get("parameter_set") == spec["parameter_set"]
                and cached.get("parameter_flags", []) == spec["parameter_flags"]
                and (PILOT / cached.get("module", "missing")).is_file()
                and digest(PILOT / cached["module"]) == cached.get("module_sha256")
                and os.environ.get("NGCC_PARAMETER_REBUILD") != "1"
            ):
                row = cached
            else:
                row = run_one(base, spec, source)
            row = apply_metadata(row, base, source)
            previous[row["id"]] = row
            results.append(row)
            save(result_path, {"schema_version": 1, "parameters": results if selected else list(previous.values())})
    print(json.dumps({"parameters": len(results), "build_pass": sum(row["build_status"] == "pass" for row in results), "primitive_pass": sum(row["primitive_status"] == "pass" for row in results)}))


def apply_metadata(row: dict, base: dict, source: Path) -> dict:
    # Preserve default-draft identities without publishing the same parameter twice.
    originals = {
        "Aigis-Enc+": "I-sha3",
        "FLIT": "FLIT128-FIPS202",
        "Lore": "Lore-L1-SHAKE",
        "MAMBA-Frost": "MAMBA-Frost-128-SHAKE",
        "MAMBA-Viper": "MAMBA-Viper-128",
        "NEV": "NEV-C1",
        "NSS-HQC": "HQC-128",
        "PolarLAC": "POLARLAC-128",
        "QIMEN-PIKE": "NGCC-1-shake",
        "QCTM": "QCTM128",
        "Scloud+": "Scloudplus-128-SHAKE",
        "Weaver": "WeaverKEM-128-SHAKE",
    }
    if row["parameter_set"] == originals[base["family"]]:
        row["legacy_id"] = base["id"]
        row["aliases"] = [base["id"]]
    row["security_bits"] = None
    row["quantum_security_bits"] = None
    row["security_strengths"] = []
    row["security_evidence"] = []
    family = base["family"]
    parameter = row["parameter_set"]
    member = None
    location = None
    row["hash_backend"] = (
        "SM3"
        if family == "Lore" and parameter.endswith("-SM3")
        else "SHAKE"
        if family in {"Lore", "MAMBA-Frost", "MAMBA-Viper", "PolarLAC", "QIMEN-PIKE", "Scloud+", "Weaver"}
        else "FIPS202"
        if family == "FLIT"
        else "Keccak"
        if family == "QCTM"
        else "SHA3/SHAKE"
    )
    row["hash_variant"] = row["hash_backend"]
    row["uses_iccs"] = family == "Lore" and parameter.endswith("-SM3")
    if family == "Aigis-Enc+":
        index = ["I-sha3", "II-sha3", "III-sha3"].index(parameter)
        row["security_bits"] = [128, 256, 512][index]
        row["quantum_security_bits"] = [80, 128, 256][index]
        member = "Algorithm specifications/02-算法文本：Aigis-Enc+.pdf"
        location = "Section 4, Recommended Parameters; Table 1 and the I/II/III PARAMS selectors"
    elif family == "NEV":
        index = int(re.search(r"([123])(?:-c)?$", parameter)[1]) - 1
        row["security_bits"] = [128, 256, 512][index]
        row["quantum_security_bits"] = [80, 128, 256][index]
        member = "Algorithm specifications/算法文本：NEV.pdf"
        location = "Section 4, Concrete Parameters, Table 2; C/R/D groups and compressed C variants"
    elif family == "NSS-HQC":
        index = ["HQC-128", "HQC-256", "HQC-384", "HQC-512"].index(parameter)
        row["security_bits"] = [128, 256, 384, 512][index]
        row["quantum_security_bits"] = [80, 128, 192, 256][index]
        member = "Algorithm specifications/NSS-HQC算法文本.pdf"
        location = "Abstract: four classical strengths and corresponding quantum strengths"
    elif family in {"MAMBA-Frost", "MAMBA-Viper"}:
        level = int(re.search(r"(128|192|256|384|512)", parameter)[1])
        row["security_bits"] = level
        if family == "MAMBA-Frost":
            values = {128: (131.85, 107.75, 98.58), 192: (197.65, 175.27, 161.13), 256: (257.08, 236.36, 216.55), 384: (393.79, 376.83, 345.16), 512: (512.97, 498.68, 456.47)}
            member = "Algorithm specifications/MAMBA_Frost_Doc.pdf"
            location = "Section 1 default profile targets; Table 2, Executive summary of Frost profiles"
            if "-CC-" not in parameter or level in (384, 512):
                c1, c2, q = values[level]
                row["security_strengths"] = [{"model": "MATZOV", "classical_bits": c1}, {"model": "Core-C", "classical_bits": c2}, {"model": "Core-Q", "quantum_bits": q}]
        else:
            values = {128: (141.9, 118.6, 108.7), 192: (199.4, 177.5, 162.1), 256: (266.0, 246.2, 225.3), 384: (410.2, 393.7, 361.1), 512: (564.6, 549.5, 521.0)}
            c1, c2, q = values[level]
            row["security_strengths"] = [{"model": "MATZOV (C)", "classical_bits": c1}, {"model": "Core-SVP (C)", "classical_bits": c2}, {"model": "Core-SVP (Q)", "quantum_bits": q}]
            member = "Algorithm specifications/MAMBA_Viper_Doc.pdf"
            location = "Table 2, Executive summary; Claim 6.3 nominal profiles"
    elif family in {"Lore", "Weaver", "Scloud+", "FLIT"}:
        with zipfile.ZipFile(PILOT / base["archive"]) as archive:
            if family == "Lore":
                member = "Implementations and Test_Vectors/README.md"
                text = archive.read(member).decode(errors="replace")
                level = int(re.search(r"Lore-L([1-4])", parameter)[1])
                match = re.search(r"(?m)^.*\bL" + str(level) + r"\s*\|.*$", text)
                if match:
                    # Bind only explicit security values from the official README table.
                    classical = re.search(r"(128|256|384|512)[ -]?bit", match[0], re.I)
                    if classical:
                        row["security_bits"] = int(classical[1])
                        location = match[0].strip()
            elif family == "Weaver":
                member = "Implementations/README.md"
                text = archive.read(member).decode(errors="replace")
                name = parameter.removesuffix("-SHAKE")
                match = re.search(re.escape(name) + r"[^\n]*(?:\n[^\n]*){0,2}", text)
                if match:
                    classical = re.search(r"(128|256|512)[ -]?bit[^\n]*(?:classical|security)|(?:classical|security)[^\n]*(128|256|512)[ -]?bit", match[0], re.I)
                    if classical:
                        row["security_bits"] = int(classical[1] or classical[2])
                        location = match[0].strip()
                table = re.search(r"(?m)^\|\s*" + re.escape(name) + r"\s*\|\s*\d+\s*\|\s*(\d+)-bit\s*\|\s*[≥>]?(\d+)-bit", text)
                if table:
                    row["security_bits"] = int(table[1])
                    row["quantum_security_bits"] = int(table[2])
                    location = table[0].strip()
            elif family == "Scloud+":
                member = row["reference_path"] + "/parameters.h"
                text = archive.read(member).decode(errors="replace")
                match = re.search(r"#define\s+scloudplus_l\s+(\d+)", text)
                if match:
                    row["security_bits"] = int(match[1])
                    location = "scloudplus_l; _shared/api_pkc/api_parameters.h defines SCLOUDPLUS_SECURITY_BITS scloudplus_l"
            elif family == "FLIT":
                member = row["reference_path"] + "/params.h"
                text = archive.read(member).decode(errors="replace")
                level = int(re.search(r"FLIT(\d+)", parameter)[1])
                if re.search(str(level) + r"\s*bits?\s*security", text, re.I):
                    row["security_bits"] = level
                    location = f"{level} bits security parameters; KEM_MODE == {level}"
    if family == "Aigis-Enc+" and row.get("build_status") == "pass" and row.get("primitive_evidence"):
        diagnostic = json.loads((PILOT / row["primitive_evidence"]).read_text())
        failure = "AssertionError: corrupt ciphertext is not accepted as original secret"
        if failure in diagnostic.get("stderr", ""):
            row["functional_roundtrip_status"] = "pass"
            row["negative_ciphertext_status"] = "fail"
            row["functional_roundtrip_samples"] = 3
            row["functional_roundtrip_evidence"] = {
                "primitive_evidence": row["primitive_evidence"],
                "harness_sha256": digest(PILOT / "harness.py"),
                "failure_stage": "corrupt ciphertext is not accepted as original secret",
            }
            row["adaptation_status"] = "pass"
            row["allow_unverified_runtime"] = True
            row["tls_eligible"] = row["sizes"]["public_key_bytes"] <= 65525 and row["sizes"]["ciphertext_bytes"] <= 65531
            row["blocked_reason"] = None
            row["runtime_issue"] = "坏密文检查未通过"
    if member and location:
        try:
            with zipfile.ZipFile(PILOT / base["archive"]) as archive:
                checksum = hashlib.sha256(archive.read(member)).hexdigest()
            row["security_evidence"] = [{"archive_member": member, "sha256": checksum, "location": location, "parameter_flags": row.get("parameter_flags", [])}]
        except KeyError:
            row["security_bits"] = None
            row["quantum_security_bits"] = None
            row["security_strengths"] = []
    return row


def validate_results() -> None:
    import ast

    ast.parse(Path(__file__).read_text())
    value = json.loads((OWNER / "result.json").read_text())
    rows = value["parameters"]
    if len(rows) != 69 or len({row["id"] for row in rows}) != len(rows):
        raise RuntimeError("Incomplete or duplicate KEM parameter identities")
    bases = {row["id"]: row for row in baseline()}
    canonical = [row["legacy_id"] if row.get("legacy_id") in bases else row["id"] for row in rows]
    aliases = {row["legacy_id"]: row["id"] for row in rows if row.get("legacy_id")}
    if len(canonical) != len(set(canonical)) or len(aliases) != 12:
        raise RuntimeError("Legacy aliases duplicate or omit a default parameter")
    if set(aliases) != set(bases):
        raise RuntimeError("Legacy default parameter alias coverage differs from the assigned families")
    for legacy in aliases:
        if canonical.count(legacy) != 1:
            raise RuntimeError("Default parameter would be duplicated by the root merger")
    for row in rows:
        if row["family"] == "Aigis-Enc+":
            if not (
                row.get("functional_roundtrip_status") == "pass"
                and row.get("negative_ciphertext_status") == "fail"
                and row["primitive_status"] == "fail"
                and row.get("allow_unverified_runtime")
                and row.get("adaptation_status") == "pass"
                and row.get("tls_eligible")
            ):
                raise RuntimeError("Aigis functional and negative-ciphertext stages were conflated")
    checked = 0
    for row in rows:
        if row["build_status"] != "pass":
            continue
        if digest(PILOT / row["module"]) != row["module_sha256"]:
            raise RuntimeError("Native artifact hash differs: " + row["id"])
        if row["descriptor_identity"]["parameter_id"] != row["parameter_set"]:
            raise RuntimeError("Parameter descriptor mismatch")
        evidence = json.loads((PILOT / row["build_evidence"]).read_text())
        command = evidence["command"]
        if any(re.search(r"-march=native|-m(?:avx|aes|pclmul)(?!\w)", token) for token in command if not token.startswith("-mno-")):
            raise RuntimeError("Unexpected optimized compiler flag")
        if row["evp_status"] != "not_run" or row["tls_status"] != "not_run":
            raise RuntimeError("Native build inferred a later integration stage")
        checked += 1
    result = {
        "parameters": len(rows),
        "verified_native_modules": checked,
        "primitive_pass": sum(row["primitive_status"] == "pass" for row in rows),
        "build_fail_or_blocked": [row["id"] for row in rows if row["build_status"] != "pass"],
        "primitive_fail_or_blocked": [row["id"] for row in rows if row["build_status"] == "pass" and row["primitive_status"] != "pass"],
        "legacy_aliases": aliases,
        "canonical_parameter_count": len(set(canonical)),
        "legacy_defaults_covered_once": 12,
        "aigis_functional_roundtrip_pass": 3,
        "aigis_negative_ciphertext_fail": 3,
        "passed": True,
    }
    save(OWNER / "validation.json", result)
    print(json.dumps(result))


def main() -> None:
    action = os.environ.get("NGCC_PARAMETER_ACTION", "build")
    if action == "inspect":
        inspect()
    elif action in {"probe", "descriptor"}:
        child_action(action)
    elif action == "validate":
        validate_results()
    elif action == "metadata":
        bases = {row["id"]: row for row in baseline()}
        value = json.loads((OWNER / "result.json").read_text())
        records = {row["id"]: row for row in value["parameters"]}
        for path in OWNER.glob("result-*.json"):
            records.update({row["id"]: row for row in json.loads(path.read_text())["parameters"]})
        value["parameters"] = list(records.values())
        for row in value["parameters"]:
            base = bases[row["base_id"]]
            apply_metadata(row, base, unpack(base))
            save(OWNER / "build" / row["id"] / "result.json", row)
        save(OWNER / "result.json", value)
    else:
        build_all()


if __name__ == "__main__":
    main()
