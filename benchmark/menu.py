"""Small declaration-only menu; cryptographic validation belongs to the worker."""

from __future__ import annotations

import itertools
import json

from native.ngcc import registry as ngcc
from profiles.tls import reference_bindings
from profiles.tls.backends import choices as backend_choices
from tools.contracts.errors import ContractError

from . import reference_catalog
from .types import Draft


def bindings() -> list[dict]:
    rows = json.loads((ngcc.ROOT / "profiles/tls/benchmark_profiles.json").read_text())["profiles"]
    enabled = ngcc.enabled()
    signatures = [None, *(row for row in enabled if row["kind"] == "signature")]
    kems = [None, *(row for row in enabled if row["kind"] == "kem")]
    for sig, kem in itertools.product(signatures, kems):
        if sig is None and kem is None:
            continue
        s, k = (sig["official_rank"] if sig else 0), (kem["official_rank"] if kem else 0)
        rows.append({
            "id": f"bench-ngcc-s{s}-k{k}",
            "key_establishment_id": "ke-ngcc-" + kem["id"] if kem else "ke-x25519",
            "tls_authentication_id": "auth-ngcc-" + sig["id"] if sig else "auth-ecdsa-p256",
            "ngcc": True,
        })
    return rows + reference_bindings.bindings()


def options() -> dict:
    keys = reference_catalog.choices("kem")
    auth = reference_catalog.choices("signature")
    networks = json.loads((ngcc.ROOT / "profiles/network/presets.json").read_text())["presets"]
    return {
        "spec_version": "bench-3",
        "tls_backends": backend_choices(),
        "validation": "on_start",
        "signatures": auth,
        "key_establishments": keys,
        "tls_authentications": auth,
        "network_profiles": [{**row, "available": row["id"] == "local", "reason": None if row["id"] == "local" else "Reference TLS 后端尚未接入网络命名空间"} for row in networks],
        "limits": {"cases": 200, "repeats": 1000, "repetitions": 100},
    }


def plan(draft: Draft) -> list[dict]:
    menu = options()
    if draft.spec_version not in {"bench-2", "bench-3"}:
        raise ContractError("SCHEMA_INVALID", "旧版业务签名实验仅供查看，请使用 TLS 实验配置")
    pairs = bindings()
    if draft.spec_version == "bench-3":
        reference_catalog.validate(draft)
        pairs = [row for row in pairs if row.get("tls_backend_id") == draft.tls_backend_id and row.get("tls_mode") == draft.tls_mode and row.get("classical_group") == draft.classical_group]
    rows = []
    for key, auth, network in itertools.product(draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids):
        pair = next((row for row in pairs if row["key_establishment_id"] == key and row["tls_authentication_id"] == auth), None)
        if pair is None:
            key_name = next((row["label"] for row in menu["key_establishments"] if row["id"] == key), key)
            auth_name = next((row["label"] for row in menu["tls_authentications"] if row["id"] == auth), auth)
            raise ContractError("PROFILE_UNVERIFIED", f"{key_name} 与 {auth_name} 的 TLS 组合尚未接入，请调整 KEM 或身份认证")
        if (pair.get("ngcc") or pair.get("reference")) and network != "local":
            raise ContractError("PROFILE_UNVERIFIED", "Reference TLS 后端目前支持本地网络，请选择本地网络")
        rows.append({
            "key_establishment_id": key,
            "tls_authentication_id": auth,
            "network_profile_id": network,
            "tls_profile_id": pair["id"],
            "network_profile": {"id": network, "topology": "pending"},
            "tls_profile": {"id": pair["id"]},
        })
    return rows
