"""Prepare the registered TLS bindings and network presets for execution."""

from __future__ import annotations

import itertools
import subprocess
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from profiles.tls import benchmark_gateway as gateway
from profiles.tls.inspection import inspection
from tools.contracts.errors import ContractError

from .types import Draft

if TYPE_CHECKING:
    from .network import NamespaceLease


@inspection()
def options(
    *,
    progress: Callable[[str], None] | None = None,
    draft: Draft | None = None,
    profile_ids: set[str] | None = None,
    experiment_gateway: NamespaceLease | None = None,
) -> dict:
    if progress:
        progress("algorithms")
        progress("tls")
    bindings = []
    preparation_failures = []
    authentication_preparation: dict[tuple[str, str | None], Exception | None] = {}
    for row in gateway.registry(draft.tls_backend_id if draft is not None else None):
        if profile_ids is not None and row["id"] not in profile_ids:
            continue
        if draft is not None and (row["key_establishment_id"] not in draft.key_establishment_ids or row["tls_authentication_id"] not in draft.tls_authentication_ids):
            continue
        if (
            draft is not None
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
                profile = gateway.resolve_profile(row["id"], require_full_chain=not row.get("reference"))
            else:
                profile = gateway.resolve_profile(row["id"], group_id=experiment_gateway.group_id)
            bindings.append({**row, "available": True, "reason_code": None, "reason": None, "profile": profile})
        except (ContractError, OSError, RuntimeError, ValueError) as error:
            if isinstance(error, ContractError) and error.code == "CANCELLED":
                raise
            bindings.append({**row, "available": False, "reason_code": error.code if isinstance(error, ContractError) else "PROFILE_UNVERIFIED", "reason": str(error), "profile": None})
    from .network import capability, presets

    if progress:
        progress("network")
    network_capability = (
        capability()
        if experiment_gateway is None
        else {
            **getattr(experiment_gateway, "network_facts", {}),
            "available": experiment_gateway.shaped,
            "reason": None if experiment_gateway.shaped else "NETWORK_HELPER_UPDATE_REQUIRED",
            "topology": experiment_gateway.topology,
        }
    )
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
        "bindings": bindings,
        "tls_preparation_failures": preparation_failures,
        "network_profiles": networks,
    }


def expand(draft: Draft, catalog: dict) -> list[dict]:
    rows = []
    for ke, auth, network in itertools.product(draft.key_establishment_ids, draft.tls_authentication_ids, draft.network_profile_ids):
        binding = next(
            (
                row
                for row in catalog["bindings"]
                if row["key_establishment_id"] == ke
                and row["tls_authentication_id"] == auth
                and row.get("tls_mode") == draft.tls_mode
                and row.get("tls_backend_id") == draft.tls_backend_id
                and row.get("classical_group") == draft.classical_group
            ),
            None,
        )
        if binding is None or not binding["available"]:
            raise ContractError("PROFILE_UNVERIFIED", f"TLS pairing {auth} / {ke} is unavailable: {binding['reason'] if binding else 'binding is not registered'}", "tls_authentication_ids")
        net = next((row for row in catalog["network_profiles"] if row["id"] == network), None)
        if net is None or not net["available"]:
            reason = "需要更新本机网络助手" if net and net.get("reason") == "NETWORK_HELPER_UPDATE_REQUIRED" else "当前网络命名空间不可用"
            raise ContractError("PROFILE_UNVERIFIED", f"网络预设 {network} 暂不可用：{reason}", "network_profile_ids")
        execution_profile = binding["profile"]
        if draft.workload is not None:
            execution_profile = {**execution_profile, "connection_policy": draft.workload.connection_policy}
        rows.append({
            "key_establishment_id": ke,
            "tls_authentication_id": auth,
            "tls_profile_id": binding["id"],
            "tls_profile": execution_profile,
            "network_profile_id": network,
            "network_profile": net,
        })
    return rows
