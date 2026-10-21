"""Native leaves and exact auth/KE bindings, with fail-closed availability."""

from __future__ import annotations

import itertools
import json
from copy import deepcopy

from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError

from .native import runner
from .types import AUTHENTICATIONS, FIXED_POLICY, KEY_ESTABLISHMENTS, TRIPLE, Draft


def options(*, for_registration: bool = False) -> dict:
    native = runner()
    metadata = json.loads((gateway.ROOT / "profiles/algorithms/parameter-metadata.json").read_text())
    signatures = []
    for manifest in sorted(native.manifests, key=lambda row: tuple(row[key] for key in TRIPLE)):
        if manifest["kind"] != "signature":
            continue
        capability = next(row for row in native._capabilities if all(row[key] == manifest[key] for key in TRIPLE))
        classification = next(
            (row["security_classification"] for row in metadata if all(row[key] == manifest[key] for key in ("algorithm_id", "parameter_set_id"))),
            {"classification_id": "unknown", "label": "来源未登记", "scheme": "unknown", "value": None, "source_ref": None},
        )
        signatures.append({"selection": {key: manifest[key] for key in TRIPLE}, "manifest": deepcopy(manifest), "capability": deepcopy(capability), "security_classification": classification})
    bindings = []
    for row in gateway.registry():
        try:
            profile = gateway.resolve_profile(row["id"], require_full_chain=not for_registration)
            bindings.append({**row, "available": True, "reason_code": None, "reason": None, "profile": profile})
        except (ContractError, OSError, RuntimeError, ValueError) as error:
            bindings.append({**row, "available": False, "reason_code": error.code if isinstance(error, ContractError) else "PROFILE_UNVERIFIED", "reason": str(error), "profile": None})
    key_labels = {"ke-x25519": "X25519", "ke-x25519-mlkem768": "X25519 + ML-KEM-768"}
    auth_labels = {"auth-ecdsa-p256": "ECDSA P-256", "auth-mldsa65": "ML-DSA-65叶子认证 + ECDSA CA"}
    keys = [{"id": key, "label": key_labels[key], "available": any(row["available"] and row["key_establishment_id"] == key for row in bindings)} for key in KEY_ESTABLISHMENTS]
    auth = [{"id": key, "label": auth_labels[key], "available": any(row["available"] and row["tls_authentication_id"] == key for row in bindings)} for key in AUTHENTICATIONS]
    from .network import capability, presets

    network_capability = capability()
    networks = [
        {
            **preset,
            "available": network_capability["available"] or preset["id"] == "local",
            "reason": None if network_capability["available"] else network_capability["reason"],
            "topology": "namespaces-v1" if network_capability["available"] else "loopback-v1" if preset["id"] == "local" else None,
        }
        for preset in presets()
    ]
    return {
        "spec_version": "bench-1",
        "signatures": signatures,
        "key_establishments": keys,
        "tls_authentications": auth,
        "bindings": bindings,
        "network_profiles": networks,
        "fixed_policy": FIXED_POLICY,
        "limits": {"cases": 200, "repeats": 1000, "repetitions": 100},
    }


def expand(draft: Draft, catalog: dict) -> list[dict]:
    rows = []
    for signature, ke, auth, network in itertools.product(draft.signatures, draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids):
        native = next((row for row in catalog["signatures"] if row["selection"] == signature.to_dict()), None)
        if native is None or not native["capability"]["available"]:
            raise ContractError("NATIVE_UNAVAILABLE", "An exact selected signature is unavailable", "message_signatures")
        binding = next((row for row in catalog["bindings"] if row["key_establishment_id"] == ke and row["tls_authentication_id"] == auth), None)
        if binding is None or not binding["available"]:
            raise ContractError("PROFILE_UNVERIFIED", f"TLS pairing {auth} / {ke} is unavailable: {binding['reason'] if binding else 'binding is not registered'}", "tls_authentication_ids")
        net = next((row for row in catalog["network_profiles"] if row["id"] == network), None)
        if net is None or not net["available"]:
            raise ContractError("PROFILE_UNVERIFIED", f"Network preset {network} is unavailable", "network_profile_ids")
        rows.append({
            "signature": signature.to_dict(),
            "capability": native["capability"],
            "key_establishment_id": ke,
            "tls_authentication_id": auth,
            "tls_profile_id": binding["id"],
            "tls_profile": binding["profile"],
            "network_profile_id": network,
            "network_profile": net,
        })
    return rows


def preview(draft: Draft, catalog: dict) -> dict:
    cases = expand(draft, catalog)
    return {
        "can_execute": True,
        "cases": cases,
        "case_count": len(cases),
        "planned_repeats": len(cases) * draft.repetitions,
        "planned_messages": len(cases) * draft.repetitions * 100,
        "maximum_connection_attempts": len(cases) * draft.repetitions,
        "fixed_policy": FIXED_POLICY,
    }
