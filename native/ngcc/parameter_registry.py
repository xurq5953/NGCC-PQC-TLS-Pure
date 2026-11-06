"""Merge reviewed parameter-owner evidence into a stable native/TLS catalogue."""

from __future__ import annotations

import json

from .catalog_registry import tls_identifiers
from .registry import PILOT, digest

PUBLISHED = PILOT / "parameter-registry.json"
OWNERS = ("signatures", "kems", "iccs")


def merge() -> dict:
    from native.nist.catalog import algorithms as nist_algorithms

    baseline = {row["id"]: row for row in json.loads((PILOT / "registry.json").read_text())["algorithms"]}
    previous = json.loads(PUBLISHED.read_text()) if PUBLISHED.exists() else {}
    codes = dict(previous.get("code_points", {}))
    kinds = dict(previous.get("code_point_kinds", {}))
    kinds.update((row["id"], row["kind"]) for row in previous.get("algorithms", []))
    reserved = {kind: {row["code_point"] for row in [*baseline.values(), *nist_algorithms()] if row["kind"] == kind and row.get("code_point")} for kind in ("signature", "kem")}
    records = {}
    reports = {}
    for owner in OWNERS:
        report = PILOT / "adapters/parameters" / owner / "result.json"
        if not report.exists():
            raise RuntimeError("Parameter owner has not produced evidence: " + owner)
        reports[owner] = {"path": report.relative_to(PILOT).as_posix(), "sha256": digest(report)}
        for source in json.loads(report.read_text())["parameters"]:
            identity = source.get("legacy_id") if source.get("legacy_id") in baseline else source["id"]
            if identity in records and records[identity].get("reference_path") != source.get("reference_path"):
                raise RuntimeError("Parameter identity collision: " + identity)
            row = dict(source)
            row["id"] = identity
            base = baseline[row["base_id"]]
            for key in ("archive", "archive_sha256", "source_url", "official_rank", "official_title", "kind", "family"):
                row.setdefault(key, base.get(key))
            if row["archive_sha256"] != base["archive_sha256"]:
                raise RuntimeError("Parameter uses a different official archive: " + identity)
            row["security_level"] = None
            row["security_level_basis"] = None
            row["claimed_nist_level"] = None
            row["nist_level"] = None
            # Preserve exact existing parameter strength; other parameters need their own evidence.
            same_parameter = identity == base["id"] and row.get("reference_path", "").split(" (")[0] == base.get("reference_path", "").split(" (")[0]
            if same_parameter:
                row["security_bits"] = row.get("security_bits") or base.get("claimed_security_bits")
                row["quantum_security_bits"] = row.get("quantum_security_bits") or base.get("claimed_quantum_security_bits")
            else:
                row["security_bits"] = source.get("security_bits")
                row["quantum_security_bits"] = source.get("quantum_security_bits")
            row["claimed_security_bits"] = row.get("security_bits")
            row["claimed_quantum_security_bits"] = row.get("quantum_security_bits")
            if identity in baseline:
                row["tls_name"] = base["tls_name"]
                row["experimental_oid"] = base["experimental_oid"]
                row["code_point"] = base["code_point"]
            else:
                if identity not in codes:
                    used = reserved[row["kind"]] | {code for key, code in codes.items() if kinds.get(key) == row["kind"]}
                    limit = 0xFF00 if row["kind"] == "kem" else 0x10000
                    codes[identity] = next(code for code in range(0xFE00, limit) if code not in used)
                    kinds[identity] = row["kind"]
                row["code_point"] = codes[identity]
                row["tls_name"], row["experimental_oid"] = tls_identifiers(identity)
            # OQS requires a provider ABI bucket; this does not filter NGCC choices.
            row["oqs_level"] = base.get("oqs_level") or 1
            row["native_available"] = row.get("build_status") == "pass" and bool(row.get("descriptor_identity"))
            row["allow_unverified_runtime"] = row["native_available"] and row.get("adaptation_status") == "pass"
            row["tls_eligible"] = row["native_available"]
            if row["native_available"] and row.get("primitive_status") in {"fail", "timeout", "blocked"}:
                row["runtime_issue"] = source.get("runtime_issue") or ("该参数集的原语检查超时，可选择重试" if row["primitive_status"] == "timeout" else "该参数集的原语检查未通过，可选择重试")
            size = row.get("sizes", {})
            # KEM entries also need the extension, vector and KeyShareEntry headers.
            overflow = size.get("signature_bytes_max", 0) > 65535 if row["kind"] == "signature" else size.get("public_key_bytes", 0) > 65525 or size.get("ciphertext_bytes", 0) > 65527
            if overflow:
                row.update(tls_eligible=False, blocked_reason="该参数集超出 TLS 1.3 字段长度上限")
            elif row["kind"] == "signature" and size.get("public_key_bytes", 0) > 4 * 1024 * 1024:
                row.update(tls_eligible=False, blocked_reason="该参数集公钥超出当前 TLS 证书列表容量")
            if row.get("build_status") == "pass":
                module = PILOT / row["module"]
                if not module.is_file() or digest(module) != row.get("module_sha256"):
                    raise RuntimeError("Parameter module differs from its evidence: " + identity)
            else:
                row["tls_eligible"] = False
                row["blocked_reason"] = "该参数集的 Reference C 构建未通过"
            records[identity] = row
    merged = {
        "schema_version": 1,
        "base_registry_sha256": digest(PILOT / "registry.json"),
        "owner_reports": reports,
        "code_points": codes,
        "code_point_kinds": kinds,
        "algorithms": sorted(records.values(), key=lambda row: (row["kind"], row["official_rank"], row["parameter_set"], row["id"])),
    }
    temporary = PUBLISHED.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(PUBLISHED)
    return merged
