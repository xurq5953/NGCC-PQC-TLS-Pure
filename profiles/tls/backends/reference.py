"""OpenSSL/OQS portable-C backend and registered RFC 10024 group mapping.

Catalog functions do not execute binaries or inspect expensive build artifacts.
Runtime verification is explicitly invoked after an experiment starts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from native.platform_support import artifact_matches

from .provider import NATIVE_POLICY, ROOT, build_identity, provider_environment, selected_prefix, verified_report

BACKEND_ID = "oqs-reference"
PORT_BASE = 28000
RFC10024 = "https://www.rfc-editor.org/rfc/rfc10024.html"
RFC8998 = "https://www.rfc-editor.org/rfc/rfc8998.html"
SM2_UNAVAILABLE_REASON = "当前 OpenSSL/OQS 未实现 RFC 8998 的 SM2 TLS 1.3 身份认证"
PURE_GROUPS = {
    "ke-nist-mlkem512": "mlkem512",
    "ke-nist-mlkem768": "mlkem768",
    "ke-nist-mlkem1024": "mlkem1024",
    "ke-nist-hqc1": "hqc1",
    "ke-nist-hqc3": "hqc3",
    "ke-nist-hqc5": "hqc5",
}
HYBRID_GROUPS = {
    ("ke-nist-mlkem768", "x25519"): ("X25519MLKEM768", 0x11EC, 3, 128),
    ("ke-nist-mlkem768", "p256"): ("SecP256r1MLKEM768", 0x11EB, 3, 128),
    ("ke-nist-mlkem1024", "p384"): ("SecP384r1MLKEM1024", 0x11ED, 5, 192),
}


def prefix() -> Path:
    return selected_prefix(ROOT / ".runtime/tls-reference", BACKEND_ID)


def environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """Pin processes to the same portable-C OpenSSL/provider prefix."""
    return provider_environment(prefix(), base)


def backend() -> dict:
    return {
        "id": BACKEND_ID,
        "label": "OpenSSL + OQS",
        "protocol": "TLS 1.3",
        **build_identity(prefix()),
        "modes": ["pure_pqc", "hybrid"],
        "hybrid_standard": "RFC 10024",
        "hybrid_standard_url": RFC10024,
        "classical_groups": ["x25519", "p256", "p384"],
        "sm2": {"available": False, "reason": SM2_UNAVAILABLE_REASON, "standard_url": RFC8998},
    }


def resolve_group(kem_id: str, tls_mode: str, classical_group: str | None, *, tls_name: str | None = None) -> str:
    """Return a provider NamedGroup, without creating ad hoc hybrid groups.

    ``tls_name`` is obtained from a verified NGCC/NIST registry for pure KEMs.
    Arbitrary classical/PQC pairs must not silently map to a different group.
    """
    if tls_mode == "pure_pqc":
        if classical_group is not None:
            raise ValueError("纯 PQC 模式不能包含经典密钥交换")
        group = tls_name or PURE_GROUPS.get(kem_id)
        if not group:
            raise ValueError("该 KEM 尚无 Reference TLS NamedGroup")
        return group
    if tls_mode != "hybrid":
        raise ValueError("未知 TLS 协议模式")
    combination = HYBRID_GROUPS.get((kem_id, classical_group))
    if combination is None:
        raise ValueError("该组合不是当前后端支持的 RFC 10024 混合密钥建立组")
    return combination[0]


def hybrid_choices(kem_id: str) -> list[dict]:
    return [
        {"classical_group": classical, "tls_group": value[0], "code_point": value[1], "pqc_security_level": value[2], "classical_security_bits": value[3], "standard": "RFC 10024"}
        for (kem, classical), value in HYBRID_GROUPS.items()
        if kem == kem_id
    ]


def require_pqc_chain(tls_mode: str, leaf_is_pqc: bool, ca_is_pqc: bool) -> None:
    if tls_mode == "pure_pqc" and not (leaf_is_pqc and ca_is_pqc):
        raise ValueError("纯 PQC 模式需要 PQC 身份认证签名和 PQC CA 证书链")


def runtime_facts(runtime: Path | None = None, *, require_validation: bool = True) -> dict:
    """Explicit post-start verification; never called from backend catalog."""
    runtime = runtime or prefix().parent
    reports = {}
    artifacts = {}
    for name in ("build-report.json", "provider-build-report.json", "transport-build-report.json"):
        path = runtime / name
        if not path.is_file():
            raise ValueError("Reference TLS 运行时尚未构建完成")
        value = json.loads(path.read_text())
        if name != "transport-build-report.json" and value.get("pqc_implementation_policy") not in {"official-reference-c-only", NATIVE_POLICY}:
            raise ValueError("TLS 运行时未满足 Reference C 实现策略")
        reports[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        artifacts.update(value.get("artifacts", {}))
    for relative, expected in artifacts.items():
        path = ROOT / relative
        if not path.resolve().is_relative_to(ROOT) or not path.is_file() or not artifact_matches(path, expected):
            raise ValueError("Reference TLS 运行时文件已变更")
    if not require_validation:
        return {"backend_id": BACKEND_ID, "reports": reports, "artifacts": artifacts, "implementation": build_identity(runtime / "install")["implementation"]}
    validation_path = runtime / "validation-report.json"
    if not validation_path.is_file():
        raise ValueError("Reference TLS 握手及应用验证尚未完成")
    validation = json.loads(validation_path.read_text())
    native = validation.get("pqc_implementation_policy") == NATIVE_POLICY
    if native and not verified_report(runtime, BACKEND_ID):
        raise ValueError("OpenSSL 原生 NIST 验证记录与当前运行时不匹配")
    for name in ("provider-build-report.json", "handshake-report.json", "application-report.json"):
        path = runtime / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != validation.get("reports", {}).get(name):
            raise ValueError("Reference TLS 验证记录与当前运行时不匹配")
        reports[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    reports[validation_path.name] = hashlib.sha256(validation_path.read_bytes()).hexdigest()
    return {"backend_id": BACKEND_ID, "reports": reports, "artifacts": artifacts, "implementation": NATIVE_POLICY if native else "reference-c"}
