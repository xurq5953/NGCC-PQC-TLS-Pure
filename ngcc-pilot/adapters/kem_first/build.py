"""Record exclusions; optimized-only BIKE is forbidden by Reference C policy.
Run from the project root using .runtime/tools/uv run --no-project python <this file>.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCES = json.loads((HERE / "sources.json").read_text(encoding="utf-8-sig"))
BUILD = HERE / "build"
LOGS = HERE / "logs"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def base_results() -> list[dict]:
    reasons = [
        (
            "aigis-enc-plus-i-sha3",
            "Implementations/Reference_Implementation/Aigis-Enc+-I",
            "upstream_defect",
            "Official kem.c mkem_dec reads sk-SEED_BYTES before the key buffer and writes fallback into buf rather than ss. "
            "mdkem_enc allocates one seed for two-seed Hash2 output. Existing pilot local-fix1 patches intentionally excluded; "
            "this integration does not repair algorithm code.",
        ),
        (
            "amoeba-576",
            "Implementations/Reference_Implementation/Amoeba-576",
            "iccs_only",
            "All submitted parameter copies use src/symmetric/auxfunc.c and drng.c supplied by ICCS. "
            "src/backend/ccakem.c directly calls sm3hash and pseudoXOF; no selectable non-ICCS runtime hash/XOF backend found "
            "in the reference or optimized package. No invented SHAKE replacement.",
        ),
        (
            "bag-loong-128",
            "Implementations/Reference_Implementation/Loong-Block-ms-128",
            "iccs_only",
            "src/loong_hash.c and src/loong_xof_reader.c call ICCS lib/api_pkc/auxfunc.c (sm3hash, pseudohash, pseudoXOF). "
            "The official README explicitly specifies this API_PKC layer; no alternative non-ICCS runtime path shipped.",
        ),
        (
            "bag-piglet-128",
            "Implementations/Reference_Implementation/bag_piglet128",
            "iccs_only",
            "src/common/ccakem.c and src/scheme/bag_piglet.c directly wrap ICCS pseudoXOF from lib/api_pkc/auxfunc.c. "
            "ffi function names containing shake consume pre-expanded bytes and are not a SHAKE backend. "
            "Both reference and optimized submissions share this code baseline.",
        ),
    ]
    rows = []
    for item, (ident, ref, code, reason) in zip(SOURCES, reasons):
        rows.append({
            **item,
            "id": ident,
            "kind": "kem",
            "reference_path": ref,
            "claimed_security_bits": 128,
            "hash_variant": "official SHA3/SHAKE path (excluded due to implementation defects)" if code == "upstream_defect" else "ICCS auxiliary functions only; excluded",
            "build_status": "blocked",
            "primitive_status": "blocked",
            "evp_status": "not_run",
            "tls_status": "not_run",
            "blocked_code": code,
            "blocked_reason": reason,
            "build_recipe": "adapters/kem_first/build.py",
        })
    item = SOURCES[4]
    rows.append({
        **item,
        "id": "bike-mlthre-128-sha3",
        "kind": "kem",
        "reference_path": "Implementations/reference",
        "implementation": "Reference (inspected; unavailable)",
        "claimed_security_bits": None,
        "nist_level": None,
        "tls_eligible": False,
        "build_recipe": "adapters/kem_first/build.py",
        "build_status": "blocked",
        "primitive_status": "blocked",
        "blocked_code": "reference_iccs_only",
        "blocked_reason": "Reference 仅提供 ICCS 辅助函数路径；非 ICCS 优化实现不符合要求。",
    })
    return rows


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    rows = base_results()
    for item in SOURCES:
        if sha(ROOT / item["archive"]) != item["archive_sha256"]:
            raise RuntimeError(f"Archive mismatch: {item['family']}")
    write(HERE / "result.json", rows)
    print(json.dumps({"status": "blocked", "reason": "Reference C only; optimized BIKE disabled"}))


if __name__ == "__main__":
    main()
