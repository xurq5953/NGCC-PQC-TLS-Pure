"""Retained synthetic qualification for the three RFC 10024 groups."""

import json
import sys

from benchmark.registration import qualify
from native.ngcc.registry import ROOT
from profiles.tls.reference_bindings import bindings


def main() -> None:
    selected = []
    for signature, kem, classical in (
        ("auth-nist-mldsa65", "ke-nist-mlkem768", "x25519"),
        ("auth-nist-mldsa65", "ke-nist-mlkem768", "p256"),
        ("auth-nist-mldsa87", "ke-nist-mlkem1024", "p384"),
        ("auth-classic-ecdsa-p384", "ke-nist-mlkem1024", "p384"),
    ):
        selected.append(next(row["id"] for row in bindings() if row["tls_authentication_id"] == signature and row["key_establishment_id"] == kem and row["tls_mode"] == "hybrid" and row["classical_group"] == classical))
    result = qualify(sys.argv[1], selected)
    (ROOT / "ngcc-pilot/reports/reference-hybrid-fullchain.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
