"""Tongsuo TLS 1.3 using the project's Reference C algorithm modules."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from native.platform_support import artifact_matches

from .provider import BUILD_REPORTS as BUILD_REPORTS
from .provider import NATIVE_POLICY, ROOT, build_identity, provider_environment, selected_prefix, verified_report
from .provider import PROOF_REPORTS as PROOF_REPORTS

BACKEND_ID = "tongsuo"
PORT_BASE = 32000


def prefix() -> Path:
    return selected_prefix(ROOT / ".runtime/tls-tongsuo", BACKEND_ID)


def environment(base: dict[str, str] | None = None) -> dict[str, str]:
    return provider_environment(prefix(), base)


def validation() -> dict:
    """Catalog lookup only. Check report links without running a binary."""
    return verified_report(prefix().parent, BACKEND_ID)


def backend() -> dict:
    available = bool(validation())
    return {
        "id": BACKEND_ID,
        "label": "Tongsuo TLS",
        "protocol": "TLS 1.3",
        **build_identity(prefix()),
        "modes": ["pure_pqc"],
        "available": available,
        "reason": None if available else "请先构建铜锁并验证至少一组 NGCC 握手与 HTTPS 传输",
    }


def build_artifacts(runtime: Path | None = None) -> dict[str, str]:
    runtime = runtime or prefix().parent
    artifacts = {}
    for name in BUILD_REPORTS:
        report = json.loads((runtime / name).read_bytes())
        if report.get("backend_id") != BACKEND_ID or (name != "transport-build-report.json" and report.get("pqc_implementation_policy") not in {"official-reference-c-only", NATIVE_POLICY}):
            raise ValueError("铜锁构建报告与所选后端或算法实现不匹配")
        artifacts.update(report["artifacts"])
    for relative, expected in artifacts.items():
        path = ROOT / relative
        if not path.resolve().is_relative_to(ROOT) or not path.is_file() or not artifact_matches(path, expected):
            raise ValueError("铜锁 TLS 运行时文件已变更")
    return artifacts


def runtime_facts(*, require_validation: bool = True) -> dict:
    runtime = prefix().parent
    if not require_validation:
        reports = {name: hashlib.sha256((runtime / name).read_bytes()).hexdigest() for name in BUILD_REPORTS}
        return {"backend_id": BACKEND_ID, "implementation": build_identity(prefix())["implementation"], "reports": reports, "artifacts": build_artifacts(runtime)}
    proof = validation()
    if not proof:
        raise ValueError("铜锁 TLS 运行时缺少匹配的握手与应用验证")
    artifacts = build_artifacts()
    reports = {**proof["reports"], "validation-report.json": hashlib.sha256((runtime / "validation-report.json").read_bytes()).hexdigest()}
    return {"backend_id": BACKEND_ID, "implementation": proof.get("pqc_implementation_policy", "reference-c"), "reports": reports, "artifacts": artifacts}
