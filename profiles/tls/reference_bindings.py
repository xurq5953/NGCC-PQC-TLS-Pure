"""Stable TLS bindings generated from independent Reference algorithm choices."""

from __future__ import annotations

from benchmark.reference_catalog import algorithms

from .backends import reference


def bindings() -> list[dict]:
    inventory = algorithms()
    signatures = [row for row in inventory if row["kind"] == "signature"]
    kems = [row for row in inventory if row["kind"] == "kem"]
    rows = []
    for si, sig in enumerate(signatures):
        if not sig["available"]:
            continue
        for ki, kem in enumerate(kems):
            if not kem["available"]:
                continue
            for variant, (mode, classic) in enumerate((("pure_pqc", None), ("hybrid", "x25519"), ("hybrid", "p256"), ("hybrid", "p384"))):
                if mode not in sig["modes"]:
                    continue
                try:
                    group = reference.resolve_group(kem["id"], mode, classic, tls_name=kem.get("tls_name"))
                except ValueError:
                    continue
                hybrid = reference.HYBRID_GROUPS.get((kem["id"], classic))
                group_code = hybrid[1] if hybrid else kem.get("code_point")
                rows.append({
                    "id": f"bench-ref-s{si}-k{ki}-v{variant}",
                    "key_establishment_id": kem["id"],
                    "tls_authentication_id": sig["id"],
                    "tls_backend_id": reference.BACKEND_ID,
                    "tls_mode": mode,
                    "classical_group": classic,
                    "reference": True,
                    "ngcc": sig["collection"] == "NGCC" or kem["collection"] == "NGCC",
                    "uses_iccs": bool(sig.get("uses_iccs") or kem.get("uses_iccs")),
                    "experimental_signature": sig.get("validation_status") == "experimental",
                    "port": 28000 + si * 2 + int(mode == "hybrid"),
                    "server_name": "localhost",
                    "expected_group": group,
                    "group_aliases": [group, *([f"0x{group_code:04x}"] if group_code else [])],
                    "cipher": "TLS_AES_256_GCM_SHA384",
                    "signature_scheme": sig["tls_name"],
                    "signature_code_point": sig.get("code_point"),
                })
    return rows


def normalize_group(value: str | None) -> str | None:
    for row in algorithms():
        if row["kind"] == "kem" and row.get("code_point") and value and value.lower() == f"0x{row['code_point']:04x}":
            return row.get("tls_name", value)
    return value
