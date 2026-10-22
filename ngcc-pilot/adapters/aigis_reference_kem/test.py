"""Test legitimate ABI operation, separately report failed upstream security checks."""

from __future__ import annotations

import ctypes as C
import hashlib
import json
import time

from build import EVIDENCE, HERE, PILOT, PREFIX, digest, save

U8 = C.c_ubyte
P = C.POINTER(U8)
S = C.c_size_t
KEYPAIR = C.CFUNCTYPE(C.c_int, P, S, P, S)
ENCAPS = C.CFUNCTYPE(C.c_int, P, S, P, S, P, S)
DECAPS = C.CFUNCTYPE(C.c_int, P, S, P, S, P, S)


class Algorithm(C.Structure):
    _fields_ = [
        ("abi_version", C.c_uint32),
        ("kind", C.c_uint32),
        ("algorithm_id", C.c_char_p),
        ("parameter_id", C.c_char_p),
        ("implementation_id", C.c_char_p),
        ("public_key_bytes", S),
        ("secret_key_bytes", S),
        ("signature_bytes_max", S),
        ("ciphertext_bytes", S),
        ("shared_secret_bytes", S),
        ("keypair", KEYPAIR),
        ("sign", C.c_void_p),
        ("verify", C.c_void_p),
        ("encaps", ENCAPS),
        ("decaps", DECAPS),
    ]


def buf(length: int) -> C.Array:
    return (U8 * length)()


def data(raw: bytes) -> C.Array:
    return (U8 * len(raw))(*raw)


def main() -> None:
    started = time.monotonic()
    build = json.loads((EVIDENCE / "module-build.json").read_text())
    module = PILOT / build["module"]
    if digest(module) != build["module_sha256"]:
        raise RuntimeError("Module identity changed")
    library = C.CDLL(str(module))
    getter = getattr(library, build["getter"])
    getter.restype = C.POINTER(Algorithm)
    a = getter().contents
    assert (a.abi_version, a.kind) == (1, 2)
    assert (a.public_key_bytes, a.secret_key_bytes, a.ciphertext_bytes, a.shared_secret_bytes) == (656, 1456, 896, 16)
    assert not a.sign and not a.verify
    rounds = 100
    tampered_count = 32
    h3_matches = stable = changed_secret = 0
    boundaries = 0
    for run in range(rounds):
        pk, sk, ct = buf(656), buf(1456), buf(896)
        sent, received, rejected, repeated = [buf(16) for _ in range(4)]
        assert a.keypair(pk, len(pk), sk, len(sk)) == 0
        assert a.encaps(ct, len(ct), sent, len(sent), pk, len(pk)) == 0
        assert a.decaps(received, len(received), ct, len(ct), sk, len(sk)) == 0
        assert bytes(sent) == bytes(received)
        if run < tampered_count:
            changed = data(bytes(ct))
            changed[(run * 29) % len(ct)] ^= 1 << (run % 8)
            assert a.decaps(rejected, len(rejected), changed, len(changed), sk, len(sk)) == 0
            assert a.decaps(repeated, len(repeated), changed, len(changed), sk, len(sk)) == 0
            expected = hashlib.shake_128(bytes(sk[-16:]) + bytes(changed)).digest(16)
            h3_matches += bytes(rejected) == expected
            stable += bytes(rejected) == bytes(repeated)
            changed_secret += bytes(rejected) != bytes(sent)
        if run == 0:
            checks = [
                (a.keypair(None, 656, sk, 1456), -1),
                (a.keypair(pk, 655, sk, 1456), -2),
                (a.keypair(pk, 656, sk, 1455), -2),
                (a.encaps(None, 896, sent, 16, pk, 656), -1),
                (a.encaps(ct, 895, sent, 16, pk, 656), -2),
                (a.encaps(ct, 896, sent, 15, pk, 656), -2),
                (a.encaps(ct, 896, sent, 16, pk, 655), -1),
                (a.decaps(None, 16, ct, 896, sk, 1456), -1),
                (a.decaps(received, 15, ct, 896, sk, 1456), -2),
                (a.decaps(received, 16, ct, 895, sk, 1456), -1),
                (a.decaps(received, 16, ct, 896, sk, 1455), -1),
            ]
            assert all(actual == expected for actual, expected in checks)
            boundaries = len(checks)
    scope = "Legitimate ciphertext encapsulation/decapsulation and ABI argument checks only; security diagnostics are separately reported and do not pass."
    primitive = {
        "status": "pass",
        "scope": scope,
        "module_sha256": digest(module),
        "legitimate_roundtrips": rounds,
        "capacity_null_and_input_length_checks": boundaries,
        "only_descriptor_exported": True,
        "descriptor_identity": {key: getattr(a, key).decode() for key in ("algorithm_id", "parameter_id", "implementation_id")},
        "sizes": {key: getattr(a, key) for key in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes")},
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    save("primitive.json", primitive)
    security = {
        "status": "fail",
        "altered_ciphertext_tests": tampered_count,
        "independent_spec_H3_rejection_matches": h3_matches,
        "repeated_decapsulation_stable": stable,
        "altered_ciphertext_returns_different_secret": changed_secret,
        "same_secret_as_valid_ciphertext": tampered_count - changed_secret,
        "expected_H3": "SHAKE128(last 16 bytes of sk || altered ct, 16 bytes), official Algorithm 20 and Table 3",
        "address_sanitizer": json.loads((EVIDENCE / "original-probe-asan.json").read_text()),
        "ind_cca": False,
        "scope": "Known upstream defects retained deliberately; a successful legitimate roundtrip is not security validation.",
    }
    save("security-diagnostics.json", security)
    print(
        json.dumps({
            "functional_validation": primitive["status"],
            "roundtrips": rounds,
            "abi_checks": boundaries,
            "shared_secret_bytes": 16,
            "security_status": security["status"],
            "H3_rejection_matches": h3_matches,
            "tampered_tests": tampered_count,
            "same_secret_as_valid_ciphertext": security["same_secret_as_valid_ciphertext"],
        })
    )
    catalogue = json.loads((PILOT / "full-catalogue.json").read_text())
    items = catalogue if isinstance(catalogue, list) else catalogue["algorithms"]
    row = next(dict(item) for item in items if item["family"] == "Aigis-Enc+")
    issues = [
        {
            "code": "upstream_decaps_secret_key_underread",
            "description": "原始 mkem_dec 无条件读取私钥前 16 字节；合法密文 ASan 检查失败。",
            "source": PREFIX + "kem.c:76",
            "evidence": "adapters/aigis_reference_kem/evidence/original-probe-asan.log",
        },
        {
            "code": "upstream_implicit_rejection_incorrect",
            "description": "原始 mkem_dec 将拒绝结果写入 buf 而不是输出 ss；错误密文 H3 拒绝检查失败。",
            "source": PREFIX + "kem.c:80",
            "evidence": "adapters/aigis_reference_kem/evidence/security-diagnostics.json",
        },
        {
            "code": "upstream_deterministic_encaps_buffer_overflow",
            "description": "未调用的 mdkem_enc 缓冲区仅 16 字节却接收 32 字节 Hash2；适配器只调用 mkem_enc。",
            "source": PREFIX + "kem.c:42",
            "evidence": "adapters/aigis_reference_kem/evidence/source-provenance.json",
        },
    ]
    spec_text = (EVIDENCE / "official-specification.txt").read_text()
    spec_page = next(index for index, text in enumerate(spec_text.split("\f"), 1) if "4      Recommended Parameters" in text)
    row.update({
        "id": "aigis-enc-plus-i-sha3",
        "implementation": "Reference C (unpatched official SHA3)",
        "reference_path": PREFIX.rstrip("/"),
        "parameter_set": "I-sha3",
        "hash_variant": "Official USE_SHA3 / scalar fips202.c; non-ICCS",
        "build_recipe": "adapters/aigis_reference_kem/build.py",
        "getter": build["getter"],
        "module": build["module"],
        "module_sha256": digest(module),
        "descriptor_identity": primitive["descriptor_identity"],
        "sizes": primitive["sizes"],
        "build_status": "pass",
        "primitive_status": "pass",
        "primitive_validation_scope": scope,
        "tls_eligible": True,
        "tls_handshake_status": "pending",
        "functional_validation_status": "pass",
        "security_validation_status": "fail",
        "ind_cca": False,
        "blocked_code": None,
        "blocked_reason": None,
        "upstream_known_issues": issues,
        "validation_limits": [
            "TLS eligibility follows the explicitly requested functional adaptation scope, with upstream defects retained.",
            "ASan and malformed-ciphertext rejection checks fail; this is not an IND-CCA validation or a security guarantee.",
            "Official ICCS KATs and deterministic mdkem_enc are not used.",
            "Actual TLS handshake validation must be performed by the runtime integration harness.",
        ],
        "build_evidence": "adapters/aigis_reference_kem/evidence/module-build.json",
        "primitive_evidence": "adapters/aigis_reference_kem/evidence/primitive.json",
        "security_evidence": "adapters/aigis_reference_kem/evidence/security-diagnostics.json",
        "source_provenance": "adapters/aigis_reference_kem/evidence/source-provenance.json",
        "implementation_sources_modified": False,
        "patches": [],
        "patch_provenance": "No local-fix1 patch applied; all official algorithm source files are byte-identical to the archive.",
        "adapter_sha256": digest(HERE / "adapter.c"),
        "rng_adapter_sha256": digest(HERE / "os_random.c"),
        "claimed_security_bits": 128,
        "claimed_quantum_security_bits": 80,
        "nist_level": None,
        "oqs_level": 1,
        "security_level_basis": "claim_floor_mapping",
        "security_level_mapping_note": (
            "Official parameter design claim mapped to provider level 1 for configuration only; "
            "not NIST certification, security validation of this implementation, or a TLS channel guarantee."
        ),
        "security_claim_evidence": [
            {
                "archive_member": "Algorithm specifications/02-算法文本：Aigis-Enc+.pdf",
                "pdf_page": spec_page,
                "location": "Section 4 Recommended Parameters, Table 1 Aigis-Enc+-512",
                "quote": "security of at least 128 (80) , 256 (128) and 512 (256) bits, respectively.",
                "meaning": (
                    "Classical/quantum target for the 512-dimensional first parameter is 128/80 bits. "
                    "params.h PARAMS=1 selects PARAM_N=512; Table 1 matches pk656, ct896, ss16. "
                    "This is a design claim, not a validation of the defective submitted implementation."
                ),
            },
            {"archive_member": PREFIX + "params.h", "location": "PARAMS == 1", "meaning": "PARAM_N=512, SEED_BYTES=16, BITS_PK=10, BITS_C1=10, BITS_C2=4 match the claimed Aigis-Enc+-512 parameter."},
        ],
    })
    (HERE / "result.json").write_text(json.dumps([row], ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
