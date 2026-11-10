"""Read the reviewed full Reference C registry; build and handshake states stay separate."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from native.platform_support import IS_MACOS, loader_environment

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "ngcc-pilot"
REGISTRY = PILOT / "registry.json"
RUNTIME = ROOT / ".runtime/ngcc"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def algorithms() -> list[dict]:
    if not REGISTRY.exists():
        return []
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))["algorithms"]
    parameters = PILOT / "parameter-registry.json"
    if parameters.is_file():
        reviewed = json.loads(parameters.read_text(encoding="utf-8"))
        if reviewed.get("base_registry_sha256") != digest(REGISTRY):
            if IS_MACOS:
                return rows  # New base build; parameter results must be merged again.
            raise RuntimeError("Parameter registry baseline changed; merge parameter evidence again")
        by_id = {row["id"]: row for row in rows}
        by_id.update((row["id"], row) for row in reviewed["algorithms"])
        rows = list(by_id.values())
    return rows


def enabled() -> list[dict]:
    """Keep the legacy rank-based runtime on its original single-parameter registry."""
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))["algorithms"] if REGISTRY.exists() else []
    return [
        row
        for row in rows
        if (row.get("primitive_status") == "pass" or row.get("adaptation_status") == "pass") and row.get("tls_eligible") and row.get("implementation", "").lower().startswith("reference")
    ]


def environment() -> dict[str, str]:
    from tools.transport.curl import _safe_environment

    env = _safe_environment()
    env["OPENSSL_CONF"] = str(RUNTIME / "openssl.cnf")
    env["OPENSSL_MODULES"] = str(RUNTIME / "install/lib/ossl-modules")
    env["LD_LIBRARY_PATH"] = str(RUNTIME / "install/lib") + ":" + str(ROOT / ".runtime/crypto/install/lib")
    return loader_environment(env, RUNTIME / "install/lib")
