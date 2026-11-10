"""Native leaves and exact auth/KE bindings, with fail-closed availability."""

from __future__ import annotations

import itertools
import json
import subprocess
import time
from collections.abc import Callable
from copy import deepcopy
from typing import TYPE_CHECKING

from profiles.tls import benchmark_gateway as gateway
from profiles.tls import ngcc
from profiles.tls.inspection import inspection
from tools.contracts.errors import ContractError

from .native import runner
from .types import FIXED_POLICY, TRIPLE, Draft, tls_choices

if TYPE_CHECKING:
    from .network import NamespaceLease


def options(
    *,
    for_registration: bool = False,
    progress: Callable[[str], None] | None = None,
    tls_only: bool = False,
    draft: Draft | None = None,
    profile_ids: set[str] | None = None,
    experiment_gateway: NamespaceLease | None = None,
) -> dict:
    with inspection():
        return _options(for_registration=for_registration, progress=progress, tls_only=tls_only, draft=draft, profile_ids=profile_ids, experiment_gateway=experiment_gateway)


def _options(
    *,
    for_registration: bool = False,
    progress: Callable[[str], None] | None = None,
    tls_only: bool = False,
    draft: Draft | None = None,
    profile_ids: set[str] | None = None,
    experiment_gateway: NamespaceLease | None = None,
) -> dict:
    if progress:
        progress("algorithms")
    native = None if tls_only else runner()
    metadata = json.loads((gateway.ROOT / "profiles/algorithms/parameter-metadata.json").read_text())
    signatures = []
    for manifest in sorted(native.manifests if native else [], key=lambda row: tuple(row[key] for key in TRIPLE)):
        if manifest["kind"] != "signature":
            continue
        capability = next(row for row in native._capabilities if all(row[key] == manifest[key] for key in TRIPLE))
        classification = next(
            (row["security_classification"] for row in metadata if all(row[key] == manifest[key] for key in ("algorithm_id", "parameter_set_id"))),
            {"classification_id": "unknown", "label": "来源未登记", "scheme": "unknown", "value": None, "source_ref": None},
        )
        signatures.append({"selection": {key: manifest[key] for key in TRIPLE}, "manifest": deepcopy(manifest), "capability": deepcopy(capability), "security_classification": classification})
    if progress:
        progress("tls")
    bindings = []
    preparation_failures = []
    authentication_preparation: dict[tuple[str, str | None], Exception | None] = {}
    for row in gateway.registry(draft.tls_backend_id if draft and draft.spec_version in {"bench-3", "bench-4"} else None):
        if profile_ids is not None and row["id"] not in profile_ids:
            continue
        if draft is not None and (row["key_establishment_id"] not in draft.key_establishment_ids or row["tls_authentication_id"] not in draft.tls_authentication_ids):
            continue
        if (
            draft is not None
            and draft.spec_version in {"bench-3", "bench-4"}
            and (row.get("tls_mode") != draft.tls_mode or row.get("tls_backend_id") != draft.tls_backend_id or row.get("classical_group") != draft.classical_group)
        ):
            continue
        try:
            if row.get("reference") or experiment_gateway is not None:
                identity = row["tls_authentication_id"]
                preparation_key = (identity, row.get("tls_backend_id"))
                if experiment_gateway is None and preparation_key not in authentication_preparation:
                    try:
                        gateway.prepare_selected_authentication(identity, row["tls_backend_id"])
                        gateway.activate_selected_profiles({row["id"]})
                        authentication_preparation[preparation_key] = None
                    except (ContractError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                        authentication_preparation[preparation_key] = error
                if authentication_preparation.get(preparation_key) is not None:
                    error = authentication_preparation[preparation_key]
                    if isinstance(error, subprocess.TimeoutExpired):
                        raise ContractError("NETWORK_TIMEOUT", "所选签名的 TLS 证书准备超时") from error
                    raise error
                for attempt in range(1, 11):
                    try:
                        if experiment_gateway is None:
                            gateway.probe(row["id"], force=True)
                        else:
                            experiment_gateway.verify_profile(row["id"])
                        break
                    except (ContractError, subprocess.TimeoutExpired) as error:
                        if isinstance(error, ContractError) and error.code == "CANCELLED":
                            raise
                        failure = error if isinstance(error, ContractError) else ContractError("NETWORK_TIMEOUT", "TLS 准备握手超时")
                        preparation_failures.append({
                            "profile_id": row["id"],
                            "tls_authentication_id": row["tls_authentication_id"],
                            "key_establishment_id": row["key_establishment_id"],
                            "attempt_index": attempt,
                            "stage": "tls_preparation",
                            "error": failure.as_dict(),
                        })
                        if failure.code not in {"TLS_HANDSHAKE_FAILED", "NETWORK_TIMEOUT"} or attempt == 10:
                            raise failure from error
                        if progress:
                            progress("tls")
                        time.sleep(0.2)
            if experiment_gateway is None:
                profile = gateway.resolve_profile(row["id"], require_full_chain=not for_registration and not row.get("reference"))
            else:
                profile = gateway.resolve_profile(row["id"], group_id=experiment_gateway.group_id)
            bindings.append({**row, "available": True, "reason_code": None, "reason": None, "profile": profile})
        except (ContractError, OSError, RuntimeError, ValueError) as error:
            if isinstance(error, ContractError) and error.code == "CANCELLED":
                raise
            bindings.append({**row, "available": False, "reason_code": error.code if isinstance(error, ContractError) else "PROFILE_UNVERIFIED", "reason": str(error), "profile": None})
    key_labels = {"ke-x25519": "X25519", "ke-x25519-mlkem768": "X25519 + ML-KEM-768"}
    auth_labels = {"auth-ecdsa-p256": "ECDSA P-256", "auth-mldsa65": "ML-DSA-65叶子认证 + ECDSA CA"}
    key_labels.update(ngcc.labels("kem"))
    auth_labels.update(ngcc.labels("signature"))
    from .reference_catalog import choices

    key_labels.update({row["id"]: row["label"] for row in choices("kem")})
    auth_labels.update({row["id"]: row["label"] for row in choices("signature")})
    key_ids, auth_ids = tls_choices()
    keys = [{"id": key, "label": key_labels[key], "available": any(row["available"] and row["key_establishment_id"] == key for row in bindings)} for key in key_ids]
    auth = [{"id": key, "label": auth_labels[key], "available": any(row["available"] and row["tls_authentication_id"] == key for row in bindings)} for key in auth_ids]
    from .network import capability, presets

    if progress:
        progress("network")
    network_capability = capability() if experiment_gateway is None else {
        **getattr(experiment_gateway, "network_facts", {}),
        "available": experiment_gateway.shaped,
        "reason": None if experiment_gateway.shaped else "NETWORK_HELPER_UPDATE_REQUIRED",
        "topology": experiment_gateway.topology,
    }
    networks = [
        {
            **preset,
            "available": network_capability["available"] or preset["id"] == "local",
            "reason": None if network_capability["available"] else network_capability["reason"],
            "topology": network_capability.get("topology", "namespaces-v1") if network_capability["available"] else "loopback-v1" if preset["id"] == "local" else None,
        }
        for preset in presets()
    ]
    return {
        "spec_version": "bench-1",
        "signatures": signatures,
        "key_establishments": keys,
        "tls_authentications": auth,
        "bindings": bindings,
        "tls_preparation_failures": preparation_failures,
        "ngcc_algorithms": [
            {
                **item,
                "available": any(row["available"] and item["id"] in (row.get("kem_id"), row.get("signature_id")) for row in bindings),
                "fullchain_status": "pass" if any(row["available"] and not for_registration and item["id"] in (row.get("kem_id"), row.get("signature_id")) for row in bindings) else "not_run",
            }
            for item in ([] if gateway.reference_active() else ngcc.metadata())
        ],
        "network_profiles": networks,
        "fixed_policy": FIXED_POLICY,
        "limits": {"cases": 200, "repeats": 1000, "repetitions": 100},
    }


def expand(draft: Draft, catalog: dict) -> list[dict]:
    rows = []
    if draft.spec_version in {"bench-3", "bench-4"}:
        from .reference_catalog import validate

        validate(draft)
    for signature, ke, auth, network in itertools.product(
        draft.signatures if draft.spec_version == "bench-1" else (None,), draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids
    ):
        native = next((row for row in catalog["signatures"] if signature is not None and row["selection"] == signature.to_dict()), None)
        if signature is not None and (native is None or not native["capability"]["available"]):
            raise ContractError("NATIVE_UNAVAILABLE", "An exact selected signature is unavailable", "message_signatures")
        binding = next(
            (
                row
                for row in catalog["bindings"]
                if row["key_establishment_id"] == ke
                and row["tls_authentication_id"] == auth
                and (
                    draft.spec_version not in {"bench-3", "bench-4"}
                    or (row.get("tls_mode") == draft.tls_mode and row.get("tls_backend_id") == draft.tls_backend_id and row.get("classical_group") == draft.classical_group)
                )
            ),
            None,
        )
        if binding is None or not binding["available"]:
            raise ContractError("PROFILE_UNVERIFIED", f"TLS pairing {auth} / {ke} is unavailable: {binding['reason'] if binding else 'binding is not registered'}", "tls_authentication_ids")
        if draft.spec_version == "bench-4":
            from .qualification import status

            qualified = status(draft.tls_backend_id, binding["id"], draft.workload_profile_id)
            if not qualified["available"]:
                raise ContractError("PROFILE_UNVERIFIED", qualified["reason"])
        net = next((row for row in catalog["network_profiles"] if row["id"] == network), None)
        if net is None or not net["available"]:
            reason = "需要更新本机网络助手" if net and net.get("reason") == "NETWORK_HELPER_UPDATE_REQUIRED" else "当前网络命名空间不可用"
            raise ContractError("PROFILE_UNVERIFIED", f"网络预设 {network} 暂不可用：{reason}", "network_profile_ids")
        execution_profile = binding["profile"]
        if draft.spec_version == "bench-4":
            from .workloads import get_profile

            execution_profile = {**execution_profile, "connection_policy": get_profile(draft.workload_profile_id).connection_policy}
        rows.append({
            **({"signature": signature.to_dict(), "capability": native["capability"]} if signature is not None else {}),
            "key_establishment_id": ke,
            "tls_authentication_id": auth,
            "tls_profile_id": binding["id"],
            "tls_profile": execution_profile,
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
