#!/usr/bin/env python3
"""Small, reproducible NGCC adapter harness. No TLS success is inferred here."""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
LOCK = ROOT / "pilot.json"
U8 = C.c_ubyte
P = C.POINTER(U8)
SZ = C.c_size_t
KEY = C.CFUNCTYPE(C.c_int, P, SZ, P, SZ)
SIGN = C.CFUNCTYPE(C.c_int, P, SZ, C.POINTER(SZ), P, SZ, P, SZ)
VERIFY = C.CFUNCTYPE(C.c_int, P, SZ, P, SZ, P, SZ)
KEM = C.CFUNCTYPE(C.c_int, P, SZ, P, SZ, P, SZ)


class Algorithm(C.Structure):
    _fields_ = [
        ("abi_version", C.c_uint32), ("kind", C.c_uint32),
        ("algorithm_id", C.c_char_p), ("parameter_id", C.c_char_p),
        ("implementation_id", C.c_char_p), ("public_key_bytes", SZ),
        ("secret_key_bytes", SZ), ("signature_bytes_max", SZ),
        ("ciphertext_bytes", SZ), ("shared_secret_bytes", SZ),
        ("keypair", KEY), ("sign", SIGN), ("verify", VERIFY),
        ("encaps", KEM), ("decaps", KEM),
    ]


def config() -> dict:
    return json.loads(LOCK.read_text())


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=ROOT, text=True, capture_output=True, **kwargs)


def fetch(entries: list[dict]) -> None:
    for item in entries:
        path = ROOT / item["archive"]
        path.parent.mkdir(exist_ok=True, parents=True)
        if path.exists() and digest(path) == item["archive_sha256"]:
            print(f"{item['id']}: archive already verified")
            continue
        if path.exists():
            raise RuntimeError(f"Refusing to overwrite a different archive: {path}")
        temp = path.with_suffix(".part")
        with urllib.request.urlopen(item["source_url"], timeout=60) as r, temp.open("wb") as f:
            shutil.copyfileobj(r, f)
        if digest(temp) != item["archive_sha256"]:
            raise RuntimeError(f"Source changed for {item['id']}; review a new lock before use")
        temp.replace(path)
        print(f"{item['id']}: downloaded and verified")


def unpack(entries: list[dict]) -> None:
    for item in entries:
        path = ROOT / item["archive"]
        if digest(path) != item["archive_sha256"]:
            raise RuntimeError(f"Archive digest mismatch: {item['id']}")
        target = (ROOT / item["upstream_root"]).resolve()
        # Preserve existing source bytes; a new recipe uses a separate build copy.
        if target.exists() and any(target.iterdir()):
            print(f"{item['id']}: existing upstream tree preserved")
            continue
        target.mkdir(exist_ok=True, parents=True)
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                out = (target / info.filename).resolve()
                mode = info.external_attr >> 16
                if not out.is_relative_to(target) or (mode & 0o170000) == 0o120000:
                    raise RuntimeError(f"Unsafe ZIP entry: {info.filename}")
            z.extractall(target)
        print(f"{item['id']}: extracted official archive")


def build(entries: list[dict]) -> None:
    verify_sources(entries)
    recipes = list(dict.fromkeys(item["build_recipe"] for item in entries))
    for recipe in recipes:
        result = run([sys.executable, recipe], timeout=300)
        print(result.stdout, end="")
        if result.returncode:
            print(result.stderr, file=sys.stderr)
            raise RuntimeError(f"Build failed: {recipe}")


def verify_sources(entries: list[dict]) -> None:
    """Require the selected source directory to match the locked official ZIP."""
    for item in entries:
        archive = ROOT / item["archive"]
        if digest(archive) != item["archive_sha256"]:
            raise RuntimeError(f"Archive digest mismatch: {item['id']}")
        source = ROOT / item["upstream_root"]
        prefix = item["reference_path"].rstrip("/") + "/"
        with zipfile.ZipFile(archive) as z:
            selected = [i for i in z.infolist() if i.filename.startswith(prefix) and not i.is_dir()]
            if not selected:
                raise RuntimeError(f"Reference path missing in ZIP: {item['id']}")
            for info in selected:
                local = source / info.filename
                if not local.is_file() or hashlib.sha256(local.read_bytes()).digest() != hashlib.sha256(z.read(info)).digest():
                    raise RuntimeError(f"Upstream was modified: {local}; put fixes in an adapter build copy")


def buffer(size: int, value: bytes | None = None):
    result = (U8 * max(size, 1))()
    if value:
        C.memmove(result, value, len(value))
    return result


def primitive(item: dict) -> dict:
    path = ROOT / item["module"]
    lib = C.CDLL(str(path), mode=os.RTLD_LOCAL | os.RTLD_NOW)
    getter = getattr(lib, item["getter"])
    getter.argtypes = []
    getter.restype = C.POINTER(Algorithm)
    a = getter().contents
    assert a.abi_version == 1
    checks: list[str] = []

    def check(label: str, ok: bool) -> None:
        if not ok:
            raise AssertionError(label)
        checks.append(label)

    identity = {k: getattr(a, k).decode() for k in ("algorithm_id", "parameter_id", "implementation_id")}
    sizes = {k: int(getattr(a, k)) for k in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")}
    check("descriptor has usable key sizes", a.public_key_bytes > 0 and a.secret_key_bytes > 0)
    pk, sk = buffer(a.public_key_bytes), buffer(a.secret_key_bytes)
    started = time.monotonic()
    check("keypair", a.keypair(pk, len(pk), sk, len(sk)) == 0)
    check("short public key output rejected", a.keypair(pk, a.public_key_bytes - 1, sk, len(sk)) == -2)
    if a.kind == 1:
        check("signature operations present", bool(a.sign) and bool(a.verify) and a.signature_bytes_max > 0)
        # This payload resembles CertificateVerify input solely to exercise the
        # message API. It is NOT a TLS handshake or an EVP integration test.
        samples = [b"", b"\x00", b" " * 64 + b"TLS 1.3, server CertificateVerify\x00" + hashlib.sha256(b"pilot transcript").digest()]
        for n, message in enumerate(samples):
            msg = buffer(len(message), message)
            sig = buffer(a.signature_bytes_max)
            siglen = SZ(0)
            check(f"sign sample {n}", a.sign(sig, len(sig), C.byref(siglen), msg, len(message), sk, len(sk)) == 0)
            check(f"bounded signature sample {n}", 0 < siglen.value <= a.signature_bytes_max)
            check(f"verify sample {n}", a.verify(sig, siglen.value, msg, len(message), pk, len(pk)) == 0)
            sig[0] ^= 1
            check(f"tampered signature sample {n}", a.verify(sig, siglen.value, msg, len(message), pk, len(pk)) == -1)
            sig[0] ^= 1
            different = buffer(len(message) + 1, message + b"!")
            check(f"changed message sample {n}", a.verify(sig, siglen.value, different, len(message) + 1, pk, len(pk)) == -1)
        good_siglen = siglen.value
        check("truncated signature rejected", a.verify(sig, good_siglen - 1, msg, len(message), pk, len(pk)) == -1)
        check("short public key input rejected", a.verify(sig, good_siglen, msg, len(message), pk, a.public_key_bytes - 1) != 0)
        check("short signature output rejected", a.sign(sig, a.signature_bytes_max - 1, C.byref(siglen), msg, len(message), sk, len(sk)) == -2)
        wire_fits = a.signature_bytes_max <= 65535
    elif a.kind == 2:
        check("KEM operations present", bool(a.encaps) and bool(a.decaps) and a.ciphertext_bytes > 0 and a.shared_secret_bytes > 0)
        for n in range(3):
            ct, ss1, ss2 = buffer(a.ciphertext_bytes), buffer(a.shared_secret_bytes), buffer(a.shared_secret_bytes)
            check(f"encaps sample {n}", a.encaps(ct, len(ct), ss1, len(ss1), pk, len(pk)) == 0)
            check(f"decaps sample {n}", a.decaps(ss2, len(ss2), ct, len(ct), sk, len(sk)) == 0)
            check(f"shared secret match sample {n}", bytes(ss1) == bytes(ss2))
        check("short ciphertext output rejected", a.encaps(ct, a.ciphertext_bytes - 1, ss1, len(ss1), pk, len(pk)) == -2)
        check("short shared-secret output rejected", a.encaps(ct, len(ct), ss1, a.shared_secret_bytes - 1, pk, len(pk)) == -2)
        check("truncated ciphertext rejected", a.decaps(ss2, len(ss2), ct, a.ciphertext_bytes - 1, sk, len(sk)) != 0)
        ct[0] ^= 1
        bad1, bad2 = buffer(a.shared_secret_bytes), buffer(a.shared_secret_bytes)
        rc1 = a.decaps(bad1, len(bad1), ct, len(ct), sk, len(sk))
        rc2 = a.decaps(bad2, len(bad2), ct, len(ct), sk, len(sk))
        check("corrupt ciphertext is not accepted as original secret", rc1 != 0 or bytes(bad1) != bytes(ss1))
        if item.get("rejection") == "implicit":
            check("implicit rejection returns pseudosecret", rc1 == 0 and rc2 == 0)
            check("implicit rejection repeatable for same key/ciphertext", bytes(bad1) == bytes(bad2))
        elif item.get("rejection") == "explicit":
            check("upstream explicit rejection preserved", rc1 == -1 and rc2 == -1)
        # Necessary bounds only: complete ClientHello length is checked at TLS stage.
        wire_fits = a.public_key_bytes <= 65525 and a.ciphertext_bytes <= 65531
    else:
        raise RuntimeError("unknown algorithm kind")
    exported = run(["nm", "-D", "--defined-only", str(path)], timeout=15)
    names = [line.split()[-1] for line in exported.stdout.splitlines() if line.split()]
    check("only descriptor getter exported", exported.returncode == 0 and names == [item["getter"]])
    return {"id": item["id"], "identity": identity, "sizes": sizes,
            "module_sha256": digest(path), "build_status": "pass", "primitive_status": "pass",
            "evp_status": "not_run", "tls_status": "not_run", "kat_status": "not_run",
            "tls_field_size_necessary_conditions": bool(wire_fits), "checks": checks,
            "elapsed_seconds_functional_test_only": round(time.monotonic() - started, 3),
            "known_issues": item.get("known_issues", [])}


def test(entries: list[dict]) -> None:
    results = []
    for item in entries:
        try:
            completed = run([sys.executable, str(Path(__file__).name), "_one", "--algorithm", item["id"]], timeout=180)
            lines = [line for line in completed.stdout.splitlines() if line.startswith("NGCC_RESULT=")]
            if completed.returncode or not lines:
                raise RuntimeError(f"exit={completed.returncode}; {completed.stderr[-1500:]}")
            record = json.loads(lines[-1].split("=", 1)[1])
        except Exception as exc:
            record = {"id": item["id"], "primitive_status": "fail", "error": str(exc), "evp_status": "not_run", "tls_status": "not_run"}
        results.append(record)
        print(f"{item['id']}: primitive={record['primitive_status']}; EVP=not_run; TLS=not_run", flush=True)
    result = {"schema_version": 1, "tested_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "platform": platform.platform(), "compiler": run(["gcc", "--version"]).stdout.splitlines()[0],
              "scope": "Functional C adapter tests only. No TLS handshakes, EVP calls, KAT parity or security claim.",
              "results": results}
    (ROOT / "reports").mkdir(exist_ok=True)
    destination = ROOT / "reports" / "primitive-results.json"
    destination.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    if any(row["primitive_status"] != "pass" for row in results):
        raise RuntimeError(f"Some primitive tests failed; see {destination}")


def inspect(entries: list[dict]) -> None:
    for item in entries:
        path = ROOT / item["archive"]
        result = {"id": item["id"], "archive_exists": path.exists(), "url": item["source_url"]}
        if path.exists():
            result.update(bytes=path.stat().st_size, sha256=digest(path), matches_lock=digest(path) == item["archive_sha256"])
        print(json.dumps(result, ensure_ascii=False))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["fetch", "unpack", "build", "test", "all", "inspect", "_one"])
    p.add_argument("--algorithm", help="one pilot ID, otherwise all five")
    args = p.parse_args()
    entries = config()["algorithms"]
    if args.algorithm:
        entries = [x for x in entries if x["id"] == args.algorithm]
        if not entries:
            p.error("unknown algorithm")
    if args.command == "_one":
        print("NGCC_RESULT=" + json.dumps(primitive(entries[0]), ensure_ascii=False))
    elif args.command == "all":
        unpack(entries)
        build(entries)
        test(entries)
    else:
        globals()[args.command](entries)


if __name__ == "__main__":
    main()
