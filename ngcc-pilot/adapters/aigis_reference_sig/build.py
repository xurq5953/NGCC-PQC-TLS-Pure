"""Recheck exact official Aigis-Sig+ Reference C behavior before considering patches."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import ctypes
import hashlib
import json
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
LEGACY = HERE.parent / "aigis"
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402

ARCHIVE_HASH = "88242576a3ae8f9d090b0c9045020f04ee9b5ae828e01b839f25267959e9c7ea"
REFERENCE = "Implementations/Implementations/Reference_Implementation/Aigis-Sig+-I"
SOURCES = "sign.c polyvec.c packing.c poly.c reduce.c ntt.c rounding.c fips202.c hashkdf.c pspm.c".split()
FLAGS = "-std=c11 -O2 -march=x86-64 -mno-avx -mno-avx2 -mno-aes -mno-pclmul -fno-tree-vectorize -fno-tree-slp-vectorize -fPIC -fvisibility=hidden".split()
GETTER = "ngcc_aigis_sig_plus_i_sha3_get_v1"
ADAPTER_INPUT_HASHES = {
    "sig_adapter.c": "5a23469748fd5afb869f3bd53dc8a515672363dae727565571b8274b09ba7945",
    "os_random.c": "f36e74b799902e08440e592f9c7e7604f00da6b2e50dc82f3ff6ad28fea4ee08",
    "os_random.h": "0a1d4c7761c06e765f9341b853eec51e46196e2b8ab6b7c22b0cf896a3c0c6a5",
}


def write(path: Path, value: object) -> None:
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def execute(command: list[str], timeout: int = 90, **kwargs) -> dict:
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=timeout, **kwargs)
        return dict(command=command, exit_code=p.returncode, stdout=p.stdout, stderr=p.stderr)
    except subprocess.TimeoutExpired as error:
        return dict(command=command, timeout_seconds=timeout, stdout=str(error.stdout or ""), stderr=str(error.stderr or ""), exit_code=None)


def main() -> None:
    variant = sys.argv[1] if len(sys.argv) > 1 else "original"
    if variant == "--one":
        print("NGCC_RESULT=" + json.dumps(harness.primitive(json.loads(Path(sys.argv[2]).read_text()))))
        return
    if variant != "original":
        raise ValueError("Only exact unmodified official Reference C is supported")
    for name, expected in ADAPTER_INPUT_HASHES.items():
        if harness.digest(LEGACY / name) != expected:
            raise RuntimeError("Adapter input changed: " + name)
    archive_path = PILOT / "downloads/Aigis-Sig+.zip"
    if harness.digest(archive_path) != ARCHIVE_HASH:
        raise RuntimeError("Official ZIP digest changed")
    build = HERE / "build" / variant
    source = build / "source"
    source.mkdir(exist_ok=True, parents=True)
    originals = {}
    with zipfile.ZipFile(archive_path) as archive:
        for name in archive.namelist():
            if not name.startswith(REFERENCE + "/"):
                continue
            relative = name[len(REFERENCE) + 1 :]
            if relative not in SOURCES and not relative.endswith(".h"):
                continue
            target = source / relative
            if not target.resolve().is_relative_to(source.resolve()):
                raise RuntimeError("Unsafe ZIP member")
            raw = archive.read(name)
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(raw)
            originals[relative] = hashlib.sha256(raw).hexdigest()
    implementation = "official-88242576a3ae8f9d-reference-unmodified"
    adapter = (LEGACY / "sig_adapter.c").read_text()
    adapter = adapter.replace('"aigis-sig-plus"', '"Aigis-Sig+"').replace('"official-88242576a3ae8f9d-reference-local-fix1"', '"' + implementation + '"')
    adapter = adapter.replace("ngcc_aigis_sig_i_get_v1", GETTER)
    (build / "adapter.c").write_text(adapter)
    export = build / "exports.map"
    export.write_text("{ global: " + GETTER + "; local: *; };\n")
    module = build / "adapter.so"
    common = ["gcc", *FLAGS, "-DPARAMS=1", "-DUSE_SHA3", "-I" + str(source), "-I" + str(LEGACY), "-I" + str(PILOT / "include")]
    sources = [*[str(source / name) for name in SOURCES], str(LEGACY / "os_random.c")]
    compile_module = execute(common + sources + [str(build / "adapter.c"), "-shared", "-Wl,-z,defs", "-Wl,--version-script=" + str(export), "-o", str(module)])
    evidence = HERE / "evidence"
    write(evidence / f"{variant}-build.json", {**compile_module, "archive_sha256": ARCHIVE_HASH, "source_sha256": originals, "algorithm_modified": False, "patches": []})
    if compile_module["exit_code"]:
        raise RuntimeError("Compile failed")
    row = dict(next(row for row in json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"] if row["family"] == "Aigis-Sig+"))
    row.update(
        id="aigis-sig-plus-i-sha3",
        getter=GETTER,
        module=module.relative_to(PILOT).as_posix(),
        module_sha256=harness.digest(module),
        reference_path=REFERENCE,
        implementation="Reference C",
        parameter_set="I-sha3",
        signature_length_mode="variable",
        hash_variant="official USE_SHA3 non-ICCS",
        build_status="pass",
        primitive_status="not_run",
        tls_eligible=False,
    )
    lib = ctypes.CDLL(str(module))
    fn = getattr(lib, GETTER)
    fn.restype = ctypes.POINTER(harness.Algorithm)
    descriptor = fn().contents
    row["sizes"] = {name: int(getattr(descriptor, name)) for name in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
    row["descriptor_identity"] = {name: getattr(descriptor, name).decode() for name in ("algorithm_id", "parameter_id", "implementation_id")}
    write(build / "input.json", row)
    primitive = execute([sys.executable, str(HERE / "build.py"), "--one", str(build / "input.json")])
    if primitive["exit_code"] == 0:
        result = json.loads(primitive["stdout"].split("NGCC_RESULT=")[-1])
        primitive["primitive"] = result
        row.update(primitive_status="pass", tls_eligible=result["tls_field_size_necessary_conditions"], primitive_checks=result["checks"])
    else:
        row.update(primitive_status="fail", blocked_reason="Unmodified Reference primitive failed; inspecting exact runtime evidence")
    write(evidence / f"{variant}-primitive.json", primitive)
    raw = build / "raw-probe"
    raw_build = execute(common + sources + [str(HERE / "raw_probe.c"), "-o", str(raw)])
    raw_run = execute([str(raw)]) if raw_build["exit_code"] == 0 else {}
    write(evidence / f"{variant}-raw.json", dict(build=raw_build, run=raw_run))
    row.update(
        build_evidence=(evidence / f"{variant}-build.json").relative_to(PILOT).as_posix(),
        primitive_evidence=(evidence / f"{variant}-primitive.json").relative_to(PILOT).as_posix(),
        algorithm_modified=False,
        patches=[],
    )
    write(HERE / "result.json", [row])
    from finalize import finalize

    finalize()
    print(
        json.dumps(
            {"variant": variant, "primitive_exit": primitive["exit_code"], "raw_exit": raw_run.get("exit_code"), "sizes": row["sizes"], "raw_stdout": raw_run.get("stdout")}, ensure_ascii=False
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
