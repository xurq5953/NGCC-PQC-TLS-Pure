"""Explicit benchmark leaf preparation; ordinary startup only validates/reuses."""

from __future__ import annotations

import hashlib
import os
import secrets
import ssl
import subprocess
import tempfile
from pathlib import Path

from tools.contracts.errors import ContractError
from tools.transport.curl import _safe_environment

from . import gateway as base
from . import ngcc as extension
from .inspection import once_per_inspection

ROOT = base.ROOT
MATERIALS = base.RUNTIME.parent / "benchmark/gateway/certificates"
ALGORITHMS = {"auth-ecdsa-p256": ("EC", "id-ecPublicKey", "ECDSA P-256", "ecdsa_secp256r1_sha256"), "auth-mldsa65": ("ML-DSA-65", "ML-DSA-65", "ML-DSA-65", "mldsa65")}
EXTENSIONS = "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n"


def algorithms() -> dict[str, tuple[str, str, str, str]]:
    values = dict(ALGORITHMS)
    for binding in extension.bindings():
        row = extension.authentication(binding["tls_authentication_id"])
        if row:
            values[binding["tls_authentication_id"]] = (row["tls_name"], row["tls_name"], row["family"], row["tls_name"])
    return values


def openssl(*arguments: str, input_bytes: bytes | None = None, ngcc: bool = False) -> bytes:
    result = subprocess.run(
        [str(ROOT / ".runtime/crypto/install/bin/openssl"), *arguments], input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_safe_environment(ngcc=ngcc), timeout=120, umask=0o077
    )
    if result.returncode:
        raise ContractError("PROFILE_UNVERIFIED", "Locked OpenSSL rejected benchmark certificate material")
    return result.stdout


def paths(authentication_id: str) -> tuple[Path, Path]:
    if authentication_id not in algorithms():
        raise ContractError("PROFILE_UNVERIFIED", "Unknown benchmark leaf authentication")
    return MATERIALS / (authentication_id + ".pem"), MATERIALS / (authentication_id + ".key.pem")


@once_per_inspection
def certificate_metadata(authentication_id: str) -> dict:
    def command(*arguments: str) -> bytes:
        return openssl(*arguments, ngcc=authentication_id.startswith("auth-ngcc-"))

    cert, key = paths(authentication_id)
    base._private_file(cert, boundary=MATERIALS)
    base._private_file(key, boundary=MATERIALS)
    ca = base.ca_certificate_file()
    details = command("x509", "-in", str(cert), "-noout", "-text").decode()
    expected = algorithms()[authentication_id]
    if f"Public Key Algorithm: {expected[1]}" not in details or "ecdsa-with-SHA256" not in details or (authentication_id == "auth-ecdsa-p256" and "prime256v1" not in details):
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark leaf or CA signature algorithm differs")
    if any(value not in details for value in ("DNS:localhost, IP Address:127.0.0.1", "TLS Web Server Authentication", "Digital Signature", "CA:FALSE")):
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark certificate policy differs")
    command("verify", "-CAfile", str(ca), "-purpose", "sslserver", "-verify_hostname", "localhost", str(cert))
    command("x509", "-in", str(cert), "-checkend", "86400", "-noout")
    public_key = command("pkey", "-in", str(key), "-pubout")
    if public_key != command("x509", "-in", str(cert), "-pubkey", "-noout"):
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark certificate and private key differ")
    pem = cert.read_bytes()
    if pem.count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise ContractError("PROFILE_UNVERIFIED", "Exactly one leaf must be sent")
    der = ssl.PEM_cert_to_DER_cert(pem.decode("ascii"))
    ca_der = ssl.PEM_cert_to_DER_cert(ca.read_text())
    validity = command("x509", "-in", str(cert), "-noout", "-dates").decode().splitlines()
    extra = extension.authentication(authentication_id)
    return {
        "server_name": "localhost",
        "public_key_type": expected[2],
        "public_key_oid": extra["experimental_oid"] if extra else "1.2.840.10045.2.1" if authentication_id == "auth-ecdsa-p256" else "2.16.840.1.101.3.4.3.18",
        "issuer_signature_algorithm": "ecdsa-with-SHA256",
        "ca_public_key_type": "ECDSA P-256",
        "server_certificate_der_sha256": hashlib.sha256(der).hexdigest(),
        "server_certificate_pem_sha256": hashlib.sha256(pem).hexdigest(),
        "ca_certificate_der_sha256": hashlib.sha256(ca_der).hexdigest(),
        "leaf_der_bytes": len(der),
        "sent_chain_der_bytes": len(der),
        "sent_chain_certificates": 1,
        "root_is_trust_anchor_only": True,
        "validity_policy_days": 365,
        "validity": validity,
        "key_usage": "digitalSignature",
        "extended_key_usage": "serverAuth",
        "san": ["DNS:localhost", "IP:127.0.0.1"],
        "authentication_label": expected[2] + "叶子认证 + ECDSA CA",
    }


def prepare() -> dict:
    from benchmark.store import Store

    from .benchmark_gateway import _runtime_facts

    _runtime_facts()
    store = Store()
    store.directory(MATERIALS.parent)
    selected = algorithms()
    missing = []
    for auth in selected:
        cert, key = paths(auth)
        if cert.exists() and key.exists():
            certificate_metadata(auth)
        elif cert.exists() or key.exists():
            raise ContractError("PROFILE_UNVERIFIED", "Incomplete existing certificate pair; preserving it")
        else:
            missing.append(auth)
    if not missing:
        return {auth: certificate_metadata(auth) for auth in selected}
    ca = base.ca_certificate_file()
    ca_key = ca.parent / "ca.key.pem"
    base._private_file(ca_key, boundary=ca.parent)
    ca_details = openssl("x509", "-in", str(ca), "-noout", "-text").decode()
    if "prime256v1" not in ca_details or "CA:TRUE" not in ca_details or openssl("pkey", "-in", str(ca_key), "-pubout") != openssl("x509", "-in", str(ca), "-pubkey", "-noout"):
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark requires the original matching ECDSA P-256 CA")
    stage = Path(tempfile.mkdtemp(prefix=".certificates-", dir=MATERIALS.parent))
    stage.chmod(0o700)
    store.write(stage / "server.ext", EXTENSIONS.encode())
    # Failed stages remain private for diagnosis; never overwrite old materials.
    for auth in missing:
        algorithm = selected[auth]
        use_ngcc = auth.startswith("auth-ngcc-")
        key, csr, cert = stage / (auth + ".key.pem"), stage / (auth + ".csr.pem"), stage / (auth + ".pem")
        args = ["genpkey", "-algorithm", algorithm[0], "-out", str(key)]
        if auth == "auth-ecdsa-p256":
            args.extend(["-pkeyopt", "ec_paramgen_curve:P-256"])
        openssl(*args, ngcc=use_ngcc)
        openssl("req", "-new", "-key", str(key), "-subj", "/CN=NGCC benchmark localhost", "-out", str(csr), ngcc=use_ngcc)
        openssl(
            "x509",
            "-req",
            "-in",
            str(csr),
            "-CA",
            str(ca),
            "-CAkey",
            str(ca_key),
            "-set_serial",
            "0x" + secrets.token_hex(16),
            "-days",
            "365",
            "-sha256",
            "-extfile",
            str(stage / "server.ext"),
            "-out",
            str(cert),
            ngcc=use_ngcc,
        )
        for path in (key, csr, cert):
            path.chmod(0o600)
    store.directory(MATERIALS)
    for auth in missing:
        # link is exclusive: existing material is never silently overwritten.
        for suffix in (".key.pem", ".pem"):
            os.link(stage / (auth + suffix), MATERIALS / (auth + suffix))
            (stage / (auth + suffix)).unlink()
    return {auth: certificate_metadata(auth) for auth in selected}


def main() -> None:
    import json

    print(json.dumps(prepare()))


if __name__ == "__main__":
    main()
