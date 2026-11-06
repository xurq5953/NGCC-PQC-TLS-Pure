"""Declaration-only Reference C algorithm inventory for the experiment menu."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from native.ngcc import registry as ngcc
from native.nist.catalog import algorithms as nist_algorithms
from profiles.tls.backends import reference, registered
from profiles.tls.inspection import once_per_inspection

if TYPE_CHECKING:
    from .types import Draft

NIST_STANDARDS = {"ML-KEM": "FIPS 203", "ML-DSA": "FIPS 204", "SLH-DSA": "FIPS 205"}


def runtime_issue(identity: str, failures: dict[str, str]) -> str | None:
    if identity not in failures:
        return None
    return {
        "sqisign2d-push12-lvl1-shake": "密钥生成触发原始实现断言",
        "tins-reference-iccs": "原始实现生成的签名未通过证书请求验签",
        "uvw-signature-reference-iccs": "签名操作超时，未完成证书准备",
        "hep-qc-reference-iccs": "公钥超过 TLS KeyShare 的 65535 字节字段上限",
        "qctm-128": "公钥超过 TLS KeyShare 的 65535 字节字段上限",
        "uvw-kem-reference-iccs": "公钥超过 TLS KeyShare 的 65535 字节字段上限",
    }.get(identity, "最近一次 TLS 验证失败，可保留选择并重试")


@once_per_inspection
def tls_proof(backend_id: str = reference.BACKEND_ID) -> dict:
    """Read saved TLS results; binary artifact verification waits until execution."""
    try:
        backend = registered()[backend_id]
        runtime = backend.prefix().parent
        provider_bytes = (runtime / "provider-build-report.json").read_bytes()
        proof = json.loads(provider_bytes)
        validation = json.loads((runtime / "validation-report.json").read_text()) if backend_id == reference.BACKEND_ID else backend.validation()
        if (
            validation.get("backend_id") != backend_id
            or proof.get("backend_id") != backend_id
            or validation.get("reports", {}).get("provider-build-report.json") != hashlib.sha256(provider_bytes).hexdigest()
        ):
            return {}
        if backend_id != reference.BACKEND_ID:
            return {**proof, "tls_available_ids": validation.get("tls_available_ids", []), "verified_pairs": validation.get("verified_pairs", [])}
        proof["tls_available_ids"] = sorted(set(proof.get("tls_available_ids", [])) & set(validation.get("tls_available_ids", [])))
        proof["tls_failures"] = [*proof.get("tls_failures", []), *validation.get("failures", [])]
        return proof
    except (OSError, ValueError):
        return {}


@once_per_inspection
def algorithms(backend_id: str = reference.BACKEND_ID) -> list[dict]:
    rows = []
    proof = tls_proof() if backend_id == reference.BACKEND_ID else tls_proof(backend_id)
    strict = backend_id != reference.BACKEND_ID
    verified_keys = {key for pair in proof.get("verified_pairs", []) for key in (pair["key_establishment_id"], pair["tls_authentication_id"])}
    verified = set(proof.get("tls_available_ids", []))
    provider_algorithms = {row["id"]: row for row in proof.get("algorithms", [])}
    failures = {row["id"]: row.get("reason", "TLS 握手验证失败") for row in proof.get("tls_failures", [])}
    for collection, values in (("NIST", nist_algorithms()), ("NGCC", ngcc.algorithms())):
        for source in values:
            sig = source["kind"] == "signature"
            identity = source.get("descriptor_identity") or {}
            parameter = source.get("parameter_set") or identity.get("parameter_id", "")
            reference_c = source.get("implementation", "").lower().startswith("reference")
            iccs = bool(source.get("uses_iccs"))
            adapted_iccs = iccs and source.get("adaptation_status") == "pass" and source.get("build_status") == "pass"
            adapted = (adapted_iccs or source.get("allow_unverified_runtime")) and source.get("adaptation_status") == "pass" and source.get("build_status") == "pass"
            available = bool(reference_c and (source.get("primitive_status") == "pass" or adapted) and source.get("tls_eligible"))
            reason = source.get("blocked_reason") if not available else None
            if not reference_c and source.get("primitive_status") == "pass":
                reason = "官方 Reference 仅有 ICCS 路径，优化实现不符合当前要求"
            provider = provider_algorithms.get(source["id"], {})
            native = provider.get("implementation_source") == "native"
            if native:
                available = bool(collection == "NIST" and source["id"] in verified and provider.get("implementation_version") and provider.get("tls_name") and provider.get("code_point"))
                reason = None if available else "该库的原生实现尚未通过 TLS 验证"
            elif available and ((source["id"] not in verified and (strict or not adapted)) or not source.get("module_sha256") or provider.get("module_sha256") != source["module_sha256"]):
                available = False
                reason = "Reference TLS 验证失败" if source["id"] in failures else "Reference TLS 验证尚未通过"
            key = source.get("canonical_id", f"{'auth' if sig else 'ke'}-ngcc-{source['id']}")
            if strict and key not in verified_keys:
                available = False
                reason = "该 TLS 后端尚未验证此参数集"
            hybrids = reference.hybrid_choices(key) if not (sig or strict) else []
            rows.append({
                **source,
                **{field: provider[field] for field in ("tls_name", "code_point", "openssl_name") if field in provider},
                "implementation_source": "native" if native else "shared-module",
                "implementation_version": provider.get("implementation_version") or source.get("source_commit") or source.get("archive_sha256"),
                "algorithm_standard": NIST_STANDARDS.get(source["family"]) if collection == "NIST" else None,
                "id": key,
                "source_id": source["id"],
                "collection": collection,
                "label": (
                    f"{source['family']}-{parameter}"
                    if collection == "NIST"
                    else parameter
                    if parameter and source["family"].casefold() in parameter.casefold()
                    else source["family"] + (" " + parameter if parameter else "")
                ),
                "parameter_set": parameter,
                "available": available,
                "reason": reason or (None if available else "无可用的非 ICCS Reference C 实现"),
                "runtime_issue": source.get("runtime_issue") or runtime_issue(source["id"], failures),
                "security_level": (source.get("security_level") or source.get("claimed_nist_level") or source.get("oqs_level")) if collection == "NIST" else None,
                "security_bits": source.get("security_bits", source.get("claimed_security_bits")),
                "quantum_security_bits": source.get("quantum_security_bits", source.get("claimed_quantum_security_bits")),
                "validation_status": "experimental" if available and (iccs or source["id"] not in verified) else "verified" if available else "unavailable",
                "modes": ["pure_pqc", "hybrid"] if not strict and (sig or hybrids) else ["pure_pqc"],
                **({"classical_groups": [row["classical_group"] for row in hybrids]} if not sig else {}),
            })
    for curve, label, level, tls_name in (("p256", "P-256", 1, "ecdsa_secp256r1_sha256"), ("p384", "P-384", 3, "ecdsa_secp384r1_sha384")):
        rows.append({
            "id": "auth-classic-ecdsa-" + curve,
            "source_id": "ecdsa-" + curve,
            "family": "ECDSA",
            "label": "ECDSA " + label,
            "parameter_set": label,
            "kind": "signature",
            "collection": "经典",
            "security_level": None,
            "classical_security_bits": 128 if level == 1 else 192,
            "available": not strict,
            "reason": "该 TLS 后端尚未验证此参数集" if strict else None,
            "modes": ["hybrid"],
            "tls_name": tls_name,
            "curve": curve,
            "openssl_name": "EC",
        })
    rows.append({
        "id": "auth-classic-sm2",
        "source_id": "sm2",
        "family": "SM2",
        "label": "SM2",
        "parameter_set": "SM2",
        "kind": "signature",
        "collection": "经典",
        "security_level": None,
        "available": False,
        "reason": reference.SM2_UNAVAILABLE_REASON,
        "modes": ["hybrid"],
    })
    return rows


def choices(kind: str, backend_id: str = reference.BACKEND_ID) -> list[dict]:
    fields = {
        "id",
        "label",
        "family",
        "parameter_set",
        "collection",
        "available",
        "reason",
        "runtime_issue",
        "security_level",
        "claimed_security_bits",
        "claimed_quantum_security_bits",
        "security_bits",
        "quantum_security_bits",
        "security_strengths",
        "native_available",
        "security_level_basis",
        "modes",
        "classical_groups",
        "uses_iccs",
        "hash_backend",
        "validation_status",
        "implementation_source",
        "implementation_version",
        "algorithm_standard",
    }
    rows = algorithms() if backend_id == reference.BACKEND_ID else algorithms(backend_id)
    return [{key: value for key, value in row.items() if key in fields} for row in rows if row["kind"] == kind and (backend_id == reference.BACKEND_ID or row["available"])]


def validate(draft: Draft) -> None:
    from tools.contracts.errors import ContractError

    backend_id = draft.tls_backend_id
    rows = algorithms() if backend_id == reference.BACKEND_ID else algorithms(backend_id)
    inventory = {row["id"]: row for row in rows}
    if backend_id != reference.BACKEND_ID:
        if draft.tls_mode != "pure_pqc" or draft.network_profile_ids != ("local",):
            raise ContractError("PROFILE_UNVERIFIED", "该 TLS 后端仅开放本机纯 PQC 实验")
        allowed = {(pair["key_establishment_id"], pair["tls_authentication_id"]) for pair in tls_proof(backend_id).get("verified_pairs", [])}
        if any((kem, sig) not in allowed for kem in draft.key_establishment_ids for sig in draft.tls_authentication_ids):
            raise ContractError("PROFILE_UNVERIFIED", "所选 KEM 与签名组合尚未通过该 TLS 后端的握手验证")
    for key in (*draft.key_establishment_ids, *draft.tls_authentication_ids):
        row = inventory.get(key)
        if row is None or not row["available"]:
            raise ContractError("PROFILE_UNVERIFIED", row["reason"] if row else "请重新选择 Reference C 算法")
        if draft.tls_mode not in row["modes"]:
            raise ContractError("PROFILE_UNVERIFIED", row["family"] + " 不支持所选 TLS 模式")
        if draft.security_level and row["collection"] == "NIST" and (row.get("security_level") or 0) < draft.security_level:
            raise ContractError("PROFILE_UNVERIFIED", row["family"] + " 未达到所选最低安全类别")
        if row["kind"] == "kem":
            try:
                reference.resolve_group(key, draft.tls_mode, draft.classical_group, tls_name=row.get("tls_name"))
            except ValueError as error:
                raise ContractError("PROFILE_UNVERIFIED", str(error)) from error
