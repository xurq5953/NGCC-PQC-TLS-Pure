"""Process environment for TLS libraries using the OpenSSL provider interface."""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from native.platform_support import loader_environment
from profiles.tls.inspection import once_per_inspection

ROOT = Path(__file__).resolve().parents[3]
NATIVE_POLICY = "native-nist-and-shared-reference"
BUILD_REPORTS = ("build-report.json", "provider-build-report.json", "transport-build-report.json")
PROOF_REPORTS = (*BUILD_REPORTS, "handshake-report.json", "application-report.json")


@dataclass(frozen=True)
class ProviderRuntime:
    """An explicitly pinned provider installation, including during qualification."""

    BACKEND_ID: str
    install: Path

    def prefix(self) -> Path:
        return self.install

    def environment(self, base: dict[str, str] | None = None) -> dict[str, str]:
        return provider_environment(self.install, base)


@once_per_inspection
def verified_report(runtime: Path, backend_id: str) -> dict:
    try:
        proof = json.loads((runtime / "validation-report.json").read_bytes())
        if proof.get("backend_id") != backend_id or not proof.get("verified_pairs"):
            return {}
        for name in PROOF_REPORTS:
            if hashlib.sha256((runtime / name).read_bytes()).hexdigest() != proof["reports"][name]:
                return {}
        return proof
    except (OSError, KeyError, TypeError, ValueError):
        return {}


def selected_prefix(legacy: Path, backend_id: str) -> Path:
    candidate = legacy.with_name(legacy.name + "-native")
    proof = verified_report(candidate, backend_id)
    return (candidate if proof.get("qualified") is True and proof.get("pqc_implementation_policy") == NATIVE_POLICY else legacy) / "install"


@once_per_inspection
def build_identity(install: Path) -> dict:
    try:
        report = json.loads((install.parent / "provider-build-report.json").read_bytes())
    except (ValueError, OSError):
        return {"implementation": "reference-c"}
    implementation = NATIVE_POLICY if report.get("pqc_implementation_policy") == NATIVE_POLICY else "reference-c"
    return {"implementation": implementation, **{key: report[key] for key in ("liboqs_version", "oqs_provider_version") if key in report}}


def provider_environment(install: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    for key in tuple(env):
        if key.startswith(("OPENSSL_", "OQS_")) or key.startswith(("LD_", "DYLD_")):
            env.pop(key, None)
    env.update({
        "OPENSSL_CONF": str(install / "ssl/oqs-provider.cnf"),
        "OPENSSL_MODULES": str(install / "lib/ossl-modules"),
        "LD_LIBRARY_PATH": str(install / "lib"),
    })
    return loader_environment(env, install / "lib")
