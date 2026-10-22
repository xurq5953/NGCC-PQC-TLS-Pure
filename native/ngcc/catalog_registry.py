"""Combine all official submissions with reviewed Reference C adapter evidence."""

from __future__ import annotations

import argparse
import json
import re
import uuid
from collections import Counter

from .registry import PILOT, REGISTRY, digest

RESULTS = (
    "adapters/signatures/result.json",
    "adapters/kem_first/result.json",
    "adapters/kem_second/result.json",
    "adapters/full_reference/result.json",
    "adapters/full_reference/more-result.json",
    "adapters/full_reference/pike-result.json",
    "adapters/more_signatures/result.json",
    "adapters/aigis_reference_sig/result.json",
    "adapters/aigis_reference_kem/result.json",
)
REASONS = {
    "iccs_only": "官方 Reference 运算依赖 ICCS 辅助函数，未提供可选的非 ICCS 路径。",
    "reference_iccs_only": "Reference 仅提供 ICCS 路径；非 ICCS 优化实现不符合要求。",
    "optimized_only_non_iccs": "非 ICCS 路径依赖 AVX2 或汇编，不符合 Reference C 要求。",
    "upstream_defect": "官方原包存在已确认的算法实现缺陷，本项目不修复算法核心。",
    "missing_reference_dependency": "官方 SHA3 参考分支缺少 fips202.c 实现，无法链接。",
    "upstream_primitive_failure": "官方 Reference 原语检查触发断言失败，未修改算法核心。",
    "reference_build_failure": "官方 Reference 分支构建失败，详细原因已记录。",
    "primitive_timeout": "Reference 原语检查超时，未通过当前实验验收。",
    "tls_field_overflow": "公钥或签名大小超出 TLS 1.3 字段容量。",
    "security_claim_unavailable": "原语已通过，但官方参数安全强度尚未确认，暂不能登记 TLS。",
    "assessment_pending": "适配审查尚未完成。",
}


def read_rows(path: str) -> list[dict]:
    target = PILOT / path
    if not target.exists():
        return []
    value = json.loads(target.read_text(encoding="utf-8"))
    return value if isinstance(value, list) else value["algorithms"]


def collect(*, write_registry: bool = True) -> dict:
    """Publish only hash-matching primitive results; do not infer TLS handshake success."""
    official = read_rows("full-catalogue.json")
    if len(official) != 75 or Counter(r["kind"] for r in official) != {"signature": 34, "kem": 41}:
        raise RuntimeError("Official catalogue differs from reviewed 34 signatures / 41 KEMs; review before publication")
    results = {}
    result_sources = {}
    for path in RESULTS:
        for row in read_rows(path):
            key = row["archive"].split("/")[-1]
            results[key] = row
            result_sources[key] = path
    audits = {r["archive"]: r for r in read_rows("reports/reference-audit.json")}
    claims = json.loads((PILOT / "security-claims.json").read_text(encoding="utf-8"))["algorithms"]
    entries = []
    assessments = []
    for item in official:
        filename = item["archive"].split("/")[-1]
        row = {**results.get(filename, {}), **item}
        row.setdefault("id", "ngcc-" + re.sub(r"[^a-z0-9]+", "-", item["family"].lower()).strip("-"))
        row.setdefault("implementation", "Reference (inspected; unavailable)")
        row.setdefault("build_status", "blocked")
        row.setdefault("primitive_status", "blocked")
        row["assessment_evidence"] = "reports/full-reference-assessment.json"
        row["result_evidence"] = result_sources.get(filename)
        audit = audits.get(item["archive"], {})
        if not row.get("reference_path") and audit.get("reference_files"):
            row["reference_path"] = audit["reference_files"][0].rsplit("/", 1)[0]
        raw_reason = row.get("blocked_reason")
        assessment = {
            "family": item["family"],
            "kind": item["kind"],
            "archive_sha256": item["archive_sha256"],
            "result_evidence": row["result_evidence"],
            "previous_detail": raw_reason,
            "reference_hash_evidence": audit.get("reference_hash_evidence", {}),
            "source_audit": "reports/reference-audit.json",
        }
        code = row.get("blocked_code")
        if item["family"] == "BIKE_MLThre":
            code = "reference_iccs_only"
            row.update(implementation="Reference (inspected; unavailable)", primitive_status="blocked", build_status="blocked")
            if audit.get("reference_files"):
                row["reference_path"] = audit["reference_files"][0].rsplit("/", 1)[0]
            for key in ("module", "getter", "module_sha256", "descriptor_identity", "sizes"):
                row.pop(key, None)
        elif item["family"] in {"Mithril", "Octarine"}:
            code = "optimized_only_non_iccs"
        elif item["family"] == "DKEM":
            code = "missing_reference_dependency"
        elif row["primitive_status"] != "pass" and code not in REASONS:
            code = "iccs_only" if row["build_status"] in {"blocked", "not_run"} else "reference_build_failure"
        claim = claims.get(item["family"])
        if claim:
            row["claimed_security_bits"] = claim["claimed_security_bits"]
            row["security_claim_evidence"] = claim
        elif not row.get("security_claim_evidence"):
            row["claimed_security_bits"] = None
        bits = row.get("claimed_security_bits")
        row["oqs_level"] = (5 if bits >= 256 else 3 if bits >= 192 else 1 if bits >= 128 else 0) if isinstance(bits, int) else 0
        row["nist_level"] = None
        row["security_level_basis"] = "claim_floor_mapping" if row["oqs_level"] else "unknown"
        row["parameter_set"] = (row.get("descriptor_identity") or {}).get("parameter_id") or row.get("parameter_set")
        row["tls_name"] = "ngcc_" + re.sub(r"[^a-z0-9]+", "_", row["id"].lower()).strip("_")
        row["code_point"] = (0xFE80 if item["kind"] == "signature" else 0xFE60) + item["official_rank"]
        row["experimental_oid"] = "2.25." + str(uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/xurq5953/NGCC-PQC-TLS#" + row["tls_name"]).int)
        row["tls_eligible"] = row["primitive_status"] == "pass" and row["implementation"].startswith("Reference")
        size = row.get("sizes") or {}
        if row["tls_eligible"]:
            if digest(PILOT / row["module"]) != row.get("module_sha256"):
                raise RuntimeError(f"Primitive evidence module mismatch: {row['id']}")
            code = None
            if item["kind"] == "kem" and (size.get("public_key_bytes", 0) > 65000 or size.get("ciphertext_bytes", 0) > 65535):
                code = "tls_field_overflow"
            elif item["kind"] == "signature" and size.get("signature_bytes_max", 0) > 65535:
                code = "tls_field_overflow"
            elif not row["oqs_level"]:
                code = "security_claim_unavailable"
            if code:
                row["tls_eligible"] = False
                row["tls_blocked_reason"] = REASONS[code]
        row["blocked_code"] = code
        row["blocked_reason"] = REASONS.get(code) if code else None
        for key in ("evp_status", "tls_status", "enabled", "blocked_reason_code"):
            row.pop(key, None)
        entries.append(row)
        assessment.update(blocked_code=code, blocked_reason=row["blocked_reason"])
        assessments.append(assessment)
    value = {
        "schema_version": 2,
        "source": "https://www.niccs.org.cn/niccs/Round1Additional/pc/list.html",
        "selection": "All 34 signature and 41 KEM submissions in official category order; one reviewed reference parameter per usable submission",
        "policy": "Official Reference C only; no AVX2/NEON/assembly algorithm variants; non-ICCS runtime hash paths; no algorithm implementation repairs",
        "separate_key_exchange_catalogue": "catalogue-key-exchange.json",
        "algorithms": entries,
    }
    summary = {
        "total": len(entries),
        "signature": 34,
        "kem": 41,
        "downloaded": sum(r.get("download_status") == "pass" for r in entries),
        "primitive_pass": sum(r["primitive_status"] == "pass" for r in entries),
        "tls_eligible": sum(bool(r["tls_eligible"]) for r in entries),
        "blocked_codes": dict(Counter(r["blocked_code"] for r in entries if r["blocked_code"])),
    }
    reports = PILOT / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "full-reference-assessment.json").write_text(json.dumps({"algorithms": assessments}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (reports / "full-reference-inventory.json").write_text(json.dumps({"summary": summary, **value}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if write_registry:
        REGISTRY.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"summary": summary, **value}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Publish registry after all adapter owners have frozen their modules")
    args = parser.parse_args()
    print(json.dumps(collect(write_registry=args.write)["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
