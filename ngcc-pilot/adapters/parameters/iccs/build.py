"""Adapt original ICCS Reference submissions without repairing algorithm implementations."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[4]))

import argparse
import concurrent.futures
import ctypes
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import cmake_exports, require_native_host

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[2]
ROOT = PILOT.parent
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402

TARGET_CODES = {"iccs_only", "reference_iccs_only", "optimized_only_non_iccs", "missing_reference_dependency"}
FLAGS = "-O2 -std=c11 -D_DEFAULT_SOURCE -march=x86-64 -mno-avx -mno-avx2 -mno-aes -mno-pclmul -fno-tree-vectorize -fno-tree-slp-vectorize -fPIC -fvisibility=hidden -fcommon".split()
SIZE_FIELDS = ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def execute(args: list[str], *, cwd: Path, timeout: int = 120) -> dict:
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout)
        return {"command": args, "cwd": str(cwd), "exit_code": p.returncode, "stdout": p.stdout, "stderr": p.stderr}
    except subprocess.TimeoutExpired:
        return {"command": args, "cwd": str(cwd), "exit_code": None, "timeout_seconds": timeout}


def discover() -> list[dict]:
    previous = json.loads((PILOT / "registry.json").read_text())["algorithms"]
    catalogue = HERE / "catalogue.json"
    known = {row["family"]: row for row in json.loads(catalogue.read_text())} if catalogue.is_file() else {}
    rows = []
    for row in previous:
        if row.get("blocked_code") not in TARGET_CODES and row["family"] not in known:
            continue
        source = {key: row[key] for key in ("kind", "official_rank", "official_title", "family", "source_url", "archive", "archive_sha256", "archive_size_bytes")}
        source["previous_reference_path"] = known.get(row["family"], {}).get("previous_reference_path", row.get("reference_path"))
        source["previous_blocked_code"] = known.get(row["family"], {}).get("previous_blocked_code", row.get("blocked_code"))
        with zipfile.ZipFile(PILOT / row["archive"]) as archive:
            paths = archive.namelist()
            source["reference_build_files"] = [p for p in paths if re.search(r"(Reference_Implementation|/reference/|/ref/)", p, re.I) and Path(p).name.lower() in {"makefile", "cmakelists.txt"}]
        rows.append(source)
    save(HERE / "catalogue.json", rows)
    return rows


def source_root(row: dict, names: list[str]) -> str:
    if row.get("variant_reference_path"):
        return row["variant_reference_path"]
    rel = row.get("previous_reference_path") or ""
    overrides = {
        "Galas Signature": "Implementations/Reference_Implementation/Galas-160F",
        "UVW signature": "Implementations/Reference_Implementation/UVW-128",
        "DTRU": "Implementations and Test_Vectors/Implementations/Additional_Implementation/KEM-DTRU-ARM-Reference/crypto_kem/dtru-768/ref",
        "HARE": "Implementations and Test_Vectors/Implementations",
        "HEP-QC": "Implementations",
        "ZEN": "Implementations",
        "SQIsignTriangle": "Implementations/Optimized_Implementation/SQIsignTriangle_lvl1",
    }
    rel = overrides.get(row["family"], rel)
    if rel:
        for suffix in ("/arith", "/api_pkc", "/kr"):
            if rel.endswith(suffix):
                rel = rel[: -len(suffix)]
        if any(n.startswith(rel + "/") for n in names):
            # A catalogue entry can point at the parent holding all parameters.
            candidates = [n for n in names if n.startswith(rel + "/") and n.endswith(("/api.h", "/SIG_AlgorithmInstance.h", "/KEM_AlgorithmInstance.h"))]
            if candidates and Path(rel).name.lower() == "reference_implementation":
                chosen = min(candidates, key=lambda n: ("128" not in n, len(n)))
                return rel + "/" + chosen[len(rel) + 1 :].split("/")[0]
            return rel
    candidates = [n for n in names if re.search(r"Reference_Implementation|/reference/", n, re.I) and n.endswith(("/SIG_AlgorithmInstance.h", "/KEM_AlgorithmInstance.h", "/api.h"))]
    if not candidates:
        raise RuntimeError("Reference source is nested or has no detected API; explicit recipe required")
    chosen = min(candidates, key=lambda n: ("128" not in n, "160f" not in n, len(n)))
    return chosen.rsplit("/", 1)[0]



TASK_STAGE = Path("/home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/parameter-iccs")
def stage_archive(row: dict) -> Path:
    import shutil
    if TASK_STAGE.resolve().as_posix() != "/home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/parameter-iccs":
        raise RuntimeError("Parameter staging path differs from assigned directory")
    checksum = row["archive_sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise RuntimeError("Invalid source digest")
    target = TASK_STAGE / "archives" / (checksum + ".zip")
    if not target.resolve().is_relative_to(TASK_STAGE.resolve()):
        raise RuntimeError("Parameter staging path escaped assigned directory")
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp." + str(os.getpid()))
        shutil.copy2(PILOT / row["archive"], temporary)
        if harness.digest(temporary) != checksum:
            raise RuntimeError("Official archive hash differs while staging")
        temporary.replace(target)
    return target

def extract(row: dict) -> Path:
    archive_path = stage_archive(row)
    if harness.digest(archive_path) != row["archive_sha256"]:
        raise RuntimeError("Official ZIP digest changed")
    with zipfile.ZipFile(archive_path) as archive:
        if row["family"] == "DOVE":
            member = next(n for n in archive.namelist() if n.lower().endswith("reference_implementation.rar"))
            nested = HERE / "build/dove-reference.rar"
            nested.parent.mkdir(parents=True, exist_ok=True)
            nested.write_bytes(archive.read(member))
            destination = HERE / "source/dove-nested"
            destination.mkdir(parents=True, exist_ok=True)

            def windows(path: Path) -> str:
                return subprocess.check_output(["wslpath", "-w", str(path)], text=True).strip()

            extracted = execute(["7zz", "x", str(nested), "-o" + str(destination), "-y"] if platform.system() == "Darwin" else ["/mnt/c/Program Files/7-Zip/7z.exe", "x", windows(nested), "-o" + windows(destination), "-y"], cwd=ROOT)
            save(HERE / "evidence/dove-extract.json", extracted)
            if extracted["exit_code"]:
                raise RuntimeError("Nested official Reference RAR extraction failed")
            instance = destination / row["variant_reference_path"] / "SIG_AlgorithmInstance.h"
            source = instance.parent
            row["reference_path"] = member + "!/" + source.relative_to(destination).as_posix()
            row["source_provenance"] = {
                "archive_sha256": row["archive_sha256"],
                "nested_archive_sha256": harness.digest(nested),
                "source_sha256": {p.relative_to(source).as_posix(): harness.digest(p) for p in source.rglob("*") if p.is_file()},
                "algorithm_modified": False,
            }
            return source
        prefix = source_root(row, archive.namelist())
        shared = PILOT / "adapters/iccs/source/parameters" / row["archive_sha256"]
        destination = TASK_STAGE / "sources" / row["archive_sha256"]
        destination.mkdir(parents=True, exist_ok=True)
        manifest = destination / "source-manifest.json"
        if row.get("variant_reference_path") and manifest.is_file() and (destination / prefix).is_dir():
            row["reference_path"] = prefix
            row["source_provenance"] = {"archive_sha256": row["archive_sha256"], "source_manifest": str(manifest), "source_manifest_sha256": harness.digest(manifest), "algorithm_modified": False}
            return destination / prefix
        hashes = {}
        for info in archive.infolist():
            if info.is_dir() or (not row.get("variant_reference_path") and not info.filename.startswith(prefix + "/")):
                continue
            if row["family"] == "ZEN" and not row.get("variant_reference_path") and not ("/ARM CortexM-4/ZEN_128/crypto_kem/ZEN-128/ref/" in info.filename or re.search(r"/ARM CortexM-3/ZEN_128/(auxfunc|drng)\.[ch]$", info.filename)):
                continue
            relative = Path(info.filename if row.get("variant_reference_path") else info.filename[len(prefix) + 1 :])
            if (relative.suffix.lower() in {".txt", ".pdf", ".exe", ".a", ".so", ".o", ".zip"} and relative.name != "CMakeLists.txt") or any(part.lower() in {"test_vectors", "testvectors"} for part in relative.parts):
                continue
            target = destination / relative
            if not target.resolve().is_relative_to(destination.resolve()):
                raise RuntimeError("Unsafe ZIP member")
            data = archive.read(info)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
        row["reference_path"] = prefix
        row["source_provenance"] = {"archive_sha256": row["archive_sha256"], "source_sha256": hashes, "algorithm_modified": False}
        if row.get("variant_reference_path"):
            save(manifest, row["source_provenance"])
            row["source_provenance"] = {"archive_sha256": row["archive_sha256"], "source_manifest": str(manifest), "source_manifest_sha256": harness.digest(manifest), "algorithm_modified": False}
        return destination / prefix if row.get("variant_reference_path") else destination


def make_recipe(source: Path, row: dict) -> tuple[list[Path], list[str]]:
    files, flags = [], []
    makefile = next((source / name for name in ("Makefile", "makefile") if (source / name).is_file()), None)
    if makefile:
        explicit_targets = re.findall(r"(?m)^([A-Za-z0-9_-]+):", makefile.read_text(errors="replace"))
        targets = [
            "all",
            "genKAT",
            "kat_sig" if row["kind"] == "signature" else "kat_kem",
            *[t for t in explicit_targets if t not in {"clean", "folders", "distclean"} and not t.endswith("verbose")],
            "",
        ]
        for target in dict.fromkeys(targets):
            trial_files, trial_flags = [], []
            dry = execute(["make", "-B", "-n", *([target] if target else [])], cwd=source, timeout=15)
            for line in dry.get("stdout", "").replace("\\\n", " ").splitlines():
                if not re.search(r"(?:gcc|g\+\+|clang|\bcc\b)", line) or ".c" not in line:
                    continue
                try:
                    tokens = shlex.split(line)
                except ValueError:
                    continue
                for index, token in enumerate(tokens):
                    if token.endswith((".c", ".cpp")) and (source / token).is_file():
                        trial_files.append((source / token).resolve())
                    elif token.startswith(("-D", "-I")) and len(token) > 2:
                        trial_flags.append(token)
                    elif token in {"-I", "-D", "-include", "-isystem"} and index + 1 < len(tokens):
                        trial_flags.extend((token, tokens[index + 1]))
            if len(set(trial_files)) > 1 and (len(set(trial_files)) > 5 or any(p.name in {"sign.c", "kem.c", "SIG_lwrdsa128.c"} or "AlgorithmInstance" in p.name for p in trial_files)):
                files, flags = trial_files, trial_flags
                break
    if not files:
        files = list(source.rglob("*.c"))
    files += list(source.rglob("*AlgorithmInstance.c"))
    for path in source.rglob("*AlgorithmInstance.c"):
        files += [p for p in (path.parent / "drng.c", path.parent / "auxfunc.c") if p.is_file()]
    selected = []
    for path in dict.fromkeys(files):
        text = path.read_text(errors="replace")
        rel = path.as_posix().lower()
        has_interface = bool(re.search(r"\b(?:sig|kem)_get_pk_len_bytes\s*\([^;]*\)\s*\{", text))
        required_rng = path.name in {"drng.c", "auxfunc.c"} and any(path.parent.glob("*AlgorithmInstance.c"))
        main_driver = path.name != "ntru_solver.c" and not has_interface and re.search(r"^\s*(?:int|void)\s+main\s*\(", text, re.M)
        if main_driver or re.search(r"_(?:test|bench)\.c$", rel) or (not has_interface and not required_rng and re.search(r"(^|/)(test[^/]*|bench[^/]*|kat[^/]*|main)(/|\.)", rel)):
            continue
        if path.suffix == ".cpp":
            raise RuntimeError("C++ recipe needs an explicit C ABI build entry")
        selected.append(path)
    for name in ("auxfunc.c", "drng.c"):
        copies = [p for p in selected if p.name == name]
        if len(copies) > 1:
            chosen = min(copies, key=lambda p: len(p.relative_to(source).parts))
            selected = [p for p in selected if p.name != name or p == chosen]
    return selected, flags


def build_one(source_row: dict) -> dict:
    ident = source_row.get("variant_id") or re.sub(r"[^a-z0-9]+", "-", source_row["family"].lower()).strip("-") + "-reference-iccs"
    row = {
        **source_row,
        "id": ident,
        "getter": "ngcc_" + ident.replace("-", "_") + "_get_v1",
        "implementation": "Reference C (official ICCS)",
        "hash_backend": "ICCS",
        "uses_iccs": True,
        "experimental": True,
        "algorithm_modified": False,
        "patches": [],
        "build_recipe": "../native/ngcc/parameter_iccs.py",
        "primitive_status": "not_run",
        "build_status": "not_run",
        "adaptation_status": "pending",
        "tls_eligible": False,
        "euf_cma": False,
        "ind_cca": False,
    }
    output = HERE / "build" / ident
    output.mkdir(parents=True, exist_ok=True)
    try:
        source = extract(row)
        adapter_file = HERE / ("fixed_signature_adapter.c" if row["family"] in {"CS", "DOVE"} else "adapter.c")
        if row["family"] == "SQIsignTriangle":
            return build_triangle(row, source, output)
        flags = []
        include_override = None
        if row["family"] == "HARE":
            source = source.parents[1]
            base = source / "_shared/hare_core"
            instance = source / "Reference_Implementation" / row["variant_parameter_set"] / "kr"
            files = [*base.glob("ref/*.c"), *base.glob("common/*.c"), source / "_shared/api_pkc/auxfunc.c", source / "_shared/api_pkc/drng.c", instance / "KEM_AlgorithmInstance.c"]
            include_override = [instance, base / "ref", base / "common", base / "include", source / "_shared/api_pkc"]
        elif row["family"] == "HEP-QC":
            base = source / "Implementations"
            files = [*base.glob("common/*.c"), *base.glob("ref/*.c"), source / "Lib/auxfunc/auxfunc.c", source / "Lib/drng/drng.c"]
            include_override = [base / ("common/" + row["variant_parameter_set"]), base / ("ref/" + row["variant_parameter_set"]), base / "common", base / "ref", source / "Lib/auxfunc", source / "Lib/drng"]
            flags.append("-DHEP_QC_ARCH_REF=1")
        else:
            files, flags = make_recipe(source, row)

        if row["family"] == "CS":
            alias_dir = output / "case-includes"
            alias_dir.mkdir(parents=True, exist_ok=True)
            headers = {path.name.lower(): path for path in source.rglob("*.h")}
            aliases = {}
            for unit in source.rglob("*.c"):
                for requested in re.findall(r'#include\s+"([^"/]+)"', unit.read_text(errors="replace")):
                    canonical = headers.get(requested.lower())
                    if canonical and requested != canonical.name and not (unit.parent / requested).is_file():
                        target = alias_dir / requested
                        target.write_bytes(canonical.read_bytes())
                        aliases[requested] = {"original": str(canonical), "sha256": harness.digest(canonical)}
            flags.append("-I" + str(alias_dir))
            row["source_provenance"]["header_include_aliases"] = aliases
        if row["family"] == "Chinith":
            flags = [flag for flag in flags if flag not in {"-include", "fallbacks.h"}]
            flags.append("-D_GNU_SOURCE")
        if row["family"] == "VDOO" and not any(flag.startswith("-DVDOO_") for flag in flags):
            level = re.search(r"set\(VDOO_LEVEL\s+(\d+)\)", (source / "CMakeLists.txt").read_text())[1]
            flags.append("-DVDOO_" + level)
        if row["family"] == "UVW signature":
            flags.append("-DUSE_API_PKC")
        if row["family"] == "QingLuan" and not any(flag.startswith("-DQINGLUAN_") for flag in flags):
            pass  # Official per-directory include/params.h selects the parameter set.
        if row["family"] == "HARE":
            flags += ["-DHARE_BACKEND_KR=1", "-DHARE_SYMMETRIC_MODE_B=1"]
        if row["family"] == "Rudraksh2":
            files = [p for p in files if p.name != "kex.c"]
        if row["family"] == "DKEM":
            flags += ["-DDKE_FORCE_SCALAR", "-DDKE_HASH=0"]
        if row["family"] == "MORNING-ATLAS":
            flags.append("-DNGCC_SIGNATURE_MESSAGE_LENGTH")
            row["interface_conversion"] = "Convert official signed-message length and writable verification message buffer to the detached TLS signature ABI; original algorithm sources unchanged."
        if row["family"] == "QUBE":
            files = [p for p in files if "/src/common/" not in p.as_posix() or p.name in {"code.c", "crypto_memset.c", "fft.c", "kem.c", "kem_qube.c", "symmetric.c"}]
        if row["family"] == "Octarine":
            counters = output / "counters.c"
            counters.write_text("#include <stdint.h>\nint32_t num_rounds, num_rejects_w, num_rejects_z, num_rejects_h, num_rejects_y, num_rejects_ct0, num_rejects_hint, max_hint_weight;\n")
            files.append(counters)
        if row["family"] == "CS":
            compat = output / "linkage.h"
            compat.write_text('#define MultiplyNTT iccs_header_MultiplyNTT\n#include "ntt.h"\n#undef MultiplyNTT\nstatic void MultiplyNTT(poly *, const poly *, const poly *);\n')
        if row["family"] in {"SQIsign2D2", "CTL"}:
            gmp = PILOT / "adapters/more_signatures/build/gmp-install"
            flags += ["-include", str(gmp / "include/gmp.h")]
        if row.get("parameter_defines"):
            keys = {define.split("=", 1)[0] for define in row["parameter_defines"]}
            flags = [flag for flag in flags if flag.split("=", 1)[0].removeprefix("-D") not in keys and not (row["family"] == "BIKE_MLThre" and re.match(r"-D(?:BIKE_SECURITY_|PARAM(?:64|96|128|256))", flag))] + ["-D" + define for define in row["parameter_defines"]]
        row["parameter_set"] = row.get("variant_parameter_set") or {"HEP-QC": "hep-qc-1-ref-iccs", "HARE": "HARE-128-KR-ref-iccs", "ZEN": "ZEN-128-ref-iccs"}.get(row["family"], Path(row["reference_path"]).name)
        implementation = "official-" + row["archive_sha256"][:16] + "-reference-iccs-unmodified"
        export = output / "exports.map"
        export.write_text("{ global: " + row["getter"] + "; local: *; };\n")
        include_dirs = include_override or sorted({source, *[path.parent for path in source.rglob("*.h")]})
        module = output / "adapter.so"
        rng = next((p / "drng.h" for p in include_dirs if (p / "drng.h").is_file()), None)
        command = [
            "gcc",
            *flags,
            *FLAGS,
            *["-I" + str(path) for path in include_dirs],
            "-I" + str(PILOT / "include"),
            "-DNGCC_GETTER=" + row["getter"],
            '-DNGCC_ALGORITHM="' + row["family"] + '"',
            '-DNGCC_PARAMETER="' + row["parameter_set"] + '"',
            '-DNGCC_IMPLEMENTATION="' + implementation + '"',
        ]
        if row["kind"] == "signature":
            command.append("-DNGCC_SIGNATURE")
        if rng:
            command.append("-DNGCC_ICCS_RNG")
        objects = []
        if row["family"] in {"CS", "Amoeba"}:
            ntt = source / "ntt.c" if row["family"] == "CS" else next(source.rglob("ntt_2s3t.c"))
            obj = output / "ntt.o"
            extra = ["-include", str(output / "linkage.h")] if row["family"] == "CS" else ["-fgnu89-inline"]
            ntt_build = execute(command + [*extra, "-c", str(ntt), "-o", str(obj)], cwd=source)
            save(output / "ntt-build.json", ntt_build)
            if ntt_build["exit_code"]:
                raise RuntimeError("Reference NTT linkage compatibility compilation failed")
            files = [p for p in files if p != ntt]
            objects.append(obj)
        core_text = "\n".join(path.read_text(errors="replace") for path in files)
        if not re.search(r"\b(?:sig|kem)_get_pk_len_bytes\s*\([^;]*\)\s*\{", core_text):
            api = next((p for p in source.rglob("api.h") if "CRYPTO_PUBLICKEYBYTES" in p.read_text(errors="replace")), None)
            if row["family"] == "OPS Digital Signature Algorithm":
                api = output / "native_api.h"
                api.write_text('#include "params.h"\n#include "sign.h"\n')
            if api:
                command.append('-DNGCC_NATIVE_API="' + str(api) + '"')
                files.append(HERE / "raw_api.c")
        command += [
            *[str(path) for path in files],
            *map(str, objects),
            str(adapter_file),
            "-shared",
            "-Wl,-z,defs",
            "-Wl,--version-script=" + str(export),
            "-lm",
            "-lpthread",
            "-lcrypto",
            "-o",
            str(module),
        ]
        if row["family"] in {"SQIsign2D2", "CTL"}:
            command.append(str(PILOT / "adapters/more_signatures/build/gmp-install/lib/libgmp.a"))
        if row["family"] == "CTL":
            command.append("-lquadmath")
        evidence = execute(command, cwd=source, timeout=180)
        evidence.update(row["source_provenance"])
        evidence["adapter_sha256"] = harness.digest(adapter_file)
        row["build_evidence"] = "adapters/parameters/iccs/evidence/" + ident + "-build.json"
        save(PILOT / row["build_evidence"], evidence)
        if evidence["exit_code"] != 0:
            raise RuntimeError("Reference build needs recipe adaptation; see compiler evidence")
        row.update(build_status="pass", module=module.relative_to(PILOT).as_posix(), module_sha256=harness.digest(module))
        save(output / "input.json", row)
        inspection = execute([sys.executable, str(HERE / "build.py"), "descriptor", "--input", str(output / "input.json")], cwd=ROOT, timeout=20)
        save(output / "descriptor.json", inspection)
        if inspection["exit_code"] != 0:
            raise RuntimeError("Compiled descriptor cannot load; see descriptor evidence")
        descriptor = json.loads(inspection["stdout"].split("NGCC_DESCRIPTOR=")[-1])
        row.update(descriptor)
        row.update(adaptation_status="pass", blocked_code=None, blocked_reason=None, tls_eligible=True)
    except Exception as error:
        row.update(adaptation_status="pending", blocked_code="adapter_recipe_pending", blocked_reason=str(error))
    save(output / "result.json", row)
    print(row["family"], row["adaptation_status"], row.get("sizes", {}), flush=True)
    return row


def build_triangle(row: dict, source: Path, output: Path) -> dict:
    implementation = "official-" + row["archive_sha256"][:16] + "-reference-iccs-unmodified"
    variant = row.get("variant_parameter_set", "SQIsignTriangle_lvl1").split("_")[-1]
    row["parameter_set"] = row.get("variant_parameter_set", "lvl1-ref-iccs")
    project = output / "cmake-project"
    project.mkdir(exist_ok=True)
    export = output / "exports.map"
    export.write_text("{ global: " + row["getter"] + "; local: *; };\n")
    definitions = [
        "ENABLE_SIGN",
        "SQISIGN_VARIANT=" + variant,
        "SQISIGN_BUILD_TYPE_REF",
        "NGCC_SIGNATURE",
        "NGCC_ICCS_RNG",
        "NGCC_GETTER=" + row["getter"],
        'NGCC_ALGORITHM="SQIsignTriangle"',
        'NGCC_PARAMETER="' + row["parameter_set"] + '"',
        'NGCC_IMPLEMENTATION="' + implementation + '"',
    ]
    definition_text = " ".join('"' + d.replace('"', '\\"') + '"' for d in definitions)
    code = f'''cmake_minimum_required(VERSION 3.13)
project(ngcc_iccs_triangle C ASM)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
add_subdirectory("{source}" upstream)
add_library(adapter MODULE "{source}/SIG_AlgorithmInstance.c" "{source}/drng.c" "{source}/auxfunc.c" "{HERE}/adapter.c")
target_include_directories(adapter PRIVATE "{source}" "{source}/sqisigntriangle/include" "{source}/sqisigntriangle/src/nistapi/{variant}" "{PILOT}/include")
target_compile_definitions(adapter PRIVATE {definition_text})
target_link_libraries(adapter PRIVATE sqisign_{variant}_test_nistapi pthread)
{cmake_exports("adapter", export)}
set_target_properties(adapter PROPERTIES PREFIX "")
'''
    (project / "CMakeLists.txt").write_text(code)
    gmp = PILOT / "adapters/more_signatures/build/gmp-install"
    configure = execute(
        [
            "cmake",
            "-S",
            str(project),
            "-B",
            str(TASK_STAGE / "build" / row["id"] / "cmake"),
            "-G",
            "Ninja",
            "-DSQISIGN_BUILD_TYPE=ref",
            "-DGMP_LIBRARY=SYSTEM",
            "-DGMP=" + str(gmp / "lib/libgmp.a"),
            "-DGMP_INCLUDE=" + str(gmp / "include"),
            "-DENABLE_TESTS=OFF",
            "-DENABLE_STRICT=OFF",
            "-DENABLE_LTO=OFF",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
            "-DCMAKE_C_FLAGS=" + " ".join(FLAGS),
        ],
        cwd=source,
    )
    built = execute(["cmake", "--build", str(TASK_STAGE / "build" / row["id"] / "cmake"), "--target", "adapter", "-j1"], cwd=source, timeout=300) if configure["exit_code"] == 0 else {}
    row["build_evidence"] = "adapters/parameters/iccs/evidence/" + row["id"] + "-build.json"
    save(PILOT / row["build_evidence"], {"configure": configure, "build": built, **row["source_provenance"]})
    if configure["exit_code"] or built.get("exit_code") != 0:
        raise RuntimeError("Original ref CMake target needs integration; see configure/build evidence")
    module = output / "adapter.so"
    shutil.copy2(TASK_STAGE / "build" / row["id"] / "cmake/adapter.so", module)
    row.update(build_status="pass", module=module.relative_to(PILOT).as_posix(), module_sha256=harness.digest(module))
    save(output / "input.json", row)
    inspection = execute([sys.executable, str(HERE / "build.py"), "descriptor", "--input", str(output / "input.json")], cwd=ROOT, timeout=20)
    save(output / "descriptor.json", inspection)
    if inspection["exit_code"] != 0:
        raise RuntimeError("Reference triangle descriptor cannot load")
    row.update(json.loads(inspection["stdout"].split("NGCC_DESCRIPTOR=")[-1]))
    row.update(adaptation_status="pass", blocked_code=None, blocked_reason=None, tls_eligible=True)
    save(output / "result.json", row)
    print(row["family"], row["adaptation_status"], row["sizes"], flush=True)
    return row


def descriptor(row: dict) -> None:
    module = ctypes.CDLL(str(PILOT / row["module"]))
    getter = getattr(module, row["getter"])
    getter.restype = ctypes.POINTER(harness.Algorithm)
    value = getter().contents
    sizes = {name: int(getattr(value, name)) for name in SIZE_FIELDS}
    if not sizes["public_key_bytes"] or not sizes["secret_key_bytes"]:
        raise RuntimeError("Descriptor key sizes missing")
    identity = {name: getattr(value, name).decode() for name in ("algorithm_id", "parameter_id", "implementation_id")}
    print("NGCC_DESCRIPTOR=" + json.dumps({"sizes": sizes, "descriptor_identity": identity}))


def check_one(row: dict) -> dict:
    if row.get("adaptation_status") != "pass":
        return row
    output = HERE / "build" / row["id"]
    save(output / "probe-input.json", row)
    result = execute([sys.executable, str(HERE / "build.py"), "probe", "--input", str(output / "probe-input.json")], cwd=ROOT, timeout=60)
    row["primitive_evidence"] = "adapters/parameters/iccs/evidence/" + row["id"] + "-primitive.json"
    if result["exit_code"] == 0:
        value = json.loads(result["stdout"].split("NGCC_RESULT=")[-1])
        result["primitive"] = value
        row.update(primitive_status="pass", primitive_checks=value["checks"])
    else:
        row["primitive_status"] = "fail" if result["exit_code"] is not None else "timeout"
    row["primitive_validation_scope"] = "Observed functional and ABI diagnostics only; failures do not revoke an ICCS adapter's build/registration status."
    save(PILOT / row["primitive_evidence"], result)
    save(output / "result.json", row)
    print(row["family"], "functional", row["primitive_status"], flush=True)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="build", choices=("discover", "build", "candidate", "merge", "check", "descriptor", "probe", "materials", "material"))
    parser.add_argument("--family")
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.action == "descriptor":
        descriptor(json.loads(args.input.read_text()))
        return
    if args.action == "probe":
        print("NGCC_RESULT=" + json.dumps(harness.primitive(json.loads(args.input.read_text()))))
        return
    if args.action == "material":
        from profiles.tls.reference_materials import prepare

        row = json.loads(args.input.read_text())
        identity = "auth-ngcc-" + row["id"]
        print(json.dumps({"identity": identity, "prepared": bool(prepare([identity]))}))
        return
    if args.action == "materials":
        from native.ngcc.registry import algorithms

        rows = [row for row in algorithms() if row["kind"] == "signature" and row.get("adaptation_status") == "pass"]
        outcomes = []

        def prepare_one(row: dict) -> dict:
            output = HERE / "build" / row["id"]
            output.mkdir(parents=True, exist_ok=True)
            save(output / "material-input.json", row)
            result = execute([sys.executable, str(HERE / "build.py"), "material", "--input", str(output / "material-input.json")], cwd=ROOT, timeout=60)
            record = {
                "id": row["id"],
                "family": row["family"],
                "status": "pass" if result["exit_code"] == 0 else "timeout" if result["exit_code"] is None else "fail",
                "exit_code": result["exit_code"],
                "detail": result.get("stderr", "")[-1500:],
            }
            print(row["family"], "certificate", record["status"], flush=True)
            return record

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            for outcome in workers.map(prepare_one, rows):
                outcomes.append(outcome)
                save(PILOT / "reports/iccs-materials.json", {"results": outcomes})
        return
    require_native_host()
    if platform.system() not in {"Linux", "Darwin"} and args.action != "discover":
        raise RuntimeError("Compile and run C in WSL/Linux")
    if args.action == "discover":
        print("ICCS candidates:", len(discover()))
        return
    catalogue = HERE / "catalogue.json"
    rows = json.loads(catalogue.read_text()) if catalogue.exists() else discover()
    selected = [row for row in rows if (not args.family or row["family"] == args.family) and row["family"] not in args.exclude]
    if args.action == "candidate":
        if len(selected) != 1:
            raise RuntimeError("A candidate build requires exactly one named family")
        build_one(selected[0])
        return
    if args.action == "merge":
        results = {}
        for path in (HERE / "build").glob("*/result.json"):
            record = json.loads(path.read_text())
            results[record["family"]] = record
        save(HERE / "result.json", [results[row["family"]] for row in rows if row["family"] in results])
        return
    previous = {row["family"]: row for row in json.loads((HERE / "result.json").read_text())} if (HERE / "result.json").exists() else {}
    if args.pending:
        selected = [row for row in selected if previous.get(row["family"], {}).get("adaptation_status") != "pass"]
    if args.action == "check":
        selected = [previous[row["family"]] for row in selected if row["family"] in previous]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        for row in workers.map(check_one if args.action == "check" else build_one, selected):
            previous[row["family"]] = row
            save(HERE / "result.json", [previous[item["family"]] for item in rows if item["family"] in previous])
    print(json.dumps({"attempted": len(selected), "adapted": sum(row.get("adaptation_status") == "pass" for row in previous.values())}))


if __name__ == "__main__":
    main()
