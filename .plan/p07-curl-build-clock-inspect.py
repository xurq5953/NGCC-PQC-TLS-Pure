"""Read-only frozen libcurl clock implementation and build metadata proof."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
lock = json.loads((ROOT / ".plan/environment.lock.json").read_text(encoding="utf-8"))
build = Path(lock["runtime_build_root"]) / "build-crypto/build/curl"
header = build / "lib/curl_config.h"
assert header.is_file() and not header.is_symlink()
raw = header.read_text(encoding="utf-8")
macros = {name: bool(re.search(r"^#define " + name + r"(?:\s+1)?\s*$", raw, re.MULTILINE))
    for name in ("HAVE_CLOCK_GETTIME_MONOTONIC_RAW", "HAVE_CLOCK_GETTIME_MONOTONIC", "HAVE_GETTIMEOFDAY")}
library = (ROOT / ".runtime/crypto/install/lib/libcurl.so.4").resolve(strict=True)
assert library.parent == ROOT / ".runtime/crypto/install/lib"
sha = hashlib.sha256(library.read_bytes()).hexdigest()
binary = ROOT / ".runtime/crypto/install/bin/curl"
assert lock["native_artifact_sha256"][str(binary)] == hashlib.sha256(binary.read_bytes()).hexdigest()
library_pin = lock["native_artifact_sha256"].get(str(library))
assert library_pin is None or library_pin == sha
environment = {key: value for key, value in os.environ.items() if not key.startswith("LD_")}
linkage = subprocess.run(["/usr/bin/ldd", str(binary)], capture_output=True, check=True, timeout=10, env=environment)
line = next(value.strip() for value in linkage.stdout.decode("ascii").splitlines() if "libcurl.so.4 => " in value)
assert Path(line.split(" => ", 1)[1].split(" (", 1)[0]).resolve(strict=True) == library
result = subprocess.run(["/usr/bin/objdump", "-d", "--disassemble=curlx_now", str(library)],
    capture_output=True, check=True, timeout=10)
assembly = result.stdout.decode("ascii", errors="strict")
assert len(assembly) < 16384
assert "<curlx_now>:" in assembly and "clock_gettime" in assembly
value = {"diagnostic_only": True, "read_only": True, "no_mutation": True,
    "header": str(header), "header_sha256": hashlib.sha256(raw.encode()).hexdigest(), "macros": macros,
    "library": str(library), "curl_binary_sha256_matches_frozen_lock": True, "actual_linkage_verified": True,
    "library_individually_pinned_in_native_artifact_sha256": library_pin is not None, "library_sha256": sha,
    "curlx_now_disassembly": assembly}
(ROOT / ".plan/reviews/P07-frozen-curl-clock-build-proof.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"macros": macros, "curl_binary_sha256_matches_frozen_lock": True, "actual_linkage_verified": True,
    "library_individually_pinned_in_native_artifact_sha256": library_pin is not None, "curlx_now_disassembly": assembly}))
