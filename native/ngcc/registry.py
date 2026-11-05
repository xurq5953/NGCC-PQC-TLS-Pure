"""Read the reviewed full Reference C registry; build and handshake states stay separate."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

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
    return json.loads(REGISTRY.read_text(encoding="utf-8"))["algorithms"]


def enabled() -> list[dict]:
    return [
        row
        for row in algorithms()
        if (row.get("primitive_status") == "pass" or row.get("adaptation_status") == "pass") and row.get("tls_eligible") and row.get("implementation", "").lower().startswith("reference")
    ]


def environment() -> dict[str, str]:
    from tools.transport.curl import _safe_environment

    env = _safe_environment()
    env["OPENSSL_CONF"] = str(RUNTIME / "openssl.cnf")
    env["OPENSSL_MODULES"] = str(RUNTIME / "install/lib/ossl-modules")
    env["LD_LIBRARY_PATH"] = str(RUNTIME / "install/lib") + ":" + str(ROOT / ".runtime/crypto/install/lib")
    return env
