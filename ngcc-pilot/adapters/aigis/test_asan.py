#!/usr/bin/env python3
"""Run native ASan cases against prepared sources and an original KEM control."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import build

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run(kind, original=False):
    config = build.CONFIG[kind]
    stage = config["upstream"] if original else HERE / "build" / f"{kind}-source"
    name = f"aigis-{kind}-{'original-' if original else ''}asan"
    output = HERE / "build" / name
    flags = build.FLAGS + ["-fsanitize=address", "-fno-omit-frame-pointer", "-g"]
    command = [shutil.which("gcc"), *flags, "-DPARAMS=1", "-DUSE_SHA3"]
    if kind == "enc":
        command += ["-DNGCC_AIGIS_ENC"]
    command += ["-I", str(ROOT / "include"), "-I", str(HERE), "-I", str(stage)]
    command += [str(stage / x) for x in config["sources"]]
    command += [str(HERE / f"{kind}_adapter.c"), str(HERE / "os_random.c"), str(HERE / "test_native.c"), "-o", str(output)]
    compiled = subprocess.run(command, capture_output=True, text=True)
    (ROOT / "logs" / f"{name}-build.log").write_text(compiled.stdout + compiled.stderr)
    assert compiled.returncode == 0, name + " failed compilation"
    # LSan's /proc/<pid>/task enumeration is blocked in this execution sandbox.
    # Preserve the failed LSan attempt separately; do not claim leak detection.
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0:halt_on_error=1")
    ran = subprocess.run([str(output)], capture_output=True, text=True, env=env)
    (ROOT / "logs" / f"{name}.log").write_text(ran.stdout + ran.stderr)
    report = {"exit_code": ran.returncode, "command": command,
              "binary_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
              "log": f"logs/{name}.log"}
    if original:
        assert ran.returncode != 0 and "AddressSanitizer: heap-buffer-overflow" in ran.stderr
        assert "mkem_dec" in ran.stderr
        report["status"] = "expected_original_heap_buffer_overflow_reproduced_in_mkem_dec"
    else:
        assert ran.returncode == 0, name + " sanitizer failed (see log)"
        report.update(status="passed", result=json.loads(ran.stdout))
    return report


if __name__ == "__main__":
    build.prepare()
    results = {"sig": run("sig"), "enc": run("enc"), "enc_original_control": run("enc", original=True)}
    results["scope"] = "ASan exercised public ABI, malformed signatures, exact-size key/ciphertext buffers, invalid ciphertext, and deterministic KEM helper. LSan unavailable: /proc task enumeration denied (logs/aigis-lsan-unavailable.log). No claim of UB, leak, or side-channel audit."
    path = ROOT / "logs/aigis-asan.json"
    path.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({k: v.get("status") for k, v in results.items() if isinstance(v, dict)}, indent=2))
