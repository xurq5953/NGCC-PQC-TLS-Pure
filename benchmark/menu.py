"""Small declaration-only menu; cryptographic validation belongs to the worker."""

from __future__ import annotations

import itertools
import json

from native.ngcc import registry as ngcc
from profiles.tls import reference_bindings
from profiles.tls.backends import choices as backend_choices
from profiles.tls.backends import reference, registered
from profiles.tls.inspection import inspection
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
    return rows + [binding for backend_id in registered() for binding in reference_bindings.bindings(backend_id)]


@inspection()
def _reference_options() -> dict:
    """Read the current default backend's inventory, including its selected generation."""
    keys = reference_catalog.choices("kem")
    auth = reference_catalog.choices("signature")
    networks = json.loads((ngcc.ROOT / "profiles/network/presets.json").read_text())["presets"]
    return {
        "spec_version": "bench-3",
        "validation": "on_start",
        "signatures": auth,
        "key_establishments": keys,
        "tls_authentications": auth,
        "network_profiles": [{**row, "available": True, "reason": None} for row in networks],
        "limits": {"cases": 200, "repeats": 1000, "repetitions": 100},
    }


@inspection()
def options() -> dict:
    backends = backend_choices()
    for backend in backends:
        backend_id = backend["id"]
        if backend_id == reference.BACKEND_ID:
            continue
        pairs = reference_bindings.bindings(backend_id) if backend["available"] else []
        keys = {pair["key_establishment_id"] for pair in pairs}
        auth = {pair["tls_authentication_id"] for pair in pairs}
        backend.update({
            "key_establishments": [choice for choice in reference_catalog.choices("kem", backend_id) if choice["id"] in keys] if pairs else [],
            "tls_authentications": [choice for choice in reference_catalog.choices("signature", backend_id) if choice["id"] in auth] if pairs else [],
            "verified_pairs": [{"key_establishment_id": pair["key_establishment_id"], "tls_authentication_id": pair["tls_authentication_id"]} for pair in pairs],
            "network_profile_ids": ["local"],
        })
        if not pairs:
            backend.update(available=False, reason=backend.get("reason") or "本机尚未验证该 TLS 后端的 NGCC 握手")
    from .qualification import statuses
    from .workloads import WORKLOAD_PROFILES

    for backend in backends:
        pairs = reference_bindings.bindings(backend["id"])
        support = []
        for profile in WORKLOAD_PROFILES.values():
            evidence = statuses(backend["id"], profile.id)
            qualified = [row for row in pairs if evidence.get(row["id"], {}).get("available")]
            support.append({
                "workload_profile_id": profile.id,
                "qualified_profile_ids": [row["id"] for row in qualified],
                "qualified_pairs": [{key: row.get(key) for key in ("key_establishment_id", "tls_authentication_id", "tls_mode", "classical_group")} for row in qualified],
                "reason": "未列出的 TLS 组合为 NOT_RUN，不能执行该场景",
            })
        backend["workload_support"] = support

    return {**_reference_options(), "tls_backends": backends, "workload_profiles": [profile.snapshot() for profile in WORKLOAD_PROFILES.values()]}


@inspection()
def plan(draft: Draft) -> list[dict]:
    menu = options()
    if draft.spec_version not in {"bench-2", "bench-3", "bench-4"}:
        raise ContractError("SCHEMA_INVALID", "旧版业务签名实验仅供查看，请使用 TLS 实验配置")
    if draft.spec_version in {"bench-3", "bench-4"}:
        reference_catalog.validate(draft)
        pairs = [row for row in reference_bindings.bindings(draft.tls_backend_id) if row["tls_mode"] == draft.tls_mode and row["classical_group"] == draft.classical_group]
    else:
        pairs = [row for row in bindings() if row.get("tls_backend_id", reference.BACKEND_ID) == reference.BACKEND_ID]
    rows = []
    for key, auth, network in itertools.product(draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids):
        pair = next((row for row in pairs if row["key_establishment_id"] == key and row["tls_authentication_id"] == auth), None)
        if pair is None:
            key_name = next((row["label"] for row in menu["key_establishments"] if row["id"] == key), key)
            auth_name = next((row["label"] for row in menu["tls_authentications"] if row["id"] == auth), auth)
            raise ContractError("PROFILE_UNVERIFIED", f"{key_name} 与 {auth_name} 的 TLS 组合尚未接入，请调整 KEM 或身份认证")
        if draft.spec_version == "bench-4":
            from .qualification import status

            if network != "local":
                raise ContractError("PROFILE_UNVERIFIED", "固定场景持久客户端尚未获网络命名空间助手授权；请选择本地基线")
            qualification = status(draft.tls_backend_id, pair["id"], draft.workload_profile_id)
            if not qualification["available"]:
                raise ContractError("PROFILE_UNVERIFIED", qualification["reason"])
        rows.append({
            "key_establishment_id": key,
            "tls_authentication_id": auth,
            "network_profile_id": network,
            "tls_profile_id": pair["id"],
            "network_profile": {"id": network, "topology": "pending"},
            "tls_profile": {"id": pair["id"]},
            **({"workload_profile_id": draft.workload_profile_id} if draft.spec_version == "bench-4" else {}),
        })
    return rows
