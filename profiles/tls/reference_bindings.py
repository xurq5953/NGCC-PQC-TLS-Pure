"""Stable TLS bindings generated from independent Reference algorithm choices."""

from __future__ import annotations

import re

from benchmark.reference_catalog import algorithms, tls_proof
from profiles.tls.inspection import once_per_inspection

from .backends import openhitls, reference, registered, version

VARIANTS = (("pure_pqc", None), ("hybrid", "x25519"), ("hybrid", "p256"), ("hybrid", "p384"))
TRIAL_PROFILE = re.compile(r"bench-(ref|tongsuo|openhitls)-trial-s(\d{1,5})-k(\d{1,5})-v([0-3])")


def _binding(backend_id: str, backend_version: str | None, profile_id: str, signature: dict, kem: dict, mode: str, classic: str | None, port: int) -> dict:
    group = reference.resolve_group(kem["id"], mode, classic, tls_name=kem.get("tls_name"))
    hybrid = reference.HYBRID_GROUPS.get((kem["id"], classic))
    group_code = hybrid[1] if hybrid else kem.get("code_point")
    return {
        "id": profile_id,
        "key_establishment_id": kem["id"],
        "tls_authentication_id": signature["id"],
        "tls_backend_id": backend_id,
        "tls_backend_version": backend_version,
        "tls_mode": mode,
        "classical_group": classic,
        "reference": True,
        "ngcc": signature["collection"] == "NGCC" or kem["collection"] == "NGCC",
        "uses_iccs": bool(signature.get("uses_iccs") or kem.get("uses_iccs")),
        "experimental_signature": signature.get("validation_status") == "experimental",
        "port": port,
        "server_name": "localhost",
        "expected_group": group,
        "group_code_point": group_code,
        "group_aliases": [group, *([f"0x{group_code:04x}"] if group_code else [])],
        "cipher": "TLS_AES_256_GCM_SHA384",
        "signature_scheme": signature["tls_name"],
        "signature_code_point": signature.get("code_point"),
        "signature_implementation": {key: signature[key] for key in ("implementation_source", "implementation_version") if key in signature},
        "kem_implementation": {key: kem[key] for key in ("implementation_source", "implementation_version") if key in kem},
    }


@once_per_inspection
def trial_inventory(backend_id: str) -> tuple[list[dict], list[dict]]:
    rows = algorithms(backend_id, exploratory=True)
    return ([row for row in rows if row["kind"] == "signature"], [row for row in rows if row["kind"] == "kem"])


def trial_binding(profile_id: str) -> dict:
    match = TRIAL_PROFILE.fullmatch(profile_id)
    if match is None:
        raise ValueError("未知 TLS 实验组合")
    backend_key, sig_index, kem_index, variant = match.groups()
    backend_id = reference.BACKEND_ID if backend_key == "ref" else backend_key
    signatures, kems = trial_inventory(backend_id)
    try:
        signature, kem = signatures[int(sig_index)], kems[int(kem_index)]
    except IndexError as error:
        raise ValueError("提交的算法参数已不在当前 TLS 目录中") from error
    for row in (kem, signature):
        if not row["available"]:
            raise ValueError(f"{backend_id} / {row['label']}：{row['reason']}")
    mode, classic = VARIANTS[int(variant)]
    backend = registered()[backend_id]
    return _binding(backend_id, version(backend), profile_id, signature, kem, mode, classic, backend.PORT_BASE + 3000)


def bindings(backend_id: str = reference.BACKEND_ID) -> list[dict]:
    original = backend_id == reference.BACKEND_ID
    backend = registered()[backend_id]
    port_base = backend.PORT_BASE
    verified_pairs = None if original else {(pair["key_establishment_id"], pair["tls_authentication_id"]) for pair in tls_proof(backend_id).get("verified_pairs", [])}
    if verified_pairs == set():
        return []
    inventory = algorithms() if original else algorithms(backend_id)
    backend_version = version(backend)
    signatures = [row for row in inventory if row["kind"] == "signature"]
    kems = [row for row in inventory if row["kind"] == "kem"]
    rows = []
    for si, sig in enumerate(signatures):
        if not sig["available"]:
            continue
        for ki, kem in enumerate(kems):
            if not kem["available"] or (verified_pairs is not None and (kem["id"], sig["id"]) not in verified_pairs):
                continue
            for variant, (mode, classic) in enumerate(VARIANTS):
                if mode not in sig["modes"] or (not original and mode != "pure_pqc"):
                    continue
                try:
                    profile_id = f"bench-{'ref' if original else backend_id}-s{si}-k{ki}-v{variant}"
                    port = port_base + len(rows) if backend_id == openhitls.BACKEND_ID else port_base + si * 2 + int(mode == "hybrid")
                    rows.append(_binding(backend_id, backend_version, profile_id, sig, kem, mode, classic, port))
                except ValueError:
                    continue
    return rows


def normalize_group(value: str | None) -> str | None:
    for row in algorithms():
        if row["kind"] == "kem" and row.get("code_point") and value and value.lower() == f"0x{row['code_point']:04x}":
            return row.get("tls_name", value)
    return value
