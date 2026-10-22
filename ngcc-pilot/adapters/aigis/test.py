#!/usr/bin/env python3
"""Exercise the public ABI; no secret key or shared secret is written to disk."""
from __future__ import annotations
import ctypes as C
import hashlib
import json
from pathlib import Path
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
U8 = C.c_ubyte
P = C.POINTER(U8)
S = C.c_size_t
KEYPAIR = C.CFUNCTYPE(C.c_int, P, S, P, S)
SIGN = C.CFUNCTYPE(C.c_int, P, S, C.POINTER(S), P, S, P, S)
VERIFY = C.CFUNCTYPE(C.c_int, P, S, P, S, P, S)
ENCAPS = C.CFUNCTYPE(C.c_int, P, S, P, S, P, S)
DECAPS = C.CFUNCTYPE(C.c_int, P, S, P, S, P, S)


class Algorithm(C.Structure):
    _fields_ = [("abi_version", C.c_uint32), ("kind", C.c_uint32),
                ("algorithm_id", C.c_char_p), ("parameter_id", C.c_char_p),
                ("implementation_id", C.c_char_p), ("public_key_bytes", S),
                ("secret_key_bytes", S), ("signature_bytes_max", S),
                ("ciphertext_bytes", S), ("shared_secret_bytes", S),
                ("keypair", KEYPAIR), ("sign", SIGN), ("verify", VERIFY),
                ("encaps", ENCAPS), ("decaps", DECAPS)]


def buf(n):
    return (U8 * n)()


def data(raw):
    return (U8 * max(1, len(raw)))(*raw)


def get(kind):
    path = HERE / "build" / f"libngcc_aigis_{kind}_i.so"
    library = C.CDLL(str(path))
    getter = getattr(library, f"ngcc_aigis_{kind}_i_get_v1")
    getter.restype = C.POINTER(Algorithm)
    a = getter().contents
    assert a.abi_version == 1
    meta = {"algorithm_id": a.algorithm_id.decode(), "parameter_id": a.parameter_id.decode(),
            "implementation_id": a.implementation_id.decode(), "module": str(path.relative_to(ROOT)),
            "module_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return library, a, meta


def signature_test():
    library, a, meta = get("sig")
    assert a.kind == 1
    assert (a.public_key_bytes, a.secret_key_bytes, a.signature_bytes_max) == (928, 2800, 2015)
    lengths = []
    for run in range(16):
        pk, sk, sig = buf(a.public_key_bytes), buf(a.secret_key_bytes), buf(a.signature_bytes_max)
        assert a.keypair(pk, len(pk), sk, len(sk)) == 0
        msg_bytes = bytes((i * 31 + run) % 256 for i in range([0, 1, 33, 1024][run % 4]))
        msg, outlen = data(msg_bytes), S(0)
        assert a.sign(sig, len(sig), C.byref(outlen), msg, len(msg_bytes), sk, len(sk)) == 0
        n = outlen.value
        lengths.append(n)
        assert a.verify(sig, n, msg, len(msg_bytes), pk, len(pk)) == 0
        changed_message = data(msg_bytes + b"!")
        assert a.verify(sig, n, changed_message, len(msg_bytes) + 1, pk, len(pk)) == -1
        changed_sig = data(bytes(sig[:n]))
        changed_sig[1920] ^= 1  # challenge seed, leave hint encoding unchanged
        assert a.verify(changed_sig, n, msg, len(msg_bytes), pk, len(pk)) == -1
        assert a.verify(sig, n - 1, msg, len(msg_bytes), pk, len(pk)) == -1
        assert a.verify(sig, n, msg, len(msg_bytes), pk, len(pk) - 1) == -1
        assert a.keypair(pk, len(pk) - 1, sk, len(sk)) == -2
        assert a.sign(sig, len(sig) - 1, C.byref(outlen), msg, len(msg_bytes), sk, len(sk)) == -2
        assert outlen.value == 0
        assert a.sign(sig, len(sig), C.byref(outlen), msg, len(msg_bytes), sk, len(sk) - 1) == -1
        # Every out-of-range segment-count value must be rejected before unpack_h.
        malformed = data(bytes(sig[:n]))
        for segment_count in range(17, 256):
            malformed[1952] = segment_count
            assert a.verify(malformed, n, msg, len(msg_bytes), pk, len(pk)) == -1
    meta.update(status="passed", public_key_bytes=928, secret_key_bytes=2800,
                signature_bytes_max=2015, signature_bytes_actual=lengths,
                keypairs=16, successful_sign_verify=16,
                wrong_message_rejected=16, altered_challenge_rejected=16,
                truncated_signature_rejected=16, malformed_hint_segment_counts_rejected=16 * 239,
                capacity_and_key_length_checks="passed", official_kat="not_run; SHA3 runtime with output-changing local challenge fix")
    return meta


def kem_test():
    library, a, meta = get("enc")
    assert a.kind == 2
    assert (a.public_key_bytes, a.secret_key_bytes, a.ciphertext_bytes, a.shared_secret_bytes) == (656, 1456, 896, 16)
    for run in range(32):
        pk, sk, ct = buf(a.public_key_bytes), buf(a.secret_key_bytes), buf(a.ciphertext_bytes)
        ss, recovered, rejected, repeated = [buf(a.shared_secret_bytes) for _ in range(4)]
        assert a.keypair(pk, len(pk), sk, len(sk)) == 0
        assert a.encaps(ct, len(ct), ss, len(ss), pk, len(pk)) == 0
        assert a.decaps(recovered, len(recovered), ct, len(ct), sk, len(sk)) == 0
        assert bytes(ss) == bytes(recovered)
        changed = data(bytes(ct))
        changed[(run * 29) % len(ct)] ^= 1 << (run % 8)
        assert a.decaps(rejected, len(rejected), changed, len(changed), sk, len(sk)) == 0
        assert a.decaps(repeated, len(repeated), changed, len(changed), sk, len(sk)) == 0
        assert bytes(rejected) == bytes(repeated)
        assert bytes(rejected) != bytes(ss)
        # Independent H3(s || c), exactly as specification Algorithm 20 / Table 3.
        expected = hashlib.shake_128(bytes(sk[-16:]) + bytes(changed)).digest(16)
        assert bytes(rejected) == expected
        assert a.decaps(repeated, len(repeated), changed, len(changed) - 1, sk, len(sk)) == -1
        assert a.decaps(repeated, len(repeated), changed, len(changed), sk, len(sk) - 1) == -1
        assert a.decaps(repeated, len(repeated) - 1, changed, len(changed), sk, len(sk)) == -2
        assert a.encaps(ct, len(ct) - 1, ss, len(ss), pk, len(pk)) == -2
        assert a.encaps(ct, len(ct), ss, len(ss) - 1, pk, len(pk)) == -2
        assert a.encaps(ct, len(ct), ss, len(ss), pk, len(pk) - 1) == -1
        assert a.keypair(pk, len(pk) - 1, sk, len(sk)) == -2
    meta.update(status="passed", public_key_bytes=656, secret_key_bytes=1456,
                ciphertext_bytes=896, shared_secret_bytes=16,
                keypairs=32, successful_encaps_decaps=32,
                altered_ciphertext_implicit_rejection=32, repeat_rejection_stable=32,
                independent_spec_H3_rejection_match=32,
                capacity_and_input_length_checks="passed", official_kat="not_run; SHA3 runtime, not NICCS correctness pseudoXOF backend")
    return meta


if __name__ == "__main__":
    started = time.monotonic()
    results = {"sig": signature_test(), "enc": kem_test()}
    results["scope"] = "Primitive ABI only; no provider, certificate, TLS handshake, conformance KAT, or constant-time certification. No keys/secrets exported."
    results["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report = json.dumps(results, indent=2) + "\n"
    (ROOT / "logs/aigis-tests.json").write_text(report)
    (ROOT / "logs/aigis-tests.stdout").write_text(report)
    print(report, end="")
