"""Audit project ABI integration independently of upstream algorithm diagnostics."""

from __future__ import annotations

import ctypes
import json
import sys

from native import toolchain as subprocess

from .registry import PILOT, algorithms, digest

sys.path.insert(0, str(PILOT))
import harness  # noqa: E402


def main() -> None:
    rows = algorithms()
    if len(rows) != 75:
        raise RuntimeError("Expected all 34 signatures and 41 KEMs")
    evidence = []
    modules = []
    for row in rows:
        path = PILOT / row["module"]
        if row.get("build_status") != "pass" or row.get("adaptation_status") != "pass" or digest(path) != row["module_sha256"]:
            raise RuntimeError("Incomplete or changed ABI module: " + row["family"])
        module = ctypes.CDLL(str(path))
        modules.append(module)
        get = getattr(module, row["getter"])
        get.restype = ctypes.POINTER(harness.Algorithm)
        value = get().contents
        if value.abi_version != 1 or value.kind != (1 if row["kind"] == "signature" else 2):
            raise RuntimeError("ABI version/kind mismatch: " + row["family"])
        for key, expected in row["descriptor_identity"].items():
            if getattr(value, key).decode() != expected:
                raise RuntimeError("Descriptor identity mismatch: " + row["family"])
        for key, expected in row["sizes"].items():
            if getattr(value, key) != expected:
                raise RuntimeError("Descriptor size mismatch: " + row["family"])
        operations = ("keypair", "sign", "verify") if row["kind"] == "signature" else ("keypair", "encaps", "decaps")
        if not all(getattr(value, key) for key in operations):
            raise RuntimeError("Adapter callback missing: " + row["family"])
        exported = subprocess.check_output(["nm", "-D", "--defined-only", str(path)], text=True)
        names = [line.split()[-1].split("@")[0] for line in exported.splitlines() if line.strip()]
        if names != [row["getter"]]:
            raise RuntimeError("Algorithm symbols escaped their module: " + row["family"])
        evidence.append({
            "id": row["id"],
            "family": row["family"],
            "kind": row["kind"],
            "uses_iccs": bool(row.get("uses_iccs")),
            "module_sha256": row["module_sha256"],
            "abi": "pass",
            "callbacks": list(operations),
            "primitive_status": row["primitive_status"],
            "tls_field_limits_exceeded": bool(row.get("tls_field_limits_exceeded")),
        })
    result = {
        "schema": "ngcc-adaptation-audit-1",
        "status": "pass",
        "modules_loaded_together": len(modules),
        "iccs_modules": sum(r["uses_iccs"] for r in evidence),
        "registry_sha256": digest(PILOT / "registry.json"),
        "results": evidence,
    }
    (PILOT / "reports/adaptation-audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    validation_file = PILOT.parent / ".runtime/tls-reference/validation-report.json"
    validation = json.loads(validation_file.read_text()) if validation_file.exists() else {}
    verified = set(validation.get("tls_available_ids", []))
    failed = {entry["id"] for entry in validation.get("failures", [])}
    primitive_pass = sum(row["primitive_status"] == "pass" for row in rows)
    lines = [
        "# NGCC 全量 Reference C 接口适配结果",
        "",
        "全部 **34 项签名、41 项 KEM** 均已完成构建与项目 ABI 登记，可在页面选择实验。其中 **51 项使用 ICCS、24 项使用非 ICCS 路径**。",
        f"原语诊断为 {primitive_pass} 项通过、{len(rows) - primitive_pass} 项失败。页面明确标记 ICCS，并保留各项运行诊断。",
        "",
        "TLS 列仅记录本轮握手与 HTTPS 诊断，接口适配状态和实际运行结果分别展示。完整结果见 [接口审计](adaptation-audit.json)、[ICCS 构建说明](../adapters/iccs/README.md) 与当前运行时验证报告。",
        "",
        "| 类别 | 算法 | 辅助路径 | 接口适配 | 原语诊断 | TLS/HTTPS 诊断 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        tls = "pass" if row["id"] in verified else "fail" if row["id"] in failed else "not_run"
        note = "保留官方实现与诊断记录"
        if row.get("tls_field_limits_exceeded"):
            note = "超出 TLS 字段尺寸，保留实验项并记录实际失败"
        lines.append(
            "| "
            + " | ".join(("签名" if row["kind"] == "signature" else "KEM", row["family"], "ICCS" if row.get("uses_iccs") else "非 ICCS", row["adaptation_status"], row["primitive_status"], tls, note))
            + " |"
        )
    lines += [
        "",
        "全部模块在同一进程加载并核对 ABI 版本、尺寸、回调、唯一导出 getter 与 SHA-256。原始来源见 `full-catalogue.json`；运行和安全诊断不等同于接口适配。",
        "ICCS 项不宣称安全类别；未知强度的 provider 内部桶不代表安全保证。官方算法主体不因诊断失败而修补。",
        "",
        "另外 9 项独立密钥交换协议仍单列于 `key-exchange-inventory.json`；它们是会话协议，不属于本表签名/KEM 的 75 项。",
    ]
    (PILOT / "reports/full-reference-inventory.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "results"}))


if __name__ == "__main__":
    main()
