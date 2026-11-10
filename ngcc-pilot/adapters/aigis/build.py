"""Build two spec-checked Aigis pilot adapters without changing official trees."""
#!/usr/bin/env python3
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import argparse
import difflib
import hashlib
import json
import os
import shutil
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LOGS = ROOT / "logs"
FLAGS = ["-O3", "-fomit-frame-pointer", "-march=native", "-mno-avx512f", "-fPIC", "-fvisibility=hidden", "-std=c11", "-Wall", "-Wextra"]
CONFIG = {
    "sig": {
        "archive": "downloads/Aigis-Sig+.zip",
        "archive_sha256": "88242576a3ae8f9d090b0c9045020f04ee9b5ae828e01b839f25267959e9c7ea",
        "upstream": ROOT / "upstream/Aigis-Sig+/Implementations/Implementations/Reference_Implementation/Aigis-Sig+-I",
        "sources": ["sign.c", "polyvec.c", "packing.c", "poly.c", "reduce.c", "ntt.c", "rounding.c", "fips202.c", "hashkdf.c", "pspm.c"],
        "getter": "ngcc_aigis_sig_i_get_v1",
    },
    "enc": {
        "archive": "downloads/Aigis-Enc+.zip",
        "archive_sha256": "1c053133175cd189fd9f0e058bde684168f55a6fc3871de2a755404a08990186",
        "upstream": ROOT / "upstream/Aigis-Enc+/Implementations/Reference_Implementation/Aigis-Enc+-I",
        "sources": ["cbd.c", "fips202.c", "poly.c", "reduce.c", "precomp.c", "ntt.c", "polyvec.c", "owcpa.c", "kem.c", "verify.c", "hashkdf.c", "gen_a.c", "pack.c"],
        "getter": "ngcc_aigis_enc_i_get_v1",
    },
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise RuntimeError(f"Patch precondition failed: expected one occurrence of {old!r}")
    return text.replace(old, new, 1)


def prepare() -> dict:
    LOGS.mkdir(parents=True, exist_ok=True)
    patches = HERE / "patches"
    patches.mkdir(parents=True, exist_ok=True)
    records = {}
    for kind, config in CONFIG.items():
        archive_sha256 = sha((ROOT / config["archive"]).read_bytes())
        if archive_sha256 != config["archive_sha256"]:
            raise RuntimeError(f"Official {kind} archive digest changed; review source identity first")
        source = config["upstream"]
        stage = HERE / "build" / f"{kind}-source"
        stage.mkdir(parents=True, exist_ok=True)
        originals = {}
        for path in source.rglob("*"):
            if path.is_file() and (path.suffix == ".h" or path.relative_to(source).as_posix() in config["sources"]):
                relative = path.relative_to(source)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                raw = path.read_bytes()
                target.write_bytes(raw)
                originals[relative.as_posix()] = sha(raw)
        changes = []
        if kind == "sig":
            path = stage / "polyvec.c"
            before = path.read_text()
            after = replace_once(before, "c->coeffs[b] = 1 - 2 * (signs & 1);\n\t\tsigns = 0;", "c->coeffs[b] = 1 - 2 * (signs & 1);\n\t\tsigns >>= 1;")
            after = replace_once(after, "  polyz_unpack(v->vec + i, outbuf);\n  return 0;", "  return 0;")
            changes.append(("polyvec.c", before, after, "Use every sign bit in the PARAM_C<=64 branch (official Algorithm 24; output compatibility changes). Remove redundant loop-exit unpack at index PARAM_L, an ASan-confirmed full-poly out-of-bounds write, without changing any valid vector element."))
            path = stage / "sign.c"
            before = path.read_text()
            after = replace_once(before, "if (cseed[i] != tcseed[i])\n      return 1;", "if (cseed[i] != tcseed[i]) {\n      free(buf);\n      return 1;\n    }")
            after = replace_once(after, "if (polyveck_chknorm(&tmp2, GAMMA3))\n    return 1;", "if (polyveck_chknorm(&tmp2, GAMMA3)) {\n    free(buf);\n    return 1;\n  }")
            changes.append(("sign.c", before, after, "Free verifier allocation on invalid-signature exits; no mathematical/output changes."))
        else:
            path = stage / "kem.c"
            before = path.read_text()
            after = replace_once(before, "uint8_t  kr[SEED_BYTES];", "uint8_t  kr[2*SEED_BYTES];")
            after = replace_once(after, "memcpy(buf2, sk-SEED_BYTES, SEED_BYTES );", "memcpy(buf2, sk+SK_BYTES-SEED_BYTES, SEED_BYTES );")
            after = replace_once(after, "cmov(buf, buf2, SEED_BYTES, fail);", "cmov(ss, buf2, SEED_BYTES, fail);")
            changes.append(("kem.c", before, after, "Two H2 outputs; rejection seed is final sk component; reject into returned ss, per section 3.3 / Algorithm 20."))
        patch_text = ""
        changed = []
        for relative, before, after, reason in changes:
            patch_text += "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True), fromfile=f"a/{relative}", tofile=f"b/{relative}"))
            (stage / relative).write_text(after)
            changed.append({"path": relative, "original_bytes_sha256": originals[relative], "patched_bytes_sha256": sha((stage / relative).read_bytes()), "reason": reason})
        patch_file = patches / f"aigis-{kind}-i-local-fix1.patch"
        patch_file.write_text(patch_text)
        records[kind] = {
            "archive": config["archive"],
            "archive_sha256": archive_sha256,
            "upstream_relative": source.relative_to(ROOT).as_posix(),
            "source_files_sha256": originals,
            "patch_file": patch_file.relative_to(ROOT).as_posix(),
            "patch_sha256": sha(patch_file.read_bytes()),
            "changed_files": changed,
            "hash_backend": "USE_SHA3 (official default runtime/benchmark variant, specification section 5.2)",
            "release_identity": "official submitted archive plus local-fix1; NOT an official v1.0.1 release",
            "parameters": "PARAMS=1",
            "excluded": ["randombytes.c", "rng.c", "KAT mains", "speed mains", "AlgorithmInstance wrappers", "ICCS pseudoXOF backend"],
        }
    (LOGS / "aigis-source-provenance.json").write_text(json.dumps(records, indent=2) + "\n")
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    provenance = prepare()
    if args.prepare_only:
        print(json.dumps({"prepared": list(provenance)}))
        return
    compiler = shutil.which(os.environ.get("CC", "gcc"))
    if compiler is None:
        raise RuntimeError("C compiler unavailable")
    outputs = {}
    for kind, config in CONFIG.items():
        stage = HERE / "build" / f"{kind}-source"
        suffix = "-asan" if args.sanitize else ""
        output = HERE / "build" / f"libngcc_aigis_{kind}_i{suffix}.so"
        flags = FLAGS + (["-fsanitize=address", "-fno-omit-frame-pointer", "-g"] if args.sanitize else [])
        command = [compiler, *flags, "-DPARAMS=1", "-DUSE_SHA3"]
        if kind == "enc":
            command += ["-DNGCC_AIGIS_ENC"]
        command += ["-I", str(ROOT / "include"), "-I", str(HERE), "-I", str(stage)]
        command += [str(stage / name) for name in config["sources"]]
        command += [str(HERE / f"{kind}_adapter.c"), str(HERE / "os_random.c"), "-shared", "-Wl,--no-undefined", f"-Wl,--version-script={HERE / ('exports_' + kind + '.map')}", "-o", str(output)]
        result = subprocess.run(command, capture_output=True, text=True)
        (LOGS / f"aigis-{kind}-build{suffix}.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(f"{kind} compilation failed; see aigis-{kind}-build{suffix}.log")
        symbols = subprocess.run(["nm", "-D", "--defined-only", str(output)], check=True, capture_output=True, text=True).stdout
        names = [line.split()[-1] for line in symbols.splitlines() if line.strip()]
        if names != [config["getter"]]:
            raise RuntimeError(f"Unexpected exported symbols for {kind}: {names}")
        outputs[kind] = {"module": output.relative_to(ROOT).as_posix(), "module_sha256": sha(output.read_bytes()), "flags": flags, "defines": ["PARAMS=1", "USE_SHA3"] + (["NGCC_AIGIS_ENC"] if kind == "enc" else []), "compiler": subprocess.run([compiler, "--version"], check=True, capture_output=True, text=True).stdout.splitlines()[0], "exports": names, "patch_sha256": provenance[kind]["patch_sha256"], "command": command}
    report = LOGS / ("aigis-build-asan.json" if args.sanitize else "aigis-build.json")
    report.write_text(json.dumps(outputs, indent=2) + "\n")
    print(json.dumps({kind: {"module": data["module"], "sha256": data["module_sha256"], "exports": data["exports"]} for kind, data in outputs.items()}, indent=2))


if __name__ == "__main__":
    main()

