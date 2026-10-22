"""NGCC benchmark candidates backed by the separate build and TLS evidence."""

from __future__ import annotations

import json

from native.ngcc import registry as native
from tools.contracts.errors import ContractError

from .inspection import once_per_inspection


@once_per_inspection
def runtime_facts() -> dict:
    build_path = native.RUNTIME / "build-report.json"
    tls_path = native.PILOT / "reports/tls-integration.json"
    build = json.loads(build_path.read_text())
    tls = json.loads(tls_path.read_text())
    registry_hash = native.digest(native.REGISTRY)
    if build.get("registry_sha256") != registry_hash or tls.get("registry_sha256") != registry_hash or tls.get("build_report_sha256") != native.digest(build_path):
        raise ContractError("SOURCE_UNVERIFIED", "NGCC build or TLS evidence is stale")
    artifacts = build.get("artifacts", {})
    if not artifacts:
        raise ContractError("SOURCE_UNVERIFIED", "NGCC artifact inventory is missing")
    for relative, expected in artifacts.items():
        path = native.ROOT / relative
        if not path.resolve().is_relative_to(native.ROOT) or not path.is_file() or native.digest(path) != expected:
            raise ContractError("SOURCE_UNVERIFIED", "An NGCC runtime artifact changed")
    modules = {}
    for row in native.enabled():
        path = native.PILOT / row["module"]
        if not path.resolve().is_relative_to(native.PILOT) or native.digest(path) != row["module_sha256"]:
            raise ContractError("SOURCE_UNVERIFIED", "An NGCC algorithm module changed")
        modules[row["id"]] = row["module_sha256"]
    return {"registry_sha256": registry_hash, "build_report_sha256": native.digest(build_path), "tls_report_sha256": native.digest(tls_path), "artifacts": artifacts, "modules": modules}


@once_per_inspection
def bindings() -> list[dict]:
    """A real TLS pass is a candidate, never the 100-message qualification."""
    report_path = native.PILOT / "reports/tls-integration.json"
    if not report_path.exists() or not (native.RUNTIME / "build-report.json").exists():
        return []
    try:
        runtime_facts()
    except (OSError, ValueError, KeyError, ContractError):
        return []
    report = json.loads(report_path.read_text())
    algorithms = {row["id"]: row for row in native.enabled()}
    evp = {row["id"] for row in report.get("evp", []) if row.get("status") == "pass"}
    rows = []
    seen = set()
    for proof in report.get("tls", []):
        kem, sig = algorithms.get(proof.get("kem_id")), algorithms.get(proof.get("signature_id"))
        if proof.get("status") != "pass" or not (kem or sig):
            continue
        if any(proof.get(key) is not True for key in ("ca_hostname_verified", "curl_application_data")) or proof.get("session_resumption") is not False or proof.get("early_data") is not False:
            continue
        if (proof.get("kem_id") is not None and (not kem or kem["kind"] != "kem")) or (proof.get("signature_id") is not None and (not sig or sig["kind"] != "signature")):
            continue
        if any(row["id"] not in evp for row in (kem, sig) if row):
            continue
        group = kem["tls_name"] if kem else "X25519"
        if proof.get("actual_group") != group or proof.get("certificate_verify_code_point") != (sig["code_point"] if sig else 0x0403):
            continue
        k, s = (kem["official_rank"] if kem else 0), (sig["official_rank"] if sig else 0)
        ident = f"bench-ngcc-s{s}-k{k}"
        if ident in seen:
            raise ContractError("PROFILE_UNVERIFIED", "Duplicate NGCC TLS evidence")
        seen.add(ident)
        rows.append({
            "id": ident,
            "key_establishment_id": "ke-ngcc-" + kem["id"] if kem else "ke-x25519",
            "tls_authentication_id": "auth-ngcc-" + sig["id"] if sig else "auth-ecdsa-p256",
            "port": 26000 + s * 11 + k,
            "server_name": "localhost",
            "expected_group": group,
            "ngcc": True,
            "kem_id": kem["id"] if kem else None,
            "signature_id": sig["id"] if sig else None,
            "network_profiles": ["local"],
        })
    return sorted(rows, key=lambda row: row["port"])


def labels(kind: str) -> dict[str, str]:
    prefix = "ke-ngcc-" if kind == "kem" else "auth-ngcc-"
    return {prefix + row["id"]: f"{row['family']} · {(row.get('descriptor_identity') or {}).get('parameter_id', row['id'])}" for row in native.algorithms() if row["kind"] == kind}


def authentication(authentication_id: str) -> dict | None:
    return next((row for row in native.enabled() if row["kind"] == "signature" and authentication_id == "auth-ngcc-" + row["id"]), None)


def normalize_group(value: str | None) -> str | None:
    names = {"0x001d": "X25519", "0x11ec": "X25519MLKEM768"}
    names.update({f"0x{row['code_point']:04x}": row["tls_name"] for row in native.enabled() if row["kind"] == "kem"})
    return names.get(value.lower(), value) if isinstance(value, str) else value


def metadata() -> list[dict]:
    accepted = bindings()
    passed = {row[key] for row in accepted for key in ("kem_id", "signature_id") if row[key]}
    report = {}
    try:
        runtime_facts()
        report = json.loads((native.PILOT / "reports/tls-integration.json").read_text())
    except (OSError, ValueError, KeyError, ContractError):
        pass
    evp = {row["id"]: row["status"] for row in report.get("evp", [])}
    attempted = {row.get(key) for row in report.get("tls", []) for key in ("kem_id", "signature_id")}
    return [
        {
            **row,
            "evp_status": evp.get(row["id"], "not_run"),
            "tls_status": "pass" if row["id"] in passed else "fail" if row["id"] in attempted else "blocked" if row.get("primitive_status") == "blocked" else "not_run",
            "fullchain_status": "not_run",
            "available": False,
        }
        for row in native.algorithms()
    ]
