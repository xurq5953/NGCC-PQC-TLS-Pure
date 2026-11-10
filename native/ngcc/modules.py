"""Select reviewed algorithm modules and describe their TLS-independent C ABI."""

from __future__ import annotations

import json
from collections.abc import Iterable

from native.platform_support import assert_native_binary

from .registry import PILOT, digest


def reference_modules(rows: Iterable[dict]) -> list[dict]:
    """Keep native-only rows so backends can expose EVP separately from TLS."""
    selected = []
    for row in rows:
        adapted = row.get("allow_unverified_runtime") and row.get("adaptation_status") == "pass" and row.get("build_status") == "pass"
        if (row.get("primitive_status") != "pass" and not adapted) or not (row.get("tls_eligible") or row.get("native_available")):
            continue
        implementation = row.get("implementation", "").lower()
        if "reference" not in implementation or "optimized" in implementation:
            continue
        module = PILOT / row["module"]
        if not module.is_file() or digest(module) != row["module_sha256"]:
            raise RuntimeError("Reference module checksum mismatch: " + row["id"])
        assert_native_binary(module)
        selected.append({**row, "module": str(module)})
    return selected


def module_spec(row: dict) -> str:
    """Generate a C ngcc_module_spec initializer for any ABI-consuming backend."""
    kind = {"signature": "NGCC_KIND_SIGNATURE", "kem": "NGCC_KIND_KEM"}[row["kind"]]
    identity = row["descriptor_identity"]
    sizes = row["sizes"]
    fields = {"path": str(PILOT / row["module"]), "getter": row["getter"], **{key: identity[key] for key in ("algorithm_id", "parameter_id", "implementation_id")}}
    declarations = [f".{key} = {json.dumps(value)}" for key, value in fields.items()]
    declarations.append(f".kind = {kind}")
    for key in ("public_key_bytes", "secret_key_bytes", "signature_bytes_max", "ciphertext_bytes", "shared_secret_bytes"):
        declarations.append(f".{key} = {int(sizes[key])}")
    return "{\n    " + ",\n    ".join(declarations) + "\n}"
