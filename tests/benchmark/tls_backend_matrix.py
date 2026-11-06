"""Verify all three installed TLS backends against the same algorithm inventory."""

import json
from pathlib import Path

from app.business.pqc.benchmark_api.service import public_view
from benchmark import menu, reference_catalog
from native.ngcc import registry
from native.ngcc.modules import reference_modules
from native.nist.catalog import declarations
from profiles.tls.backends import registered
from profiles.tls.inspection import inspection
from tools.contracts.boundary import normalize_control


def verify() -> list[dict]:
    shared = {row["id"]: row for row in reference_modules(registry.algorithms())}
    nist = declarations()
    options = normalize_control(200, {"code": "0000", "msg": "ok", "data": public_view(menu.options())})
    summary = []
    for backend_id, backend in registered().items():
        backend.runtime_facts()
        proof = reference_catalog.tls_proof(backend_id)
        built = {row["id"]: row for row in proof.get("algorithms", [])}
        for identity, expected in shared.items():
            row = built[identity]
            if row.get("implementation_source") != "shared-module" or Path(row["module"]).resolve() != Path(expected["module"]).resolve() or row["module_sha256"] != expected["module_sha256"]:
                raise ValueError(f"{backend_id} uses a different module for {identity}")
        entry = next(row for row in options["tls_backends"] if row["id"] == backend_id)
        if not entry["available"] or not entry["backend_version"]:
            raise ValueError(f"{backend_id} has no versioned selection")
        selections = {row["id"]: row for key in ("key_establishments", "tls_authentications") for row in entry.get(key, options[key])}
        native_count = 0
        for algorithm in nist:
            row = selections[algorithm["canonical_id"]]
            native = algorithm["family"] in {"ML-KEM", "ML-DSA", "SLH-DSA"}
            source = "native" if native else "shared-module"
            if row["validation_status"] != "verified" or not row["available"] or row.get("implementation_source") != source or not row.get("implementation_version"):
                raise ValueError(f"{backend_id} has no verified {source} selection for {row['id']}")
            native_count += int(native)
        summary.append({"backend": backend_id, "version": entry["backend_version"], "shared_ngcc": len(shared), "verified_nist": len(nist), "native_nist": native_count})
    return summary


if __name__ == "__main__":
    with inspection():
        print(json.dumps(verify(), indent=2))
