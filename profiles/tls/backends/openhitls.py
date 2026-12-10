"""Versioned openHiTLS provider, transport and per-pair TLS evidence."""

import hashlib
import json
import os
from pathlib import Path

from native.platform_support import artifact_matches, loader_environment

from .provider import BUILD_REPORTS, ROOT, verified_report

BACKEND_ID = "openhitls"
PORT_BASE = 36000


def prefix() -> Path:
    return ROOT / ".runtime/tls-hitls/install"


def environment(base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    for name in tuple(env):
        if name.startswith(("OPENSSL_", "OQS_", "HITLS_", "LD_")):
            env.pop(name)
    env["LD_LIBRARY_PATH"] = str(prefix() / "lib")
    return loader_environment(env, prefix() / "lib")


def validation() -> dict:
    return verified_report(prefix().parent, BACKEND_ID)


def backend() -> dict:
    available = bool(validation())
    return {
        "id": BACKEND_ID,
        "label": "openHiTLS",
        "protocol": "TLS 1.3",
        "modes": ["pure_pqc"],
        "available": available,
        "reason": None if available else "请先构建 openHiTLS，并完成 TLS 握手与 HTTPS 验证",
    }


def runtime_facts(*, require_validation: bool = True) -> dict:
    runtime = prefix().parent
    proof = validation() if require_validation else None
    if require_validation and not proof:
        raise ValueError("openHiTLS 握手或应用报告与当前构建不匹配")
    artifacts = {}
    reports = {}
    for name in BUILD_REPORTS:
        content = (runtime / name).read_bytes()
        report = json.loads(content)
        if report["backend_id"] != BACKEND_ID or not report["artifacts"]:
            raise ValueError("openHiTLS 构建报告缺少运行时产物")
        artifacts.update(report["artifacts"])
        reports[name] = hashlib.sha256(content).hexdigest()
    for relative, expected in artifacts.items():
        path = ROOT / relative
        if not path.resolve().is_relative_to(ROOT) or not path.is_file() or not artifact_matches(path, expected):
            raise ValueError("openHiTLS 运行时文件已变更")
    if proof:
        reports = {**proof["reports"], "validation-report.json": hashlib.sha256((runtime / "validation-report.json").read_bytes()).hexdigest()}
    return {"backend_id": BACKEND_ID, "reports": reports, "artifacts": artifacts}
