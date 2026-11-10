"""Build the submitted TRINE Reference implementation without its KAT RNG.

The source list follows upstream CMakeLists.txt's normal SHA3 target. The
upstream Makefile still refers to meds.o although this archive has trine.c.
"""

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))
#!/usr/bin/env python3
import hashlib
import json
import os
import platform
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UPSTREAM = ROOT / "upstream/TRINE/Implementations/Reference_Implementation/TRINE-128-balanced"
SOURCES = ["trine.c", "util.c", "field.c", "matrixmod.c", "matrixelim.c", "triform.c", "canonical.c", "corank1.c", "trine_expand.c", "trine_codec.c", "bitstream.c", "hashkdf.c", "fips202.c"]
FLAGS = ["-std=c11", "-O3", "-fomit-frame-pointer", "-march=x86-64", "-mno-avx", "-fPIC", "-fvisibility=hidden", "-DPARAMS=1", "-DUSE_SHA3"]

def main():
    output_dir = ROOT / "build/modules"
    output_dir.mkdir(parents=True, exist_ok=True)
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    output = output_dir / "libngcc_trine.so"
    compiler = os.environ.get("CC", "gcc")
    cmd = [compiler, *FLAGS, "-I", str(ROOT / "include"), "-I", str(UPSTREAM), "-shared", str(HERE / "adapter.c"), str(HERE / "randombytes_os.c"), *[str(UPSTREAM / f) for f in SOURCES], "-Wl,--no-undefined", "-Wl,--version-script=" + str(HERE / "exports.map"), "-o", str(output)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    (logs / "trine-build.log").write_text(proc.stdout + proc.stderr)
    sources = [HERE / "adapter.c", HERE / "randombytes_os.c", ROOT / "include/ngcc_adapter.h", *[UPSTREAM / f for f in SOURCES], *sorted(UPSTREAM.glob("*.h"))]
    record = {
        "algorithm_id": "ngcc-trine", "parameter_id": "balanced-i-sha3", "implementation_id": "reference-sha3",
        "hash_backend": "USE_SHA3: upstream SHAKE256 in hashkdf.c/fips202.c",
        "upstream_archive_sha256": hashlib.sha256((ROOT / "downloads/TRINE.zip").read_bytes()).hexdigest(),
        "compiler": subprocess.check_output([compiler, "--version"], text=True).splitlines()[0],
        "machine": platform.machine(), "command": cmd, "returncode": proc.returncode,
        "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
        "library": str(output.relative_to(ROOT)), "getter": "ngcc_trine_get_v1", "tls_pass": False,
        "tls_status": "not_tested"
    }
    if proc.returncode == 0:
        record["library_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
        record["exports"] = subprocess.check_output(["nm", "-D", "--defined-only", str(output)], text=True)
    (logs / "trine-build.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps({k: record[k] for k in ["algorithm_id", "parameter_id", "implementation_id", "returncode", "library", "getter"]}))
    if proc.returncode:
        print(proc.stderr)
        raise SystemExit(proc.returncode)

if __name__ == "__main__":
    main()
