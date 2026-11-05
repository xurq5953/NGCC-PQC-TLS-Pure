"""PQC CA and leaf materials for the Reference TLS backend."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import ssl
import subprocess
import tempfile
from pathlib import Path

from benchmark.reference_catalog import algorithms
from tools.contracts.errors import ContractError
from tools.transport.curl import _safe_environment

from . import gateway as base
from .backends import reference
from .inspection import inspection, once_per_inspection

MATERIALS = base.RUNTIME.parent / "benchmark/gateway/reference-certificates"
EXTENSIONS = "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n"


@once_per_inspection
def authentication(identity: str) -> dict:
    row = next((row for row in algorithms() if row["kind"] == "signature" and row["id"] == identity and row["available"]), None)
    if row is None:
        raise ContractError("PROFILE_UNVERIFIED", "Reference signature is unavailable")
    return row


def command(*args: str) -> bytes:
    result = subprocess.run([str(reference.prefix() / "bin/openssl"), *args], env=reference.environment(_safe_environment()), capture_output=True, timeout=300, umask=0o077)
    if result.returncode:
        raise ContractError("PROFILE_UNVERIFIED", "Reference OpenSSL certificate operation failed: " + result.stderr.decode(errors="replace")[-700:])
    return result.stdout


def paths(identity: str) -> tuple[Path, Path]:
    authentication(identity)
    return MATERIALS / (identity + ".pem"), MATERIALS / (identity + ".key.pem")


def ca_file(identity: str) -> Path:
    authentication(identity)
    return MATERIALS / (identity + ".ca.pem")


@once_per_inspection
def experimental_ready(identity: str) -> bool:
    """A failed experimental certificate attempt does not become a gateway listener."""
    from benchmark.store import Store

    try:
        row = authentication(identity)
        record = Store().read_json(MATERIALS / (identity + ".ready.json"))
        if record.get("module_sha256") != row.get("module_sha256"):
            return False
        cert, key = paths(identity)
        return all(_material_hash(path) == record.get("artifacts", {}).get(path.name) for path in (cert, key, ca_file(identity)))
    except (OSError, ValueError, ContractError):
        return False


def _material_hash(path: Path) -> str:
    base._private_file(path, boundary=MATERIALS)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preparation_failure(identity: str, stage: str, error: Exception) -> ContractError:
    """Retain a source-bound diagnostic without exposing OpenSSL paths or key material."""
    from benchmark.store import Store, now

    row = authentication(identity)
    reason = "签名接口返回失败" if any(name in str(error) for name in ("oqs_sig_sign", "ASN1_item_sign_ctx")) else "证书操作超时" if isinstance(error, subprocess.TimeoutExpired) else "证书操作失败"
    Store().write_json(
        MATERIALS / (identity + ".failure.json"),
        {"schema": "reference-certificate-failure-1", "module_sha256": row.get("module_sha256"), "stage": stage, "reason": reason, "recorded_at": now()},
    )
    return ContractError("PROFILE_UNVERIFIED", f"{row['family']}：TLS 证书准备在“{stage}”阶段失败（{reason}）；算法适配选项保留，本次实验无法进行 TLS 握手")


def require_materials(identity: str) -> None:
    """A registered adapter need not have succeeded in issuing a TLS certificate."""
    from benchmark.store import Store

    row = authentication(identity)
    cert, key = paths(identity)
    if all(path.exists() for path in (cert, key, ca_file(identity))):
        return
    failure = None
    try:
        record = Store().read_json(MATERIALS / (identity + ".failure.json"))
        if record.get("schema") == "reference-certificate-failure-1" and record.get("module_sha256") == row.get("module_sha256"):
            failure = record
    except (OSError, ValueError, ContractError):
        pass
    if failure:
        reason = f"最近一次证书准备在“{failure['stage']}”阶段失败（{failure['reason']}）"
    else:
        reason = "所选签名的 TLS 证书尚未准备成功"
    raise ContractError("PROFILE_UNVERIFIED", f"{row['family']}：{reason}；算法适配选项保留，本次实验无法进行 TLS 握手")


@once_per_inspection
def certificate_metadata(identity: str) -> dict:
    require_materials(identity)
    row = authentication(identity)
    cert, key = paths(identity)
    ca = ca_file(identity)
    for path in (cert, key, ca):
        base._private_file(path, boundary=MATERIALS)
    command("verify", "-CAfile", str(ca), "-purpose", "sslserver", "-verify_hostname", "localhost", str(cert))
    command("x509", "-in", str(cert), "-checkend", "86400", "-noout")
    if command("pkey", "-in", str(key), "-pubout") != command("x509", "-in", str(cert), "-pubkey", "-noout"):
        raise ContractError("PROFILE_UNVERIFIED", "Reference certificate/key mismatch")
    details = command("x509", "-in", str(cert), "-noout", "-text").decode()
    ca_details = command("x509", "-in", str(ca), "-noout", "-text").decode()
    leaf_type = re.search(r"Public Key Algorithm:\s*([^\n]+)", details)
    ca_type = re.search(r"Public Key Algorithm:\s*([^\n]+)", ca_details)
    issuer_type = re.search(r"Signature Algorithm:\s*([^\n]+)", details)
    if not leaf_type or not ca_type or not issuer_type:
        raise ContractError("PROFILE_UNVERIFIED", "Cannot inspect Reference certificate algorithms")

    def normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    if row["collection"] != "经典":
        expected = {normalize(row["tls_name"]), normalize(row["label"])}
        if row["collection"] == "NGCC":
            expected.add(normalize(row["family"]))
        if any(normalize(match[1]) not in expected for match in (leaf_type, ca_type, issuer_type)):
            raise ContractError("PROFILE_UNVERIFIED", "PQC certificate chain algorithm differs from selected signature")
    if not all(text in details for text in ("DNS:localhost, IP Address:127.0.0.1", "TLS Web Server Authentication", "Digital Signature", "CA:FALSE")):
        raise ContractError("PROFILE_UNVERIFIED", "Reference leaf policy differs")
    pem = cert.read_bytes()
    der = ssl.PEM_cert_to_DER_cert(pem.decode())
    ca_der = ssl.PEM_cert_to_DER_cert(ca.read_text())
    return {
        "server_name": "localhost",
        "public_key_type": leaf_type[1].strip(),
        "public_key_oid": row.get("oid", row.get("experimental_oid")),
        "issuer_signature_algorithm": issuer_type[1].strip(),
        "ca_public_key_type": ca_type[1].strip(),
        "pqc_leaf": row["collection"] != "经典",
        "pqc_ca": row["collection"] != "经典",
        "server_certificate_der_sha256": hashlib.sha256(der).hexdigest(),
        "server_certificate_pem_sha256": hashlib.sha256(pem).hexdigest(),
        "ca_certificate_der_sha256": hashlib.sha256(ca_der).hexdigest(),
        "leaf_der_bytes": len(der),
        "sent_chain_der_bytes": len(der),
        "sent_chain_certificates": 1,
        "root_is_trust_anchor_only": True,
        "validity_policy_days": 365,
        "key_usage": "digitalSignature",
        "extended_key_usage": "serverAuth",
        "san": ["DNS:localhost", "IP:127.0.0.1"],
        "authentication_label": row["label"],
    }


@inspection()
def prepare(authentication_ids: list[str] | None = None, *, validate_existing: bool = True, include_experimental: bool = True) -> dict:
    """Create missing materials; startup defers existing certificate checks to the selected experiment."""
    from benchmark.store import Store

    from .reference_bindings import bindings

    store = Store()
    store.directory(MATERIALS)
    selected = sorted({row["tls_authentication_id"] for row in bindings()})
    if not include_experimental:
        selected = [identity for identity in selected if authentication(identity).get("validation_status") != "experimental"]
    if authentication_ids is not None:
        if not set(authentication_ids) <= set(selected):
            raise ContractError("PROFILE_UNVERIFIED", "Unknown Reference authentication selection")
        selected = sorted(set(authentication_ids))
    created = set()
    for identity in selected:
        cert, key = paths(identity)
        ca = ca_file(identity)
        ca_key = MATERIALS / (identity + ".ca.key.pem")
        targets = (cert, key, ca, ca_key)
        if all(path.exists() for path in targets):
            for path in targets:
                base._private_file(path, boundary=MATERIALS)
            continue
        if any(path.exists() for path in targets):
            raise ContractError("PROFILE_UNVERIFIED", "Incomplete Reference certificate set; preserving files")
        row = authentication(identity)

        def issue(operation: str, *args: str) -> bytes:
            try:
                return command(*args)
            except (ContractError, subprocess.TimeoutExpired) as error:
                raise _preparation_failure(identity, operation, error) from error

        stage = Path(tempfile.mkdtemp(prefix=".prepare-", dir=MATERIALS))
        store.write(stage / "server.ext", EXTENSIONS.encode())
        staged = [stage / path.name for path in targets]
        leaf, leaf_key, root, root_key = staged
        key_args = ["genpkey", "-algorithm", row.get("openssl_name", row["tls_name"])]
        if row.get("curve"):
            key_args += ["-pkeyopt", "ec_paramgen_curve:" + row["parameter_set"]]
        digest_args = (["-sha384"] if row["curve"] == "p384" else ["-sha256"]) if row.get("curve") else []
        issue("CA 密钥生成", *key_args, "-out", str(root_key))
        issue(
            "CA 自签名",
            "req",
            *digest_args,
            "-new",
            "-x509",
            "-key",
            str(root_key),
            "-subj",
            "/CN=Reference TLS CA " + hashlib.sha256(identity.encode()).hexdigest()[:24],
            "-days",
            "365",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-out",
            str(root),
        )
        issue("服务器密钥生成", *key_args, "-out", str(leaf_key))
        csr = stage / "leaf.csr"
        issue("服务器证书请求签名", "req", *digest_args, "-new", "-key", str(leaf_key), "-subj", "/CN=localhost", "-out", str(csr))
        issue(
            "服务器证书签发",
            "x509",
            *digest_args,
            "-req",
            "-in",
            str(csr),
            "-CA",
            str(root),
            "-CAkey",
            str(root_key),
            "-set_serial",
            "0x" + secrets.token_hex(16),
            "-days",
            "365",
            "-extfile",
            str(stage / "server.ext"),
            "-out",
            str(leaf),
        )
        for source, target in zip(staged, targets):
            source.chmod(0o600)
            os.link(source, target)
            source.unlink()
        created.add(identity)
    result = {}
    for identity in selected:
        if not validate_existing and identity not in created:
            result[identity] = {"status": "prepared"}
            continue
        try:
            result[identity] = certificate_metadata(identity)
        except (ContractError, subprocess.TimeoutExpired) as error:
            raise _preparation_failure(identity, "证书链与密钥验证", error) from error
        row = authentication(identity)
        if row.get("validation_status") == "experimental":
            cert, key = paths(identity)
            record = {"schema": "iccs-certificate-ready-1", "module_sha256": row["module_sha256"], "artifacts": {path.name: _material_hash(path) for path in (cert, key, ca_file(identity))}}
            store.write_json(MATERIALS / (identity + ".ready.json"), record)
    return result


if __name__ == "__main__":
    import json

    print(json.dumps(prepare()))
