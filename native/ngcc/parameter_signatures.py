"""Build all supplied non-ICCS Reference signature parameters without changing algorithm sources."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import cmake_exports, require_native_host, target_definition

from .parameters import reference_roots, slug
from .registry import PILOT, ROOT, digest

OWNER = PILOT / "adapters/parameters/signatures"
FLAGS = "-std=c11 -O2 -march=x86-64 -mno-avx -mno-avx2 -mno-aes -mno-pclmul -fno-tree-vectorize -fno-tree-slp-vectorize -fPIC -fvisibility=hidden".split()
STRENGTH_FIELDS = (
    "claimed_security_bits",
    "claimed_quantum_security_bits",
    "security_bits",
    "quantum_security_bits",
    "security_claim_evidence",
    "security_level",
    "security_level_basis",
    "security_level_mapping_note",
    "claimed_nist_level",
    "nist_level",
)


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def run(command: list[str], cwd: Path, timeout: int = 180) -> dict:
    import signal

    process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        return dict(command=command, cwd=str(cwd), exit_code=process.returncode, stdout=stdout, stderr=stderr)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        stdout, stderr = process.communicate()
        return dict(command=command, cwd=str(cwd), exit_code=None, timeout_seconds=timeout, stdout=stdout, stderr=stderr)


def read_make(archive: zipfile.ZipFile, root: str) -> str:
    for name in ("Makefile", "makefile"):
        try:
            return archive.read(root + "/" + name).decode(errors="replace").replace("\r", "")
        except KeyError:
            pass
    return ""


def assignment(text: str, name: str) -> str:
    found = re.search(r"(?m)^" + re.escape(name) + r"\s*[:?+]?=\s*([^\n]+)", text)
    if not found:
        raise RuntimeError("Official Makefile assignment missing: " + name)
    return found[1].strip()


def source_list(text: str, name: str) -> list[str]:
    joined = re.sub(r"\\\r?\n", " ", text)
    return re.findall(r"[\w./-]+\.c", assignment(joined, name))


def base_rows() -> list[dict]:
    return [row for row in json.loads((PILOT / "registry.json").read_text())["algorithms"] if row["kind"] == "signature" and not row.get("uses_iccs")]


def discover(base: dict, archive: zipfile.ZipFile) -> list[dict]:
    inventory = json.loads((PILOT / "parameters.json").read_text())["parameters"]
    matching = {row["reference_path"]: row for row in inventory if row["family"] == base["family"]}
    roots = reference_roots(archive.namelist(), base.get("reference_path", ""))
    if base["family"] == "COMPASS-SIG":
        root = base["reference_path"]
        config = archive.read(root + "/config.h").decode()
        modes = list(dict.fromkeys(re.findall(r"COMPASS_SIG_MODE\s*==\s*(\d+)", config)))
        return [
            dict(
                id=base["id"] if mode == "128" else "compass-sig-" + mode + "-shake",
                base_id=base["id"],
                family=base["family"],
                kind="signature",
                reference_path=root,
                parameter_set="COMPASS-SIG-" + mode,
                parameter_defines={"COMPASS_SIG_MODE": mode},
                source_parameter_evidence=dict(archive_member=root + "/config.h", parameter_definition="COMPASS_SIG_MODE=" + mode),
            )
            for mode in modes
        ]
    if base["family"] == "SQIsign2D-push12":
        directories = [name.rsplit("/", 1)[0] for name in archive.namelist() if re.fullmatch(r"Implementations/sqisign2d_lvl[1-4]/CMakeLists.txt", name)]
        return [
            dict(
                id=base["id"] if root.endswith("lvl1") else "sqisign2d-push12-" + Path(root).name.rsplit("_", 1)[-1] + "-shake",
                base_id=base["id"],
                family=base["family"],
                kind="signature",
                reference_path=root,
                parameter_set=Path(root).name.rsplit("_", 1)[-1],
                source_parameter_evidence=dict(archive_member=root + "/CMakeLists.txt"),
            )
            for root in directories
        ]
    if base["family"] == "TRINE":
        root = base["reference_path"]
        cmake = archive.read(root + "/CMakeLists.txt").decode()
        entries = re.findall(r'add_trine_parameter_set\((\w+)\s+(\d+)\s+"([^"]+)"\)', cmake)
        return [
            dict(
                id=base["id"] if macro == "1" else "trine-" + slug(label) + "-sha3",
                base_id=base["id"],
                family=base["family"],
                kind="signature",
                reference_path=root,
                parameter_set=label,
                parameter_defines={"PARAMS": macro},
                source_parameter_evidence=dict(archive_member=root + "/CMakeLists.txt", declaration=f'add_trine_parameter_set({suffix} {macro} "{label}")'),
            )
            for suffix, macro, label in entries
        ]
    rows = []
    for root in roots:
        if base["family"] == "DARTS" and "/DARTS_FIPS202/" not in root:
            continue
        if base["family"] == "Phoenix" and "Phoenix-SM3-" in root:
            continue
        if base["family"] == "Rhyme" and "Rhyme-SM3-" in root:
            continue
        original = matching.get(root, {})
        row = {key: original[key] for key in ("id", "parameter_set") if key in original}
        row.update(base_id=base["id"], family=base["family"], kind="signature", reference_path=root)
        row.setdefault("id", slug(base["family"] + "-" + Path(root).name))
        row.setdefault("parameter_set", Path(root).name)
        rows.append(row)
    return rows


def extract(base: dict, archive: zipfile.ZipFile, root: str) -> Path:
    destination = OWNER / "source" / base["archive_sha256"]
    marker = destination / (hashlib.sha256(root.encode()).hexdigest()[:16] + ".json")
    if marker.is_file() and (base["family"] != "SQIsign2D-push12" or (destination / root / "CMakeLists.txt").is_file()):
        return destination / root
    hashes = {}
    for info in archive.infolist():
        if info.is_dir() or not info.filename.startswith(root + "/"):
            continue
        if info.filename.endswith((".o", ".so", ".exe", ".a", ".pdf", ".zip", ".txt")) and Path(info.filename).name != "CMakeLists.txt":
            continue
        target = destination / info.filename
        if not target.resolve().is_relative_to(destination.resolve()):
            raise RuntimeError("Unsafe ZIP member")
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = archive.read(info)
        target.write_bytes(raw)
        hashes[info.filename] = hashlib.sha256(raw).hexdigest()
    save(marker, dict(archive_sha256=base["archive_sha256"], source_sha256=hashes, algorithm_modified=False))
    return destination / root


def recipe(base: dict, row: dict, source: Path, archive: zipfile.ZipFile) -> tuple[list[str], list[str], str, str, list[str]]:
    family = base["family"]
    make = read_make(archive, row["reference_path"])
    includes = []
    flags = []
    if family in {"BiT", "COMPASS-SIG", "DARTS"}:
        wrapper = "adapters/signatures/adapter.c"
        rng = "adapters/signatures/os_random.c"
        if family == "BiT":
            names = "fips202.c ntt.c packing.c poly.c polyvec.c sample.c sign.c symmetric.c".split()
            flags = ["-DNGCC_BIT", "-DBIT_USE_SHAKE=1"]
        elif family == "COMPASS-SIG":
            flags = ["-DCOMPASS_SIG_MODE=" + row["parameter_defines"]["COMPASS_SIG_MODE"]]
            names = "sign.c packing.c polyvec.c poly.c ntt.c reduce.c rounding.c symmetric-shake.c fips202.c".split()
        else:
            if "/DARTS_FIPS202/" not in row["reference_path"]:
                raise RuntimeError("This official parameter branch uses ICCS; the original FIPS202 Reference branch is built separately")
            config = (source / "config.h").read_text()
            found = re.search(r"(?m)^\s*#\s*define\s+SIGN_MODE\s+(\d+)", config)
            if not found:
                raise RuntimeError("DARTS SIGN_MODE not declared by source")
            flags = ["-DNGCC_DARTS", "-DSIGN_MODE=" + found[1]]
            names = "sign.c packing.c polyvec.c poly.c ntt.c reduce.c sampler.c encoding.c polyfix.c polymat.c fft.c fixpoint.c fips202.c symmetric-shake.c".split()
    elif family == "Aigis-Sig+":
        wrapper = "adapters/aigis_reference_sig/build/original/adapter.c"
        rng = "adapters/aigis/os_random.c"
        target = assignment(make, "SPEED_TARGETS").split()[0]
        block = re.search(r"(?ms)^" + re.escape(target) + r":.*?(?=^\S|\Z)", make)
        value = re.search(r"-DPARAMS=(\d+)", block[0] if block else "")
        if not value:
            raise RuntimeError("Aigis default target does not declare PARAMS")
        flags = ["-DPARAMS=" + value[1], "-DUSE_SHA3"]
        includes = [str(PILOT / "adapters/aigis")]
        row["source_parameter_evidence"] = dict(archive_member=row["reference_path"] + "/Makefile", target=target, parameter_definition="PARAMS=" + value[1])
        names = "sign.c polyvec.c packing.c poly.c reduce.c ntt.c rounding.c fips202.c hashkdf.c pspm.c".split()
    elif family == "TRINE":
        wrapper = "adapters/trine/adapter.c"
        rng = "adapters/trine/randombytes_os.c"
        flags = ["-DPARAMS=" + row["parameter_defines"]["PARAMS"], "-DUSE_SHA3"]
        names = "trine.c util.c field.c matrixmod.c matrixelim.c triform.c canonical.c corank1.c trine_expand.c trine_codec.c bitstream.c hashkdf.c fips202.c".split()
    elif family == "Phoenix":
        wrapper = "adapters/full_reference/phoenix_adapter.c"
        rng = "adapters/full_reference/os_random.c"
        if "Phoenix-SM3-" in row["reference_path"]:
            raise RuntimeError("This official SM3 parameter branch uses ICCS sm3_drng; SHAKE parameters are built independently")
        flags = ["-DPARAMS=" + assignment(make, "PARAMS"), "-DALLOW_DEEP_TREES"]
        names = [name for name in source_list(make, "CORE_SOURCES") if name != "randombytes.c"]
    elif family in {"GreatWall", "Lynxer", "ReSolveD-alpha", "Rhyme", "shuttle"}:
        wrapper = "adapters/more_signatures/adapter.c"
        rng = "adapters/more_signatures/os_random.c"
        if family == "GreatWall":
            names = [name for name in source_list(make, "SRCS") if name not in {"KAT_SIG.c", "SIG_AlgorithmInstance.c", "drng.c", "randomness_randombytes.c"}]
            flags = ["-DNGCC_GREATWALL"]
        elif family in {"Lynxer", "ReSolveD-alpha"}:
            flags = ["-DNGCC_SIG_API", "-DWITH_KECCAK_X4"]
            includes = ["sha3", "sha3/opt64"]
            names = (
                "bavc.c enc.c prg.c fields.c instances.c "
                + ("lynx_matrices.c quicksilver.c owf.c" if family == "Lynxer" else "quicksilver.c rsd.c")
                + (
                    " random_oracle.c tccr.c universal_hashing.c utils.c voleith_impl.c vole.c SIG_AlgorithmInstance.c "
                    "sha3/KeccakHash.c sha3/KeccakHashtimes4.c sha3/KeccakSponge.c sha3/KeccakSpongetimes4.c "
                    "sha3/opt64/KeccakP-1600-opt64.c sha3/opt64/KeccakP-1600-times4-on1.c"
                )
            ).split()
        elif family == "Rhyme":
            modes = set(re.findall(r"-DRHYME_MODE=(\d+)", make))
            if len(modes) != 1:
                raise RuntimeError("Rhyme mode ambiguous in Makefile")
            flags = ["-DRHYME_NO_AES", "-DRHYME_MODE=" + next(iter(modes))]
            includes = ["include", "src/keygen"]
            names = source_list(make, "CORE")
        else:
            mode = assignment(make, "MODE")
            qset = assignment(make, "QSET")
            flags = ["-DSHUTTLE_MODE=" + mode, "-DSHA3_MODE"]
            includes = ["ntt/" + qset]
            names = (
                "sign.c polyvec.c sampler.c sampler_u.c irs.c rounding.c packing.c poly.c poly_ntt.c reduce.c rans.c approx_exp.c approx_log.c symmetric.c fips202.c ntt/" + qset + "/ntt_ref.c"
            ).split()
    else:
        raise RuntimeError("This supplied family has a dedicated CMake recipe and no additional Reference parameter directories")
    includes = [str(source / path) if not Path(path).is_absolute() else path for path in includes]
    return names, flags, wrapper, rng, includes


def descriptor(row: dict) -> dict:
    sys.path.insert(0, str(PILOT))
    import harness

    module = ctypes.CDLL(str(PILOT / row["module"]))
    getter = getattr(module, row["getter"])
    getter.restype = ctypes.POINTER(harness.Algorithm)
    item = getter().contents
    return dict(
        sizes={key: int(getattr(item, key)) for key in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")},
        descriptor_identity={key: getattr(item, key).decode() for key in ("algorithm_id", "parameter_id", "implementation_id")},
    )


def build_sqisign(base: dict, row: dict, output: Path, archive: zipfile.ZipFile) -> None:
    source = extract(base, archive, row["reference_path"])
    getter = "ngcc_" + slug(row["id"]).replace("-", "_") + "_get_v1"
    implementation = "official-" + base["archive_sha256"][:16] + "-reference-unmodified"
    gmp = PILOT / "adapters/more_signatures/build/gmp-install"
    if not (gmp / "lib/libgmp.a").is_file():
        raise RuntimeError("Reviewed pure C GMP is missing")
    (output / "exports.map").write_text("{ global: " + getter + "; local: *; };\n")
    (output / "adapter.c").write_text((PILOT / "adapters/more_signatures/adapter.c").read_text())
    definitions = (
        f'target_compile_definitions(adapter PRIVATE NGCC_SQISIGN NGCC_GETTER={getter} NGCC_ALGORITHM="{base["family"]}" '
        f'NGCC_PARAMETER="{row["parameter_set"]}" NGCC_IMPLEMENTATION="{implementation}" {target_definition()} RADIX_64 TARGET_OS_UNIX)'
    )
    cmake = f'''cmake_minimum_required(VERSION 3.16)
project(NGCCSignatureParameter C)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
add_subdirectory("{source}" upstream)
add_library(adapter SHARED "{output / "adapter.c"}")
set_target_properties(adapter PROPERTIES PREFIX "" SUFFIX ".so" OUTPUT_NAME "adapter")
target_include_directories(adapter PRIVATE "{PILOT / "include"}")
{definitions}
target_link_libraries(adapter PRIVATE sqisign_{row["parameter_set"]})
{cmake_exports("adapter", output / "exports.map")}
'''
    (output / "CMakeLists.txt").write_text(cmake)
    commands = [
        [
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
            "-DCMAKE_C_FLAGS=" + " ".join(FLAGS),
            "-DGMP=" + str(gmp / "lib/libgmp.a"),
            "-DGMP_INCLUDE=" + str(gmp / "include"),
        ],
        ["cmake", "--build", str(output / "cmake"), "--target", "adapter", "-j1"],
    ]
    evidence = []
    for command in commands:
        record = run(command, output, 600)
        evidence.append(record)
        save(output / "build.json", dict(commands=evidence, archive_sha256=base["archive_sha256"], gmp_library_sha256=digest(gmp / "lib/libgmp.a"), algorithm_modified=False))
        if record["exit_code"] != 0:
            raise RuntimeError("Official SQIsign Reference CMake build failed")
    row.update(
        module=(output / "cmake/adapter.so").relative_to(PILOT).as_posix(),
        module_sha256=digest(output / "cmake/adapter.so"),
        getter=getter,
        build_status="pass",
        build_evidence=(output / "build.json").relative_to(PILOT).as_posix(),
    )


def build_one(base: dict, item: dict, archive: zipfile.ZipFile) -> dict:
    row = {**base, **item}
    for key in STRENGTH_FIELDS:
        row[key] = None
    for key in ("module", "module_sha256", "getter", "sizes", "descriptor_identity", "primitive_checks", "runtime_issue"):
        row.pop(key, None)
    row.update(
        implementation="Reference C",
        uses_iccs=False,
        build_recipe="../native/ngcc/parameter_signatures.py",
        algorithm_modified=False,
        patches=[],
        build_status="not_run",
        primitive_status="not_run",
        evp_status="not_run",
        tls_status="not_run",
        tls_eligible=False,
        allow_unverified_runtime=False,
    )
    output = OWNER / "build" / row["id"]
    output.mkdir(parents=True, exist_ok=True)
    cached = output / "result.json"
    if cached.is_file() and os.environ.get("NGCC_PARAMETER_FORCE") != "1":
        previous = json.loads(cached.read_text())
        # A recorded module is reusable across metadata-only recipe edits. Force a
        # clean compiler invocation with NGCC_PARAMETER_FORCE=1 after recipe changes.
        if (
            previous.get("build_status") == "pass"
            and previous.get("archive_sha256") == base["archive_sha256"]
            and previous.get("reference_path") == item["reference_path"]
            and previous.get("parameter_set") == item["parameter_set"]
        ):
            if not previous.get("module") or digest(PILOT / previous["module"]) == previous.get("module_sha256"):
                return previous
    row["recipe_sha256"] = digest(Path(__file__))
    try:
        if base["family"] == "SQIsign2D-push12" and row["parameter_set"] == "lvl1":
            if digest(PILOT / base["module"]) != base["module_sha256"]:
                raise RuntimeError("Existing single Reference module differs from build evidence")
            row.update({key: base[key] for key in ("module", "module_sha256", "getter", "sizes", "descriptor_identity", "build_evidence", "reference_path", "parameter_set")})
            row["build_status"] = "pass"
            row["native_build_reused"] = True
        elif base["family"] == "SQIsign2D-push12":
            build_sqisign(base, row, output, archive)
        else:
            source = extract(base, archive, row["reference_path"])
            names, flags, wrapper, rng, includes = recipe(base, row, source, archive)
            getter = "ngcc_" + slug(row["id"]).replace("-", "_") + "_get_v1"
            implementation = "official-" + base["archive_sha256"][:16] + "-reference-unmodified"
            glue = (PILOT / wrapper).read_text()
            if base["family"] == "Aigis-Sig+":
                glue = re.sub(r"(?m)^_Static_assert\([^\n]+\);\r?\n", "", glue)
                glue = glue.replace(base["getter"], getter).replace('"I-sha3"', json.dumps(row["parameter_set"]))
            elif base["family"] == "TRINE":
                glue = re.sub(r"(?m)^_Static_assert\(PARAMS[^\n]+\);\r?\n", "", glue)
                glue = re.sub(r"(?m)^_Static_assert\(CRYPTO_PUBLICKEYBYTES[^\n]+\);\r?\n", "", glue)
                glue = glue.replace("ngcc_trine_get_v1", getter).replace('"balanced-i-sha3"', json.dumps(row["parameter_set"])).replace('"reference-sha3"', json.dumps(implementation))
            (output / "adapter.c").write_text(glue)
            (output / "exports.map").write_text("{ global: " + getter + "; local: *; };\n")
            command = [
                "gcc",
                *FLAGS,
                "-shared",
                "-Wl,-z,defs",
                "-Wl,--version-script=" + str(output / "exports.map"),
                "-I" + str(PILOT / "include"),
                "-I" + str(source),
                *["-I" + path for path in includes],
                *flags,
                "-DNGCC_GETTER=" + getter,
                "-DNGCC_ALGORITHM=" + json.dumps(base["family"]),
                "-DNGCC_PARAMETER=" + json.dumps(row["parameter_set"]),
                "-DNGCC_IMPLEMENTATION=" + json.dumps(implementation),
                str(output / "adapter.c"),
                str(PILOT / rng),
                *[str(source / name) for name in names],
                "-lm",
                "-o",
                str(output / "adapter.so"),
            ]
            evidence = run(command, output, 180)
            evidence.update(
                compiler=subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0],
                archive_sha256=base["archive_sha256"],
                algorithm_modified=False,
                source_sha256={row["reference_path"] + "/" + name: digest(source / name) for name in names if (source / name).is_file()},
                wrapper_sha256=digest(output / "adapter.c"),
                rng_sha256=digest(PILOT / rng),
            )
            save(output / "build.json", evidence)
            row["build_evidence"] = (output / "build.json").relative_to(PILOT).as_posix()
            if evidence["exit_code"] != 0:
                raise RuntimeError("Reference compilation failed; inspect parameter build evidence")
            row.update(module=(output / "adapter.so").relative_to(PILOT).as_posix(), module_sha256=digest(output / "adapter.so"), getter=getter, build_status="pass")
        save(output / "input.json", row)
        result = run([sys.executable, "-m", "native.ngcc.parameter_signatures", "descriptor", str(output / "input.json")], ROOT, 30)
        save(output / "descriptor.json", result)
        if result["exit_code"] != 0:
            raise RuntimeError("Reference descriptor cannot load")
        row.update(json.loads(result["stdout"].split("NGCC_DESCRIPTOR=")[-1]))
        if row["descriptor_identity"]["parameter_id"] != row["parameter_set"]:
            raise RuntimeError("Parameter descriptor identity mismatch")
        save(output / "input.json", row)
        result = run([sys.executable, "-m", "native.ngcc.parameter_signatures", "probe", str(output / "input.json")], ROOT, 90)
        save(output / "primitive.json", result)
        row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
        if result["exit_code"] == 0:
            primitive = json.loads(result["stdout"].split("NGCC_RESULT=")[-1])
            row.update(primitive_status="pass", primitive_checks=primitive["checks"], tls_eligible=primitive["tls_field_size_necessary_conditions"], adaptation_status="pass", blocked_reason=None)
        else:
            row.update(
                primitive_status="fail" if result["exit_code"] is not None else "timeout", adaptation_status="pass", blocked_reason="Original parameter primitive check did not pass; see evidence"
            )
    except Exception as error:
        if row["build_status"] == "not_run":
            row["build_status"] = "blocked" if "ICCS" in str(error) else "fail"
        row.update(tls_eligible=False, blocked_reason=str(error))
    save(cached, row)
    return row


def inspect() -> list[dict]:
    rows = []
    for base in base_rows():
        if digest(PILOT / base["archive"]) != base["archive_sha256"]:
            raise RuntimeError("Official archive changed: " + base["family"])
        with zipfile.ZipFile(PILOT / base["archive"]) as archive:
            parameters = discover(base, archive)
            for parameter in parameters:
                make = read_make(archive, parameter["reference_path"])
                rows.append({**parameter, "archive": base["archive"], "archive_sha256": base["archive_sha256"], "makefile": make})
    save(OWNER / "inspection.json", rows)
    return rows


def enrich(row: dict, base: dict, archive: zipfile.ZipFile) -> dict:
    row["hash_backend"] = "SHA3" if row["family"] in {"Aigis-Sig+", "GreatWall", "shuttle", "TRINE"} else "SHAKE"
    if row["id"] != base["id"]:
        for key in ("tls_name", "experimental_oid", "code_point"):
            row.pop(key, None)
    else:
        row["legacy_id"] = base["id"]
    if row.get("native_build_reused"):
        row["build_recipe"] = base["build_recipe"]
    else:
        source = OWNER / "source" / base["archive_sha256"]
        marker = source / (hashlib.sha256(row["reference_path"].encode()).hexdigest()[:16] + ".json")
        row["upstream_root"] = source.relative_to(PILOT).as_posix()
        row["build_recipe"] = "adapters/parameters/signatures/build.py"
        if marker.is_file():
            row["source_provenance"] = dict(
                archive_sha256=base["archive_sha256"], source_manifest=marker.relative_to(PILOT).as_posix(), source_manifest_sha256=digest(marker), algorithm_modified=False
            )
        if row.get("build_evidence") and (PILOT / row["build_evidence"]).is_file():
            evidence = json.loads((PILOT / row["build_evidence"]).read_text())
            wrapper = OWNER / "build" / row["id"] / "adapter.c"
            if wrapper.is_file():
                evidence["wrapper_sha256"] = {wrapper.relative_to(OWNER).as_posix(): digest(wrapper)}
            save(PILOT / row["build_evidence"], evidence)
    if row["family"] == "Aigis-Sig+":
        evidence = json.loads((PILOT / row["build_evidence"]).read_text())
        selected = next(token.split("=", 1)[1] for token in evidence["command"] if token.startswith("-DPARAMS="))
        bits, quantum = {"1": (128, 80), "2": (256, 128), "3": (512, 256)}[selected]
        row.update(
            security_bits=bits,
            quantum_security_bits=quantum,
            security_claim_evidence=[
                dict(
                    archive_member="Algorithm specifications.pdf",
                    pdf_page=17,
                    location="Section 4 Concrete Parameters; selected PARAMS=" + selected,
                    quote="targeted ≥128/256/512 classical (and ≥80/128/256 quantum) bits security",
                )
            ],
        )
    if row["family"] == "Rhyme":
        readme = archive.read("Implementations and Test_Vectors/README.md").decode(errors="replace")
        selected = re.search(r"-DRHYME_MODE=(\d+)", read_make(archive, row["reference_path"]))[1]
        match = re.search(r"(?m)^\|\s*" + selected + r"\s*\|\s*(\d+)-bit\s*\|[^\n]+", readme)
        if match:
            row.update(
                security_bits=int(match[1]), security_claim_evidence=[dict(archive_member="Implementations and Test_Vectors/README.md", location="Supported security levels table", quote=match[0])]
            )
    if row.get("primitive_status") == "pass" and row.get("sizes", {}).get("signature_bytes_max", 0) > 65535:
        row.update(tls_eligible=False, blocked_reason="参数签名长度超过 TLS 1.3 的 65535 字节字段上限")
    if row.get("primitive_status") == "timeout" and row.get("primitive_evidence"):
        evidence = json.loads((PILOT / row["primitive_evidence"]).read_text())
        completed = [line.split("=", 1)[1] for line in evidence.get("stdout", "").splitlines() if line.startswith("NGCC_CHECK=")]
        row["primitive_checks_passed"] = completed
        row["primitive_timeout_seconds"] = evidence.get("timeout_seconds")
        if completed:
            row["primitive_last_completed_check"] = completed[-1]
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default=os.environ.get("NGCC_PARAMETER_ACTION", "build"), choices=["build", "inspect", "descriptor", "probe", "recheck"])
    parser.add_argument("input", nargs="?")
    args = parser.parse_args()
    if args.action in {"descriptor", "probe"}:
        row = json.loads(Path(args.input).read_text())
        if args.action == "descriptor":
            print("NGCC_DESCRIPTOR=" + json.dumps(descriptor(row)))
        else:
            sys.path.insert(0, str(PILOT))
            import harness

            if row["family"] == "TRINE":

                def trace(frame: object, event: str, _argument: object) -> object:
                    if event == "call" and frame.f_code.co_name == "check":
                        print("NGCC_CHECK=" + str(frame.f_locals.get("label", "")), flush=True)
                    return trace

                sys.settrace(trace)
            print("NGCC_RESULT=" + json.dumps(harness.primitive(row)))
        return
    OWNER.mkdir(parents=True, exist_ok=True)
    if args.action == "recheck":
        import concurrent.futures

        value = json.loads((OWNER / "result.json").read_text())
        families = os.environ.get("NGCC_PARAMETER_FAMILIES", "").split(",")
        selected = [row for row in value["parameters"] if row.get("build_status") == "pass" and row.get("primitive_status") != "pass" and (families == [""] or row["family"] in families)]

        def recheck(row: dict) -> dict:
            if digest(PILOT / row["module"]) != row["module_sha256"]:
                raise RuntimeError("Module changed before primitive recheck")
            output = OWNER / "build" / row["id"]
            save(output / "recheck-input.json", row)
            result = run([sys.executable, "-m", "native.ngcc.parameter_signatures", "probe", str(output / "recheck-input.json")], ROOT, int(os.environ.get("NGCC_PRIMITIVE_TIMEOUT", "300")))
            save(output / "primitive-extended.json", result)
            row["primitive_evidence"] = (output / "primitive-extended.json").relative_to(PILOT).as_posix()
            if result["exit_code"] == 0:
                primitive = json.loads(result["stdout"].split("NGCC_RESULT=")[-1])
                row.update(primitive_status="pass", primitive_checks=primitive["checks"], tls_eligible=primitive["tls_field_size_necessary_conditions"], adaptation_status="pass", blocked_reason=None)
            else:
                row.update(
                    primitive_status="timeout" if result["exit_code"] is None else "fail",
                    tls_eligible=False,
                    blocked_reason="Original parameter primitive check did not pass within the extended limit; see evidence",
                )
            save(output / "result.json", row)
            print(json.dumps({key: row.get(key) for key in ("id", "primitive_status", "blocked_reason")}), flush=True)
            return row

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            replacements = {row["id"]: row for row in pool.map(recheck, selected)}
        value["parameters"] = [replacements.get(row["id"], row) for row in value["parameters"]]
        save(OWNER / "result.json", value)
        return
    if args.action == "inspect":
        rows = inspect()
        print(json.dumps({"parameters": len(rows), "families": len({row["family"] for row in rows})}))
        return
    require_native_host()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("C code must be built and run in WSL/Linux")
    families = os.environ.get("NGCC_PARAMETER_FAMILIES", "").split(",")
    planned = []
    bases = base_rows()
    for base in bases:
        with zipfile.ZipFile(PILOT / base["archive"]) as archive:
            planned.extend(discover(base, archive))
    planned_ids = {row["id"] for row in planned}
    records = {}
    if (OWNER / "result.json").is_file():
        records = {row["id"]: row for row in json.loads((OWNER / "result.json").read_text())["parameters"] if row["id"] in planned_ids}
    for base in bases:
        if families != [""] and base["family"] not in families:
            continue
        if digest(PILOT / base["archive"]) != base["archive_sha256"]:
            raise RuntimeError("Official archive changed: " + base["family"])
        with zipfile.ZipFile(PILOT / base["archive"]) as archive:
            for item in [row for row in planned if row["base_id"] == base["id"]]:
                row = build_one(base, item, archive)
                row = enrich(row, base, archive)
                save(OWNER / "build" / row["id"] / "result.json", row)
                records[row["id"]] = row
                save(OWNER / "result.json", {"parameters": [records[row["id"]] for row in planned if row["id"] in records]})
                print(json.dumps({key: row.get(key) for key in ("family", "parameter_set", "build_status", "primitive_status", "blocked_reason")}, ensure_ascii=False), flush=True)
    # Collect independent per-parameter cache records after a resumed/partial run.
    for item in planned:
        path = OWNER / "build" / item["id"] / "result.json"
        if path.is_file():
            records[item["id"]] = json.loads(path.read_text())
    save(OWNER / "result.json", {"parameters": [records[row["id"]] for row in planned if row["id"] in records]})


if __name__ == "__main__":
    main()
