"""Small declaration-only menu; cryptographic validation belongs to the worker."""

from __future__ import annotations

import itertools
import json

from native.ngcc import registry as ngcc
from native.platform_support import is_pure_wsl
from profiles.tls import reference_bindings
from profiles.tls.backends import choices as backend_choices
from profiles.tls.backends import reference
from profiles.tls.inspection import inspection
from tools.contracts.errors import ContractError

from . import reference_catalog
from .types import BENCHMARK_VERSION, Draft


@inspection()
def _reference_options() -> dict:
    """Read the current default backend's inventory, including its selected generation."""
    keys = reference_catalog.choices("kem", exploratory=True)
    auth = reference_catalog.choices("signature", exploratory=True)
    networks = json.loads((ngcc.ROOT / "profiles/network/presets.json").read_text())["presets"]
    shaped_available = True
    if is_pure_wsl():
        from .network import capability

        facts = capability()
        shaped_available = facts["available"] or facts.get("reason") in {"STATE_UNAVAILABLE", "NETEM_KERNEL_MODULE_UNAVAILABLE"}
    return {
        "spec_version": BENCHMARK_VERSION,
        "validation": "on_start",
        "signatures": auth,
        "key_establishments": keys,
        "tls_authentications": auth,
        "network_profiles": [
            {
                **row,
                "available": shaped_available or row["id"] == "local",
                "reason": None if shaped_available or row["id"] == "local" else "pure 尚未安装可用的独立 WSL 网络助手",
            }
            for row in networks
        ],
        "limits": {"repeats": 1000, "repetitions": 100},
    }


@inspection()
def options() -> dict:
    backends = backend_choices()
    for backend in backends:
        backend_id = backend["id"]
        built = bool(reference_catalog.provider_registration(backend_id))
        backend.update(available=built, reason=None if built else "当前运行时缺少 TLS provider 构建报告")
        if backend_id == reference.BACKEND_ID:
            continue
        pairs = reference_catalog.tls_proof(backend_id).get("verified_pairs", [])
        backend.update({
            "key_establishments": reference_catalog.choices("kem", backend_id, exploratory=True),
            "tls_authentications": reference_catalog.choices("signature", backend_id, exploratory=True),
            "verified_pairs": pairs,
        })
    from .planning import WORKLOAD_LIMITS
    from .workloads import PRESETS

    return {
        **_reference_options(),
        "tls_backends": backends,
        "workload_presets": [{"preset_id": name, "workload": profile.parameters()} for name, profile in PRESETS.items()],
        "workload_limits": dict(WORKLOAD_LIMITS),
    }


@inspection()
def plan(draft: Draft, *, trial: bool = True) -> list[dict]:
    if trial:
        sigs, kems = reference_bindings.trial_inventory(draft.tls_backend_id)
        signatures = {row["id"]: index for index, row in enumerate(sigs)}
        keys = {row["id"]: index for index, row in enumerate(kems)}
        variant = reference_bindings.VARIANTS.index((draft.tls_mode, draft.classical_group))
        backend = "ref" if draft.tls_backend_id == reference.BACKEND_ID else draft.tls_backend_id
        selections = itertools.product(draft.key_establishment_ids, draft.tls_authentication_ids)
        pairs = {(kem, auth): f"bench-{backend}-trial-s{signatures[auth]}-k{keys[kem]}-v{variant}" for kem, auth in selections}
    else:
        pairs = {
            (row["key_establishment_id"], row["tls_authentication_id"]): row["id"]
            for row in reference_bindings.bindings(draft.tls_backend_id)
            if row["tls_mode"] == draft.tls_mode and row["classical_group"] == draft.classical_group
        }
    rows = []
    for key, auth, network in itertools.product(draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids):
        profile_id = pairs.get((key, auth))
        if profile_id is None:
            raise ContractError("PROFILE_UNVERIFIED", f"TLS 组合 {key} / {auth} 尚未接入")
        rows.append({
            "key_establishment_id": key,
            "tls_authentication_id": auth,
            "network_profile_id": network,
            "tls_profile_id": profile_id,
            "network_profile": {"id": network, "topology": "pending"},
            "tls_profile": {"id": profile_id},
        })
    return rows
