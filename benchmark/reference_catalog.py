"""Declaration-only Reference C algorithm inventory for the experiment menu."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from native.ngcc import registry as ngcc
from native.nist.catalog import algorithms as nist_algorithms
from profiles.tls.backends import reference
from profiles.tls.inspection import once_per_inspection

if TYPE_CHECKING:
    from .types import Draft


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


def tls_proof() -> dict:
    """Read saved TLS results; binary artifact verification waits until execution."""
    try:
        runtime = reference.prefix().parent
        provider_bytes = (runtime / "provider-build-report.json").read_bytes()
        proof = json.loads(provider_bytes)
        validation = json.loads((runtime / "validation-report.json").read_text())
        if validation.get("reports", {}).get("provider-build-report.json") != hashlib.sha256(provider_bytes).hexdigest():
            return {}
        proof["tls_available_ids"] = sorted(set(proof.get("tls_available_ids", [])) & set(validation.get("tls_available_ids", [])))
        proof["tls_failures"] = [*proof.get("tls_failures", []), *validation.get("failures", [])]
        return proof
    except (OSError, ValueError):
        return {}


@once_per_inspection
def algorithms() -> list[dict]:
    rows = []
    proof = tls_proof()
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
            if available:
                provider = provider_algorithms.get(source["id"], {})
                if (source["id"] not in verified and not adapted) or provider.get("module_sha256") != source.get("module_sha256"):
                    available = False
                    reason = "Reference TLS 验证失败" if source["id"] in failures else "Reference TLS 验证尚未通过"
            key = source.get("canonical_id", f"{'auth' if sig else 'ke'}-ngcc-{source['id']}")
            hybrids = reference.hybrid_choices(key) if not sig else []
            rows.append({
                **source,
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
                "modes": ["pure_pqc", "hybrid"] if sig or hybrids else ["pure_pqc"],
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
            "available": True,
            "reason": None,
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


def choices(kind: str) -> list[dict]:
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
    }
    return [{key: value for key, value in row.items() if key in fields} for row in algorithms() if row["kind"] == kind]


def validate(draft: Draft) -> None:
    from tools.contracts.errors import ContractError

    inventory = {row["id"]: row for row in algorithms()}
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
