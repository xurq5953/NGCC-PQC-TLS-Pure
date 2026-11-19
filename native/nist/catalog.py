"""Cheap declarations for official reference implementations; no runtime probing."""

from __future__ import annotations

import json
from pathlib import Path

from native.platform_support import is_pure_wsl

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime/nist"
REGISTRY = Path(__file__).with_name("registry.json")
SOURCES = {
    "dilithium": {
        "url": "https://github.com/pq-crystals/dilithium",
        "commit": "d35ba3fe5449bee3e6d43e1f296c3ca818bd36be",
        "archive_sha256": "670a290d188382f9d4030479786e8feac6efc085c9bfd15cc8f6a49b4bbe54b9",
        "reference_path": "ref",
    },
    "kyber": {
        "url": "https://github.com/pq-crystals/kyber",
        "commit": "3edd5af5991927164edd4aacebfcbee00b8064e7",
        "archive_sha256": "b89cb8cecdd42c9c33c041121ba897e1bdba43375dc4522479468044be5489b4",
        "reference_path": "ref",
    },
    "sphincsplus": {
        "url": "https://github.com/sphincs/sphincsplus",
        "commit": "129b72c80e122a22a61f71b5d2b042770890ccee",
        "branch": "consistent-basew",
        "archive_sha256": "b301faa7a42ef538323a732929d49341b1cbd8375f643f7d98ca32cd6efacc32",
        "reference_path": "ref",
    },
    "falcon": {
        "url": "https://falcon-sign.info/Falcon-impl-20211101.zip",
        "commit": "20211101",
        "archive_sha256": "d9f982bd825b9903b57b686d6d26018dac173a1dff09f224cc39302f9d85a595",
        "reference_path": "Falcon-impl-20211101",
    },
    "hqc": {
        "url": "https://gitlab.com/pqc-hqc/hqc",
        "commit": "161cd4fdf6b4a5198cf40b3a1243f9f27f13e03d",
        "archive_sha256": "2a469ff48e73c9cd78c2f7752465ca7a066582fbaa9185f52b4725783218d39d",
        "reference_path": "src/kem/hqc/pqc-hqc_hqc-{level}_ref",
        "vendor_repository": "https://github.com/open-quantum-safe/liboqs",
        "vendor_commit": "5a1a854b0dc9f2141bdc771c555ee60c37950183",
    },
}


def declarations() -> list[dict]:
    rows: list[dict] = []

    def add(family: str, name: str, parameter: str, level: int, source: str, kind: str, oqs: str, oid: str, code: int) -> None:
        src = SOURCES[source]
        implementation = f"official-{src['commit'][:16]}-reference-c"
        rows.append({
            "id": name,
            "canonical_id": f"{'ke' if kind == 'kem' else 'auth'}-nist-{name}",
            "family": family,
            "kind": kind,
            "parameter_set": parameter,
            "security_level": level,
            "oqs_level": level,
            "claimed_nist_level": level,
            "source_key": source,
            "source_url": src["url"],
            "source_commit": src["commit"],
            "archive_sha256": src["archive_sha256"],
            "reference_path": src["reference_path"].format(level=level),
            "implementation": "Reference C",
            "implementation_id": implementation,
            "descriptor_identity": {"algorithm_id": family, "parameter_id": parameter, "implementation_id": implementation},
            "getter": f"nist_{name.replace('-', '_')}_get_v1",
            "module": str(RUNTIME / "lib" / f"libnist_{name}.so"),
            "oqs_algorithm": oqs,
            "openssl_name": name.replace("-", "_"),
            "tls_name": name.replace("-", "_"),
            "oid": oid,
            "experimental_oid": oid,
            "code_point": code,
            "primitive_status": "not_run",
            "tls_eligible": False,
            "blocked_reason": "Reference C 尚未构建验证",
            "build_status": "not_run",
            "signature_length_mode": "variable" if family == "Falcon" else "fixed",
        })

    for param, level, oid in [(512, 1, 1), (768, 3, 2), (1024, 5, 3)]:
        add("ML-KEM", f"mlkem{param}", str(param), level, "kyber", "kem", f"ML-KEM-{param}", f"2.16.840.1.101.3.4.4.{oid}", 511 + oid)
    for param, level, oid in [(44, 2, 17), (65, 3, 18), (87, 5, 19)]:
        add("ML-DSA", f"mldsa{param}", str(param), level, "dilithium", "signature", f"ML-DSA-{param}", f"2.16.840.1.101.3.4.3.{oid}", 0x0904 + oid - 17)
    for param, level in [(512, 1), (1024, 5)]:
        add("Falcon", f"falcon{param}", str(param), level, "falcon", "signature", f"Falcon-{param}", f"1.3.9999.3.{11 if param == 512 else 14}", 0xFED7 if param == 512 else 0xFEDA)
    for level in [1, 3, 5]:
        add("HQC", f"hqc{level}", str(level), level, "hqc", "kem", f"HQC-{level}", f"2.25.31766889650289228858324912163799619100{level}", 0xFE20 + level)
    for hash_index, variant in enumerate(["sha2", "shake"]):
        for parameter_index, parameter in enumerate(["128s", "128f", "192s", "192f", "256s", "256f"]):
            level = {"128": 1, "192": 3, "256": 5}[parameter[:3]]
            oid = 20 + hash_index * 6 + parameter_index
            add(
                "SLH-DSA",
                f"slhdsa-{variant}-{parameter}",
                f"{variant}-{parameter}",
                level,
                "sphincsplus",
                "signature",
                f"SLH_DSA_PURE_{variant.upper()}_{parameter.upper()}",
                f"2.16.840.1.101.3.4.3.{oid}",
                0xFE40 + hash_index * 6 + parameter_index,
            )
    return rows


def algorithms() -> list[dict]:
    rows = declarations()
    if REGISTRY.exists():
        results = {row["id"]: row for row in json.loads(REGISTRY.read_text(encoding="utf-8"))["algorithms"]}
        for row in rows:
            local_module = row["module"]
            row.update(results.get(row["id"], {}))
            if is_pure_wsl():
                row["module"] = local_module
    return rows
