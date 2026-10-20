"""Stable versioned classification plus current native and real TLS bindings."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

from app.business.pqc.orchestration import service
from profiles.tls import gateway
from tools.contracts.validate import validate

from .matrix import FIXED_POLICY, LIMITS, TRIPLE, digest

ROOT = Path(__file__).resolve().parents[4]
STABLE_CAPABILITY_FIELDS = (
    *TRIPLE,
    "declared",
    "built",
    "selftest_passed",
    "runtime_compatible",
    "available",
    "reason_code",
    "build_id",
    "binary_sha256",
    "requested_implementation",
    "actual_implementation",
)


def classification(algorithm_id: str, parameter_set_id: str, metadata: list) -> dict:
    for row in metadata:
        if row["algorithm_id"] == algorithm_id and row["parameter_set_id"] == parameter_set_id:
            value = deepcopy(row["security_classification"])
            validate("security_classification", value)
            return value
    return dict(classification_id="unknown", scheme="unknown", value=None, label="来源未登记", source_ref=None)


def stable_catalog(options: dict) -> dict:
    return {
        **options,
        "signatures": [
            dict(
                selection=item["selection"],
                manifest=item["manifest"],
                security_classification=item["security_classification"],
                capability={key: item["capability"].get(key) for key in STABLE_CAPABILITY_FIELDS},
            )
            for item in options["signatures"]
        ],
    }


def options() -> dict:
    metadata = json.loads((ROOT / "profiles/algorithms/parameter-metadata.json").read_text())
    sources = json.loads((ROOT / "profiles/algorithms/security-sources.json").read_text())
    for item in metadata:
        if item["security_classification"]["source_ref"] not in sources:
            raise ValueError("Security classification source token is not registered")
    native = service.runner()
    signatures = []
    for manifest in sorted(native.manifests, key=lambda value: tuple(value[key] for key in TRIPLE)):
        if manifest["kind"] != "signature":
            continue
        cap = next(value for value in native._capabilities if all(value[key] == manifest[key] for key in TRIPLE))
        signatures.append(
            dict(
                selection={key: manifest[key] for key in TRIPLE},
                manifest=deepcopy(manifest),
                capability=deepcopy(cap),
                security_classification=classification(manifest["algorithm_id"], manifest["parameter_set_id"], metadata),
            )
        )
    bindings = []
    for binding in json.loads((ROOT / "profiles/tls/key-establishment-bindings.json").read_text()):
        value = dict(binding)
        try:
            profile = gateway.resolve_profile(binding["tls_profile_id"])
            validate("tls_profile", profile)
            if profile["expected_group"] != binding["expected_group"]:
                raise ValueError("TLS binding differs from verified profile")
            value.update(tls_profile=profile, available=True, reason_code=None)
        except (OSError, ValueError, RuntimeError):
            value.update(tls_profile=None, available=False, reason_code="PROFILE_UNVERIFIED")
        value["security_classification"] = (
            classification(**binding["kem"], metadata=metadata)
            if binding["kem"]
            else dict(classification_id="no-pq-kem", scheme="not_applicable", value=None, label="经典密钥交换，无 PQ KEM", source_ref=None)
        )
        bindings.append(value)
    value = dict(
        control_contract_version="1.1.0",
        signatures=signatures,
        key_establishments=bindings,
        scenarios=[
            dict(id="normal", available=True, reason=None),
            dict(id="first-amount-plus-one", available=os.environ.get("DEMO_MODE") == "true", reason=None if os.environ.get("DEMO_MODE") == "true" else "DEMO_MODE 未启用"),
        ],
        fixed_policy=FIXED_POLICY,
        limits=LIMITS,
    )
    value["catalog_revision"] = digest(dict(options=stable_catalog(value), metadata=metadata, sources=sources))
    validate("experiment_options", value)
    return value
