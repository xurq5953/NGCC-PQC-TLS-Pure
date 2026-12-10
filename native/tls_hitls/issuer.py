"""OpenSSL CLI used only to issue and inspect openHiTLS benchmark certificates."""

from dataclasses import dataclass
from pathlib import Path

from profiles.tls.backends.provider import ROOT, provider_environment


@dataclass(frozen=True)
class CertificateIssuer:
    install: Path
    config: str

    def prefix(self) -> Path:
        return self.install

    def environment(self, base: dict[str, str] | None = None) -> dict[str, str]:
        env = provider_environment(self.install, base)
        env["OPENSSL_CONF"] = str(self.install / "ssl" / self.config)
        return env


def for_signature(row: dict) -> tuple[CertificateIssuer, str]:
    # Native OpenSSL emits standard PKCS#8 for ML-DSA/SLH-DSA. For the
    # experimental OIDs, retain the existing provider's key encodings.
    if row["family"] in {"ML-DSA", "SLH-DSA"}:
        name = row["family"] + "-" + row["parameter_set"].upper()
        return CertificateIssuer(ROOT / ".runtime/crypto/install", "openssl.cnf"), name
    key_type = row["openssl_name"] if row.get("curve") else row["tls_name"]
    return CertificateIssuer(ROOT / ".runtime/tls-reference/install", "oqs-provider.cnf"), key_type
