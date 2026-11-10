"""Build the two NGCC reference adapters without CMake or network access."""

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))
#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NEV = ROOT / "upstream/NEV/Implementations/Reference_Implementation/NEV-C1"
NSS = ROOT / "upstream/NSS-HQC/Implementations and Test_Vectors/Implementations/Reference_Implementation/HQC-128"
FLAGS = ["-std=c11", "-O3", "-fomit-frame-pointer", "-march=x86-64", "-mno-avx", "-fPIC", "-fvisibility=hidden", "-ffunction-sections", "-fdata-sections"]
NEV_SOURCES = [NEV / name for name in ["poly.c", "ntt.c", "owpke.c", "verify.c", "sample.c", "pack.c", "cca.c", "cpa.c", "symmetrics/hashkdf.c", "symmetrics/fips202.c"]]
NSS_SOURCES = [NSS / name for name in ["nss_hqc_core.c", "code_layer.c"]]

def build_all(output_dir=None, compiler=None, algorithm="all"):
    output = Path(output_dir) if output_dir else ROOT / "build/modules"
    output.mkdir(parents=True, exist_ok=True)
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    compiler = compiler or os.environ.get("NGCC_CC", "gcc")
    configs = [
        ("nev", NEV_SOURCES, [NEV, NEV / "symmetrics"], ["-DPARAMS=10", "-DUSE_SHA3"], "nev_adapter.c", "ngcc_nev_reference.so", "exports_nev.map"),
        ("nss_hqc", NSS_SOURCES, [NSS], ["-pthread"], "nss_hqc_adapter.c", "ngcc_nss_hqc_reference.so", "exports_nss_hqc.map"),
    ]
    results = []
    for name, sources, include_dirs, defines, wrapper, filename, export_map in configs:
        if algorithm not in ("all", name):
            continue
        module = output / filename
        command = [compiler, *FLAGS, *defines, "-I" + str(ROOT / "include"), "-I" + str(HERE)]
        command += ["-I" + str(path) for path in include_dirs]
        command += ["-shared", *map(str, sources), str(HERE / wrapper), str(HERE / "os_random.c")]
        command += ["-Wl,-z,defs", "-Wl,--gc-sections", "-Wl,--version-script=" + str(HERE / export_map), "-o", str(module)]
        completed = subprocess.run(command, text=True, capture_output=True)
        log_path = logs / ("other_kem_" + name + "_build.log")
        log_path.write_text("COMMAND (JSON argv)\n" + json.dumps(command) + "\nSTDOUT\n" + completed.stdout + "\nSTDERR\n" + completed.stderr, encoding="utf-8")
        result = {"algorithm": name, "build_pass": completed.returncode == 0, "returncode": completed.returncode, "module": str(module), "log": str(log_path), "command": command}
        if completed.returncode == 0:
            symbols = subprocess.check_output(["nm", "-D", "--defined-only", str(module)], text=True)
            result["exported_symbols"] = [line.split()[-1] for line in symbols.splitlines()]
            result["module_sha256"] = hashlib.sha256(module.read_bytes()).hexdigest()
        results.append(result)
    report = {"compiler": subprocess.check_output([compiler, "--version"], text=True).splitlines()[0], "results": results, "tls_status": "not_implemented"}
    (logs / "other_kem_build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--cc")
    parser.add_argument("--algorithm", choices=("all", "nev", "nss_hqc"), default="all")
    args = parser.parse_args()
    report = build_all(args.output_dir, args.cc, args.algorithm)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if all(item["build_pass"] for item in report["results"]) else 1)
