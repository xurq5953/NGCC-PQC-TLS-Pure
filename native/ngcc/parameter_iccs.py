"""Isolated official ICCS Reference parameter inventory and native adapter builds."""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import require_native_host

from .registry import PILOT, ROOT, digest

OWNER = PILOT / "adapters/parameters/iccs"
SHARED = PILOT / "adapters/iccs"
LEGACY_IDS = {"dtru-dtru-768": "dtru-reference-iccs", "zen-zen-128": "zen-reference-iccs"}


def save(path: Path, value: object) -> None:
    if path == OWNER / "result.json" and os.environ.get("NGCC_ICCS_CHILD"):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def parameter_root(name: str) -> str | None:
    parts = list(Path(name).parts)
    markers = [index for index, part in enumerate(parts[:-1]) if (part.lower().endswith("reference_implementation") or part.lower() in {"reference implementation", "reference"})]
    if not markers:
        return None
    index = markers[-1]
    root = parts[: index + 1]
    if "CTL" in name and "Reference_Implementation/crypto_kem/Implementations/" in name:
        return name.split("/KEM_AlgorithmInstance.h")[0] if name.endswith("/KEM_AlgorithmInstance.h") else None
    following = parts[index + 1 : -1]
    if following:
        first = following[0]
        if first.lower() in {"x86", "x64", "arm", "arm64", "aarch64"} and len(following) > 1:
            root += following[:2]
        elif first in {"Rhyme-SM3", "Rhyme-SHAKE"} and len(following) > 1:
            root += following[:2]
        elif first.lower() not in {"kat", "src", "api", "include", "lib", "libs", "common", "_shared", "build", "test", "tests", "api_pkc", "scheme", "reference"}:
            root.append(first)
    return "/".join(root)


def inventory() -> dict:
    baseline = [row for row in json.loads((PILOT / "registry.json").read_text())["algorithms"] if row.get("uses_iccs") or row["family"] in {"DARTS", "Phoenix", "COMPASS-SIG", "FLIT", "Rhyme"}]
    initial = json.loads((PILOT / "parameters.json").read_text())["parameters"]
    parameters = []
    exclusions = []
    for base in baseline:
        archive_path = PILOT / base["archive"]
        if digest(archive_path) != base["archive_sha256"]:
            raise RuntimeError("Official archive differs: " + base["family"])
        with zipfile.ZipFile(archive_path) as archive:
            names = archive.namelist()
            roots = set()
            for name in names:
                if Path(name).name.lower() not in {"api.h", "sig_algorithminstance.h", "kem_algorithminstance.h", "makefile", "cmakelists.txt", "params.h", "parameters.h"}:
                    continue
                root = parameter_root(name)
                if root and not any(part.lower() in {"_shared", "test_vectors", "testvectors"} for part in Path(root).parts):
                    roots.add(root)
            if base["family"] == "DARTS":
                roots = {root for root in roots if "fips202" not in root.lower()}
            if base["family"] == "Phoenix":
                roots = {root for root in roots if "sm3" in root.lower()}
            if base["family"] == "Rhyme":
                roots = {root for root in roots if "sm3" in root.lower()}
            if base["family"] == "DOVE":
                nested = SHARED / "source/dove-nested"
                roots = {path.parent.relative_to(nested).as_posix() for path in nested.rglob("SIG_AlgorithmInstance.h") if "/Reference_Implementation/" in path.as_posix()}
            if base["family"] == "SQIsignTriangle":
                roots = {match[0] for name in names if (match := re.findall(r"(.*/SQIsignTriangle_lvl[12356])(?:/|$)", name))}
            if base["family"] == "HEP-QC":
                roots = {"Implementations@hep-qc-" + level for level in ("1", "3", "5", "7")}
            if base["family"] == "BIKE_MLThre":
                roots = {"Implementations/reference@BIKE_SECURITY_" + level for level in ("128", "192", "256", "512")}
            if not roots:
                roots.add(base.get("reference_path", "").split(" (")[0])
            # A directory cannot be both a parameter and a container for distinct parameter roots.
            roots = {root for root in roots if not any(other.startswith(root + "/") for other in roots) and Path(root).name.lower() not in {"bench", "benchmarks", "tests", "test", "examples", "apps"}}
            seen = set()
            for root in sorted(roots, key=lambda path: ("self-assesment" in path.lower() or "self-assessment" in path.lower(), "aarch64" in path.lower() or "/arm" in path.lower(), len(path), path)):
                parameter = root.split("@", 1)[1] if "@" in root else Path(root).name
                # Keep package variant identity, while architecture-only duplicates select the original Reference path.
                if parameter.lower() in {"reference", "reference_implementation", "implementations", "implementation"}:
                    parameter = base.get("parameter_set") or parameter
                key = parameter.lower()
                if key in seen:
                    exclusions.append({"family": base["family"], "reference_path": root, "reason": "duplicate architecture/package for same named parameter"})
                    continue
                seen.add(key)
                ident = slug(base["family"] + "-" + parameter)
                record = {key: base[key] for key in ("family", "kind", "archive", "archive_sha256", "source_url", "official_rank")}
                record.update(
                    id=ident,
                    base_id=base["id"],
                    parameter_set=parameter,
                    reference_path=root,
                    uses_iccs=True,
                    implementation="Reference C (official ICCS)",
                    hash_backend="ICCS",
                    security_bits=None,
                    quantum_security_bits=None,
                    build_status="not_run",
                    primitive_status="not_run",
                    evp_status="not_run",
                    tls_status="not_run",
                    source_files=[name for name in names if name.startswith(root + "/") and name.endswith((".c", ".h"))],
                )
                if "@" in root:
                    record["reference_path"] = root.split("@", 1)[0]
                if base["family"] == "BIKE_MLThre":
                    record["parameter_defines"] = [parameter]
                    record["parameter_definition_evidence"] = "Implementations/reference/defs.h"
                if base["family"] == "Galas Signature":
                    instance = parameter.upper().replace("-", "_")
                    record["parameter_defines"] = ["GALAS_INSTANCE=" + instance, 'GALAS_INSTANCE_NAME="' + parameter + '"']
                    record["parameter_definition_evidence"] = root + "/Makefile:ALL_INSTANCES"
                if base["family"] == "QingLuan":
                    macro = parameter.upper().replace("-", "_")
                    header = root + "/api_pkc/SIG_AlgorithmInstance.h"
                    if macro not in archive.read(header).decode(errors="replace"):
                        raise RuntimeError("QingLuan API parameter identity macro differs from its directory")
                    record["parameter_defines"] = [macro]
                    record["parameter_definition_evidence"] = header
                identities = [str(base.get("parameter_set", "")), str(base.get("descriptor_identity", {}).get("parameter_id", ""))]
                same = any(slug(identity) == slug(parameter) or slug(identity).startswith(slug(parameter) + "-") for identity in identities)
                same = same or (base.get("reference_path", "").split(" (")[0] == record["reference_path"] and base["family"] not in {"HEP-QC", "BIKE_MLThre"})
                if base["family"] == "BIKE_MLThre":
                    same = parameter == "BIKE_SECURITY_128"
                if base["family"] == "HEP-QC":
                    same = parameter == "hep-qc-1"
                if same or ident in LEGACY_IDS:
                    record["legacy_id"] = LEGACY_IDS.get(ident, base["id"])
                    record["current_parameter"] = True
                parameters.append(record)
            family_roots = {row["reference_path"] for row in parameters if row["family"] == base["family"]}
            for old in [row for row in initial if row["family"] == base["family"]]:
                if old.get("reference_path") not in family_roots:
                    exclusions.append({
                        "family": base["family"],
                        "id": old["id"],
                        "reference_path": old.get("reference_path"),
                        "reason": "internal API directory or duplicate implementation; represented by canonical parameter root",
                    })
    value = {"parameters": parameters, "excluded_initial_candidates": exclusions, "family_counts": dict(Counter(row["family"] for row in parameters))}
    save(OWNER / "inventory.json", value)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default=os.environ.get("NGCC_ICCS_ACTION", "inspect"), choices=["inspect"])
    parser.parse_args()
    value = inventory()
    print(
        json.dumps({"families": len(value["family_counts"]), "parameters": len(value["parameters"]), "family_counts": value["family_counts"], "exclusions": len(value["excluded_initial_candidates"])})
    )


def prepare_builder() -> object:
    """Keep adapter changes and compiler outputs inside this owner's directory."""
    OWNER.mkdir(parents=True, exist_ok=True)
    for name in ("adapter.c", "raw_api.c"):
        data = (SHARED / name).read_bytes().replace(b'../../../native/compat/random.h', b'../../../../native/compat/random.h')
        if not (OWNER / name).exists() or (OWNER / name).read_bytes() != data:
            (OWNER / name).write_bytes(data)
    original_guard = "    if (!sig || !pk || (!msg && msg_len) || pk_len != descriptor.public_key_bytes || sig_len > descriptor.signature_bytes_max) return NGCC_ERR_INVALID;"
    fixed = (SHARED / "adapter.c").read_text().replace('../../../native/compat/random.h', '../../../../native/compat/random.h')
    if original_guard not in fixed:
        raise RuntimeError("Reviewed signature-length ABI integration point changed")
    fixed = fixed.replace(original_guard, original_guard + "\n    if (sig_len != descriptor.signature_bytes_max) return NGCC_ERR_INVALID;")
    (OWNER / "fixed_signature_adapter.c").write_text(fixed)
    text = (SHARED / "build.py").read_text()
    text = text.replace("_PlatformPath(__file__).resolve().parents[3]", "_PlatformPath(__file__).resolve().parents[4]")
    text = text.replace("PILOT = HERE.parents[1]", "PILOT = HERE.parents[2]")
    text = text.replace('HERE.parent / "more_signatures/build/gmp-install"', 'PILOT / "adapters/more_signatures/build/gmp-install"')
    text = text.replace('HERE.parent / "more_signatures/', 'PILOT / "adapters/more_signatures/')
    text = text.replace('"adapters/iccs/evidence/"', '"adapters/parameters/iccs/evidence/"')
    text = text.replace('"build_recipe": "adapters/iccs/build.py"', '"build_recipe": "../native/ngcc/parameter_iccs.py"')
    text = text.replace(
        "        source = extract(row)", '        source = extract(row)\n        adapter_file = HERE / ("fixed_signature_adapter.c" if row["family"] in {"CS", "DOVE"} else "adapter.c")'
    )
    text = text.replace('str(HERE / "adapter.c")', "str(adapter_file)")
    text = text.replace('harness.digest(HERE / "adapter.c")', "harness.digest(adapter_file)")
    case_headers = """
        if row["family"] == "CS":
            alias_dir = output / "case-includes"
            alias_dir.mkdir(parents=True, exist_ok=True)
            headers = {path.name.lower(): path for path in source.rglob("*.h")}
            aliases = {}
            for unit in source.rglob("*.c"):
                for requested in re.findall(r'#include\\s+"([^"/]+)"', unit.read_text(errors="replace")):
                    canonical = headers.get(requested.lower())
                    if canonical and requested != canonical.name and not (unit.parent / requested).is_file():
                        target = alias_dir / requested
                        target.write_bytes(canonical.read_bytes())
                        aliases[requested] = {"original": str(canonical), "sha256": harness.digest(canonical)}
            flags.append("-I" + str(alias_dir))
            row["source_provenance"]["header_include_aliases"] = aliases
"""
    text = text.replace('        if row["family"] == "Chinith":', case_headers + '        if row["family"] == "Chinith":')
    text = text.replace(
        'destination = HERE / "source/parameters" / row["archive_sha256"] if row.get("variant_reference_path") else HERE / "source" / row["id"] / hashlib.sha256(prefix.encode()).hexdigest()[:12]',
        'shared = PILOT / "adapters/iccs/source/parameters" / row["archive_sha256"]\n'
        '        destination = shared if row.get("variant_reference_path") and (shared / "source-manifest.json").is_file()'
        ' and (shared / prefix).is_dir() else HERE / "source/parameters" / row["archive_sha256"]',
    )
    text = text.replace('or "test_vectors" in str(relative).lower()', 'or any(part.lower() in {"test_vectors", "testvectors"} for part in relative.parts)')
    text = text.replace('if row.get("variant_reference_path") and manifest.is_file():', 'if row.get("variant_reference_path") and manifest.is_file() and (destination / prefix).is_dir():')
    # The parent explicitly assigned this task-specific ext4 directory. Resolve it
    # before creating source/object trees, and leave final modules in OWNER.
    stage_helpers = """
from native.platform_support import cache_root
TASK_STAGE = cache_root() / "parameter-iccs"
def stage_archive(row: dict) -> Path:
    import shutil
    if TASK_STAGE.resolve() != cache_root() / "parameter-iccs":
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

"""
    text = text.replace("import argparse", "import argparse\nimport os\nimport shutil", 1)
    text = text.replace("def extract(row: dict) -> Path:", stage_helpers + "def extract(row: dict) -> Path:")
    text = text.replace('    archive_path = PILOT / row["archive"]', "    archive_path = stage_archive(row)")
    text = re.sub(r"(?m)^        destination = .*\n", '        destination = TASK_STAGE / "sources" / row["archive_sha256"]\n', text)
    text = text.replace('str(output / "cmake")', 'str(TASK_STAGE / "build" / row["id"] / "cmake")')
    text = text.replace('module = output / "cmake/adapter.so"', 'module = output / "adapter.so"\n    shutil.copy2(TASK_STAGE / "build" / row["id"] / "cmake/adapter.so", module)')
    text = text.replace(
        'instance = min(destination.rglob("SIG_AlgorithmInstance.h"), key=lambda p: ("128" not in str(p), "classic" not in str(p), len(str(p))))',
        'instance = destination / row["variant_reference_path"] / "SIG_AlgorithmInstance.h"',
    )
    text = text.replace(
        'if row["family"] == "HARE":\n            base = source / "_shared/hare_core"\n            instance = source / "Reference_Implementation/HARE-128/kr"',
        'if row["family"] == "HARE":\n            source = source.parents[1]\n'
        '            base = source / "_shared/hare_core"\n'
        '            instance = source / "Reference_Implementation" / row["variant_parameter_set"] / "kr"',
    )
    text = text.replace('base / "common/hep-qc-1", base / "ref/hep-qc-1"', 'base / ("common/" + row["variant_parameter_set"]), base / ("ref/" + row["variant_parameter_set"])')
    start = text.index('        elif row["family"] == "ZEN":')
    end = text.index("        else:\n            files, flags = make_recipe(source, row)", start)
    text = text[:start] + text[end:]
    text = text.replace(
        '    row["parameter_set"] = "lvl1-ref-iccs"',
        '    variant = row.get("variant_parameter_set", "SQIsignTriangle_lvl1").split("_")[-1]\n    row["parameter_set"] = row.get("variant_parameter_set", "lvl1-ref-iccs")',
    )
    text = text.replace('"SQISIGN_VARIANT=lvl1"', '"SQISIGN_VARIANT=" + variant')
    text = text.replace("src/nistapi/lvl1", "src/nistapi/{variant}").replace("sqisign_lvl1_test_nistapi", "sqisign_{variant}_test_nistapi")
    text = text.replace('"-j4"', '"-j1"')
    text = text.replace('flags.append("-DVDOO_128")', 'level = re.search(r"set\\(VDOO_LEVEL\\s+(\\d+)\\)", (source / "CMakeLists.txt").read_text())[1]\n            flags.append("-DVDOO_" + level)')
    text = text.replace('flags.append("-DQINGLUAN_128")', "pass  # Official per-directory include/params.h selects the parameter set.")
    text = text.replace(
        '        row["parameter_set"] = row.get("variant_parameter_set")',
        '        if row.get("parameter_defines"):\n'
        '            keys = {define.split("=", 1)[0] for define in row["parameter_defines"]}\n'
        '            flags = [flag for flag in flags if flag.split("=", 1)[0].removeprefix("-D") not in keys'
        ' and not (row["family"] == "BIKE_MLThre" and re.match(r"-D(?:BIKE_SECURITY_|PARAM(?:64|96|128|256))", flag))]'
        ' + ["-D" + define for define in row["parameter_defines"]]\n'
        '        row["parameter_set"] = row.get("variant_parameter_set")',
    )
    for required in ('keys = {define.split("=", 1)[0]', 'flags.append("-DVDOO_" + level)', "archive_path = stage_archive(row)"):
        if required not in text:
            raise RuntimeError("Reviewed parameter-builder integration point changed: " + required)
    if not (OWNER / "build.py").exists() or (OWNER / "build.py").read_text() != text:
        temporary = OWNER / ("builder-" + str(os.getpid()) + ".tmp")
        temporary.write_text(text)
        temporary.replace(OWNER / "build.py")
    spec = importlib.util.spec_from_file_location("ngcc_iccs_owned_builder", OWNER / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def diagnostic(builder: object, row: dict, output: Path) -> dict:
    save(output / "input.json", row)
    checked = builder.execute([sys.executable, "-m", "native.ngcc.parameter_iccs", "--probe-file", str(output / "input.json")], cwd=ROOT, timeout=60)
    checked["upstream_stdout_bytes"] = len(checked.get("stdout", "").encode())
    checked["stdout"] = "\n".join(line for line in checked.get("stdout", "").splitlines() if line.startswith("NGCC_RESULT="))
    save(output / "primitive.json", checked)
    row["primitive_status"] = "pass" if checked.get("exit_code") == 0 else "fail" if checked.get("exit_code") is not None else "blocked"
    row["primitive_evidence"] = (output / "primitive.json").relative_to(PILOT).as_posix()
    row["primitive_scope"] = "one key generation and roundtrip with signature message/signature tampering or KEM shared-secret equality"
    row["diagnostic_revision"] = 2
    if checked.get("exit_code") == 0:
        row.pop("runtime_issue", None)
        observed = json.loads(checked["stdout"].split("NGCC_RESULT=")[-1])
        row["primitive_checks"] = observed.get("checks", [])
    else:
        row["runtime_issue"] = "该官方参数集的原语诊断未通过" if checked.get("exit_code") is not None else "该官方参数集的原语诊断超时"
    return row


def build_parameters() -> dict:
    require_native_host()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Compile and run native C only in WSL/Linux")
    value = json.loads((OWNER / "inventory.json").read_text()) if os.environ.get("NGCC_ICCS_CHILD") else inventory()
    builder = prepare_builder()
    family_filter = os.environ.get("NGCC_ICCS_FAMILY")
    baseline = [row for row in json.loads((PILOT / "registry.json").read_text())["algorithms"] if row.get("uses_iccs")]
    outcomes = []
    # One compiler at a time: other algorithm owners and the root integration run concurrently.
    for parameter in value["parameters"]:
        output = OWNER / "build" / parameter["id"]
        cached = output / "result.json"
        if family_filter and parameter["family"] != family_filter:
            if cached.is_file():
                outcomes.append(json.loads(cached.read_text()))
            else:
                outcomes.append(parameter)
            continue
        if cached.is_file() and not os.environ.get("NGCC_ICCS_REBUILD"):
            old = json.loads(cached.read_text())
            if (
                old.get("build_status") == "pass"
                and old.get("primitive_evidence")
                and (parameter["family"] != "Galas Signature" or old.get("parameter_recipe_revision") == 2)
                and (parameter["family"] not in {"CS", "DOVE"} or old.get("adapter_revision") == 3)
            ):
                if old.get("primitive_status") in {"blocked", "timeout"} and old.get("diagnostic_revision") != 2:
                    old = diagnostic(builder, old, output)
                    save(cached, old)
                outcomes.append(old)
                continue
        if not os.environ.get("NGCC_ICCS_REBUILD"):
            generic_path = PILOT / "adapters/parameters/build" / parameter["id"] / "result.json"
            candidates = [json.loads(generic_path.read_text())] if generic_path.is_file() else []
            candidates += [base for base in baseline if base["family"] == parameter["family"] and base.get("descriptor_identity", {}).get("parameter_id") == parameter["parameter_set"]]
            for observed in candidates:
                path_matches = observed.get("reference_path", "").split(" (")[0] == parameter["reference_path"]
                if (
                    observed.get("build_status") != "pass"
                    or not path_matches
                    or observed.get("descriptor_identity", {}).get("parameter_id") != parameter["parameter_set"]
                    or parameter["family"] in {"VDOO", "QingLuan", "Galas Signature", "CS", "DOVE"}
                ):
                    continue
                module = PILOT / observed.get("module", "missing")
                if not module.is_file() or digest(module) != observed.get("module_sha256"):
                    continue
                row = {
                    **observed,
                    **parameter,
                    "build_status": "pass",
                    "primitive_status": observed.get("primitive_status", "not_run"),
                    "evp_status": "not_run",
                    "tls_status": "not_run",
                    "security_bits": None,
                    "quantum_security_bits": None,
                    "claimed_security_bits": None,
                    "claimed_quantum_security_bits": None,
                    "reused_source_evidence": observed.get("build_evidence"),
                    "current_parameter": observed.get("id") == parameter["base_id"],
                }
                save(cached, row)
                outcomes.append(row)
                print(json.dumps({"family": row["family"], "parameter": row["parameter_set"], "build": "pass", "reused_verified_evidence": True}), flush=True)
                break
            else:
                row = None
            if row is not None:
                continue
        row = builder.build_one({**parameter, "variant_id": parameter["id"], "variant_parameter_set": parameter["parameter_set"], "variant_reference_path": parameter["reference_path"]})
        output.mkdir(parents=True, exist_ok=True)
        row.update(
            base_id=parameter["base_id"],
            reference_path=parameter["reference_path"],
            parameter_set=parameter["parameter_set"],
            security_bits=None,
            quantum_security_bits=None,
            claimed_security_bits=None,
            claimed_quantum_security_bits=None,
            evp_status="not_run",
            tls_status="not_run",
        )
        if parameter.get("legacy_id"):
            row["legacy_id"] = parameter["legacy_id"]
            row["current_parameter"] = True
        if row.get("primitive_status") == "timeout":
            row["primitive_status"] = "blocked"
            row["primitive_outcome"] = "timeout"
        row["parameter_recipe_revision"] = 2
        if row["family"] in {"CS", "DOVE"}:
            row["adapter_revision"] = 3
            row["signature_length_mode"] = "fixed"
        if row.get("build_status") == "pass" and row.get("descriptor_identity", {}).get("parameter_id") == row["parameter_set"]:
            row = diagnostic(builder, row, output)
            row["allow_unverified_runtime"] = True
        else:
            row.update(build_status="fail", primitive_status="not_run", adaptation_status="pending", tls_eligible=False)
        save(cached, row)
        outcomes.append(row)
        save(OWNER / "result.json", {"parameters": outcomes, "excluded_initial_candidates": value["excluded_initial_candidates"], "family_counts": value["family_counts"]})
        print(json.dumps({"family": row["family"], "parameter": row["parameter_set"], "build": row["build_status"], "primitive": row.get("primitive_status")}), flush=True)
    result = {"parameters": outcomes, "excluded_initial_candidates": value["excluded_initial_candidates"], "family_counts": value["family_counts"]}
    save(OWNER / "result.json", result)
    return result


def batch_build() -> dict:
    import concurrent.futures

    value = inventory()
    prepare_builder()
    families = list(value["family_counts"])

    def one_family(family: str) -> dict:
        environment = dict(os.environ, NGCC_ICCS_CHILD="1", NGCC_ICCS_FAMILY=family)
        log_path = OWNER / "logs" / (slug(family) + ".log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w") as stream:
            process = subprocess.run([sys.executable, "-m", "native.ngcc.parameter_iccs"], cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT)
        record = {"family": family, "exit_code": process.returncode, "log": str(log_path)}
        print(json.dumps(record), flush=True)
        return record

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs = list(pool.map(one_family, families))
    rows = []
    for parameter in value["parameters"]:
        cached = OWNER / "build" / parameter["id"] / "result.json"
        row = json.loads(cached.read_text()) if cached.is_file() else parameter
        if parameter.get("legacy_id"):
            row["legacy_id"] = parameter["legacy_id"]
            row["current_parameter"] = True
        if row.get("build_status") == "pass":
            row.update(original_security_metadata(row))
        rows.append(row)
    result = {**value, "parameters": rows, "jobs": jobs}
    if len(rows) != len(value["parameters"]) or len({row["id"] for row in rows}) != len(rows):
        raise RuntimeError("ICCS parameter aggregation lost or duplicated an official identity")
    save(OWNER / "result.json", result)
    return result


def primitive_once(row: dict) -> dict:
    """Exercise each parameter without repeating the adapter's existing ABI stress checks."""
    sys.path.insert(0, str(PILOT))
    import harness

    module = ctypes.CDLL(str(PILOT / row["module"]))
    getter = getattr(module, row["getter"])
    getter.restype = ctypes.POINTER(harness.Algorithm)
    algorithm = getter().contents
    assert algorithm.kind == (1 if row["kind"] == "signature" else 2), "descriptor kind differs from parameter"
    pk = (harness.U8 * algorithm.public_key_bytes)()
    sk = (harness.U8 * algorithm.secret_key_bytes)()
    checks = []
    assert algorithm.keypair(pk, len(pk), sk, len(sk)) == 0, "key generation failed"
    checks.append("keypair")
    if algorithm.kind == 1:
        raw = b"NGCC parameter-specific Reference C roundtrip"
        message = (harness.U8 * len(raw)).from_buffer_copy(raw)
        signature = (harness.U8 * algorithm.signature_bytes_max)()
        length = ctypes.c_size_t()
        assert algorithm.sign(signature, len(signature), ctypes.byref(length), message, len(message), sk, len(sk)) == 0, "signature operation failed"
        assert 0 < length.value <= len(signature), "signature length outside descriptor"
        checks.append("sign")
        assert algorithm.verify(signature, length.value, message, len(message), pk, len(pk)) == 0, "verification failed"
        checks.append("verify")
        message[0] ^= 1
        assert algorithm.verify(signature, length.value, message, len(message), pk, len(pk)) != 0, "modified message accepted"
        checks.append("tampered message rejected")
        message[0] ^= 1
        signature[0] ^= 1
        assert algorithm.verify(signature, length.value, message, len(message), pk, len(pk)) != 0, "modified signature accepted"
        checks.append("tampered signature rejected")
        signature[0] ^= 1
        if row["family"] in {"CS", "DOVE"}:
            assert algorithm.verify(signature, length.value - 1, message, len(message), pk, len(pk)) != 0, "truncated signature accepted"
            checks.append("truncated fixed-length signature rejected")
    else:
        ciphertext = (harness.U8 * algorithm.ciphertext_bytes)()
        secret = (harness.U8 * algorithm.shared_secret_bytes)()
        recovered = (harness.U8 * algorithm.shared_secret_bytes)()
        assert algorithm.encaps(ciphertext, len(ciphertext), secret, len(secret), pk, len(pk)) == 0, "encapsulation failed"
        checks.append("encaps")
        assert algorithm.decaps(recovered, len(recovered), ciphertext, len(ciphertext), sk, len(sk)) == 0, "decapsulation failed"
        assert bytes(secret) == bytes(recovered), "shared secrets differ"
        checks += ["decaps", "shared secrets match"]
    return {"checks": checks, "sizes": {name: int(getattr(algorithm, name)) for name in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}}


def original_security_metadata(row: dict) -> dict:
    """Keep active original macro values with their compiler context, without mapping categories."""
    path = PILOT / row.get("build_evidence", "missing")
    if not path.is_file():
        return {}
    evidence = json.loads(path.read_text())
    original = evidence.get("command", [])
    sources = [token for token in original if token.endswith(".c") and "/source/" in token]
    if not sources:
        return {}
    source = next((name for name in sources if "AlgorithmInstance.c" in name), sources[0])
    flags = []
    skip = False
    for index, token in enumerate(original):
        if skip:
            skip = False
            continue
        if token in {"-include", "-isystem", "-I", "-D"} and index + 1 < len(original):
            flags.extend([token, original[index + 1]])
            skip = True
        elif token.startswith(("-D", "-I")):
            flags.append(token)
    command = ["gcc", *flags, "-E", "-dM", source]
    try:
        checked = subprocess.run(command, cwd=evidence.get("cwd") or ROOT, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if checked.returncode:
        return {}
    names = {
        "SECURITY_BITS",
        "CLASSICAL_SECURITY_BITS",
        "QUANTUM_SECURITY_BITS",
        "SECURITY_LEVEL",
        "SECURITY_PARAM",
        "SECURITY_PARAMETER",
        "SECURITY_STRENGTH",
        "LAMBDA",
        "GALAS_INSTANCE",
        "BIKE_SECURITY_128",
        "BIKE_SECURITY_192",
        "BIKE_SECURITY_256",
        "BIKE_SECURITY_512",
    }
    macros = {}
    for name, value in re.findall(r"(?m)^#define (\w+)[ \t]*(.*?)$", checked.stdout):
        if name in names:
            macros[name] = value
    output = OWNER / "build" / row["id"] / "original-security-parameters.json"
    save(output, {"command": command, "cwd": evidence.get("cwd") or str(ROOT), "exit_code": checked.returncode, "active_original_parameters": macros})
    return {"original_security_parameters": macros, "security_parameter_evidence": output.relative_to(PILOT).as_posix()}


def export_result() -> dict:
    value = inventory()
    rows = []
    for parameter in value["parameters"]:
        cached = OWNER / "build" / parameter["id"] / "result.json"
        row = json.loads(cached.read_text()) if cached.is_file() else parameter
        if parameter.get("legacy_id"):
            row["legacy_id"] = parameter["legacy_id"]
            row["current_parameter"] = True
        if row.get("primitive_status") == "timeout":
            row["primitive_status"] = "blocked"
            row["primitive_outcome"] = "timeout"
        if row.get("build_status") == "pass":
            row.update(original_security_metadata(row))
        rows.append(row)
    if len(rows) != len(value["parameters"]) or len({row["id"] for row in rows}) != len(rows):
        raise RuntimeError("ICCS parameter aggregation lost or duplicated a planned identity")
    value["parameters"] = rows
    value["validation_summary"] = {"planned_parameters": len(rows), "build": dict(Counter(row["build_status"] for row in rows)), "primitive": dict(Counter(row["primitive_status"] for row in rows))}
    save(OWNER / "result.json", value)
    return value


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe-file":
        print("NGCC_RESULT=" + json.dumps(primitive_once(json.loads(Path(sys.argv[2]).read_text()))))
    elif os.environ.get("NGCC_ICCS_ACTION") == "export":
        print(json.dumps(export_result()["validation_summary"]))
    elif os.environ.get("NGCC_ICCS_ACTION", "build") == "build":
        result = build_parameters() if os.environ.get("NGCC_ICCS_FAMILY") else batch_build()
        print(
            json.dumps({
                "parameters": len(result["parameters"]),
                "build": dict(Counter(row["build_status"] for row in result["parameters"])),
                "primitive": dict(Counter(row["primitive_status"] for row in result["parameters"])),
            })
        )
    else:
        main()
