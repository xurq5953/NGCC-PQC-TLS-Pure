#!/usr/bin/env python3
"""A small signature/invalid-input check; this is not a KAT or TLS test."""
from pathlib import Path
import ctypes as C
import json
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
P = C.POINTER(C.c_uint8)
KEYPAIR = C.CFUNCTYPE(C.c_int, P, C.c_size_t, P, C.c_size_t)
SIGN = C.CFUNCTYPE(C.c_int, P, C.c_size_t, C.POINTER(C.c_size_t), P, C.c_size_t, P, C.c_size_t)
VERIFY = C.CFUNCTYPE(C.c_int, P, C.c_size_t, P, C.c_size_t, P, C.c_size_t)

class Descriptor(C.Structure):
    _fields_ = [("abi_version", C.c_uint32), ("kind", C.c_uint32), ("algorithm_id", C.c_char_p), ("parameter_id", C.c_char_p), ("implementation_id", C.c_char_p), ("public_key_bytes", C.c_size_t), ("secret_key_bytes", C.c_size_t), ("signature_bytes_max", C.c_size_t), ("ciphertext_bytes", C.c_size_t), ("shared_secret_bytes", C.c_size_t), ("keypair", KEYPAIR), ("sign", SIGN), ("verify", VERIFY), ("encaps", C.c_void_p), ("decaps", C.c_void_p)]

def buffer(length):
    return (C.c_uint8 * max(length, 1))()

def main():
    lib = C.CDLL(str(ROOT / "build/modules/libngcc_trine.so"), mode=C.RTLD_LOCAL)
    lib.ngcc_trine_get_v1.restype = C.POINTER(Descriptor)
    d = lib.ngcc_trine_get_v1().contents
    checks = []
    def check(name, value):
        checks.append({"name": name, "passed": bool(value)})
        if not value: raise AssertionError(name)
    pk, sk = buffer(d.public_key_bytes), buffer(d.secret_key_bytes)
    sig, n = buffer(d.signature_bytes_max), C.c_size_t()
    check("abi_and_kind", d.abi_version == 1 and d.kind == 1)
    check("sizes", (d.public_key_bytes, d.secret_key_bytes, d.signature_bytes_max) == (16004, 32, 3156))
    check("undersized_keypair", d.keypair(pk, d.public_key_bytes - 1, sk, d.secret_key_bytes) == -2)
    started = time.perf_counter()
    check("keypair", d.keypair(pk, d.public_key_bytes, sk, d.secret_key_bytes) == 0)
    keygen_seconds = time.perf_counter() - started
    sign_seconds = []
    for length in [0, 32, 4096]:
        msg = buffer(length)
        for i in range(length): msg[i] = (i * 17 + 3) & 255
        started = time.perf_counter()
        check(f"sign_{length}", d.sign(sig, d.signature_bytes_max, C.byref(n), msg, length, sk, d.secret_key_bytes) == 0)
        sign_seconds.append(time.perf_counter() - started)
        check(f"detached_length_{length}", n.value == 3156)
        check(f"verify_{length}", d.verify(sig, n.value, msg, length, pk, d.public_key_bytes) == 0)
        sig[n.value - 1] ^= 1
        check(f"modified_signature_{length}", d.verify(sig, n.value, msg, length, pk, d.public_key_bytes) == -1)
        sig[n.value - 1] ^= 1
        if length:
            msg[0] ^= 1
            check(f"modified_message_{length}", d.verify(sig, n.value, msg, length, pk, d.public_key_bytes) == -1)
            msg[0] ^= 1
    msg = buffer(1)
    check("undersized_signature", d.sign(sig, d.signature_bytes_max - 1, C.byref(n), msg, 1, sk, d.secret_key_bytes) == -2)
    check("bad_secret_key_length", d.sign(sig, d.signature_bytes_max, C.byref(n), msg, 1, sk, d.secret_key_bytes - 1) == -1)
    check("bad_public_key_length", d.verify(sig, d.signature_bytes_max, msg, 1, pk, d.public_key_bytes - 1) == -1)
    check("truncated_signature", d.verify(sig, d.signature_bytes_max - 1, msg, 1, pk, d.public_key_bytes) == -1)
    check("length_overflow", d.sign(sig, d.signature_bytes_max, C.byref(n), msg, C.c_size_t(-1).value, sk, d.secret_key_bytes) == -1)
    report = {"algorithm_id": d.algorithm_id.decode(), "parameter_id": d.parameter_id.decode(), "implementation_id": d.implementation_id.decode(), "public_key_bytes": d.public_key_bytes, "secret_key_bytes": d.secret_key_bytes, "signature_bytes": d.signature_bytes_max, "checks": checks, "primitive_smoke_pass": True, "kat_status": "not_run; ICCS vectors use a different hash backend", "tls_status": "not_tested", "informational_keygen_seconds": keygen_seconds, "informational_sign_seconds": sign_seconds, "timings_are_benchmark_results": False}
    (ROOT / "logs/trine-smoke.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
