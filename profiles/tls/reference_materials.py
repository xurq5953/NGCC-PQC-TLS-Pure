"""Backend-scoped PQC CA and leaf materials for Reference TLS experiments."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import ssl
import subprocess
import tempfile
from functools import partial
from pathlib import Path

from benchmark.reference_catalog import algorithms
from tools.contracts.errors import ContractError
from tools.transport.curl import _safe_environment

from . import runtime as base
from .backends import openhitls, reference, registered
from .inspection import inspection, invalidate, once_per_inspection

MATERIALS = base.RUNTIME.parent / "benchmark/gateway/reference-certificates"
EXTENSIONS = "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n"


@once_per_inspection
def authentication(identity: str, backend_id: str = reference.BACKEND_ID) -> dict:
    inventory = algorithms() if backend_id == reference.BACKEND_ID else algorithms(backend_id)
    row = next((row for row in inventory if row["kind"] == "signature" and row["id"] == identity and row["available"]), None)
    if row is None:
        inventory = algorithms(backend_id, exploratory=True)
        row = next((row for row in inventory if row["kind"] == "signature" and row["id"] == identity and row["available"]), None)
    if row is None:
        raise ContractError("PROFILE_UNVERIFIED", "Reference signature is unavailable")
    return row


def _directory(backend_id: str) -> Path:
    if backend_id not in registered():
        raise ContractError("PROFILE_UNVERIFIED", "Unknown TLS backend")
    return MATERIALS if backend_id == reference.BACKEND_ID else MATERIALS.with_name(backend_id + "-certificates")


def command(*args: str, backend_id: str = reference.BACKEND_ID, certificate_row: dict | None = None) -> bytes:
    if backend_id == openhitls.BACKEND_ID:
        from native.tls_hitls.issuer import for_signature

        if certificate_row is None:
            raise ValueError("An openHiTLS certificate requires its signature identity")
        backend, _ = for_signature(certificate_row)
    else:
        backend = registered()[backend_id]
    result = subprocess.run([str(backend.prefix() / "bin/openssl"), *args], env=backend.environment(_safe_environment()), capture_output=True, timeout=300, umask=0o077)
    if result.returncode:
        raise ContractError("PROFILE_UNVERIFIED", f"{backend_id} certificate operation failed: " + result.stderr.decode(errors="replace")[-700:])
    return result.stdout


def paths(identity: str, backend_id: str = reference.BACKEND_ID) -> tuple[Path, Path]:
    authentication(identity, backend_id)
    directory = _directory(backend_id)
    return directory / (identity + ".pem"), directory / (identity + ".key.pem")


def ca_file(identity: str, backend_id: str = reference.BACKEND_ID) -> Path:
    authentication(identity, backend_id)
    return _directory(backend_id) / (identity + ".ca.pem")


@once_per_inspection
def experimental_ready(identity: str, backend_id: str = reference.BACKEND_ID) -> bool:
    """A failed experimental certificate attempt does not become a gateway listener."""
    from benchmark.store import Store

    try:
        row = authentication(identity, backend_id)
        directory = _directory(backend_id)
        record = Store().read_json(directory / (identity + ".ready.json"))
        if record.get("backend_id", reference.BACKEND_ID) != backend_id or record.get("module_sha256") != row.get("module_sha256"):
            return False
        cert, key = paths(identity, backend_id)
        return all(_material_hash(path, directory) == record.get("artifacts", {}).get(path.name) for path in (cert, key, ca_file(identity, backend_id)))
    except (OSError, ValueError, ContractError):
        return False


def _material_hash(path: Path, directory: Path) -> str:
    base._private_file(path, boundary=directory)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preparation_failure(identity: str, stage: str, error: Exception, backend_id: str) -> ContractError:
    """Retain a source-bound diagnostic without exposing OpenSSL paths or key material."""
    from benchmark.store import Store, now

    row = authentication(identity, backend_id)
    reason = "签名接口返回失败" if any(name in str(error) for name in ("oqs_sig_sign", "ASN1_item_sign_ctx")) else "证书操作超时" if isinstance(error, subprocess.TimeoutExpired) else "证书操作失败"
    Store().write_json(
        _directory(backend_id) / (identity + ".failure.json"),
        {"schema": "reference-certificate-failure-1", "backend_id": backend_id, "module_sha256": row.get("module_sha256"), "stage": stage, "reason": reason, "recorded_at": now()},
    )
    return ContractError("PROFILE_UNVERIFIED", f"{row['family']}：TLS 证书准备在“{stage}”阶段失败（{reason}）；算法适配选项保留，本次实验无法进行 TLS 握手")


def require_materials(identity: str, backend_id: str = reference.BACKEND_ID) -> None:
    """A registered adapter need not have succeeded in issuing a TLS certificate."""
    from benchmark.store import Store

    row = authentication(identity, backend_id)
    cert, key = paths(identity, backend_id)
    if all(path.exists() for path in (cert, key, ca_file(identity, backend_id))):
        return
    failure = None
    try:
        record = Store().read_json(_directory(backend_id) / (identity + ".failure.json"))
        if record.get("schema") == "reference-certificate-failure-1" and record.get("backend_id", reference.BACKEND_ID) == backend_id and record.get("module_sha256") == row.get("module_sha256"):
            failure = record
    except (OSError, ValueError, ContractError):
        pass
    if failure:
        reason = f"最近一次证书准备在“{failure['stage']}”阶段失败（{failure['reason']}）"
    else:
        reason = "所选签名的 TLS 证书尚未准备成功"
    raise ContractError("PROFILE_UNVERIFIED", f"{row['family']}：{reason}；算法适配选项保留，本次实验无法进行 TLS 握手")


@once_per_inspection
def certificate_metadata(identity: str, backend_id: str = reference.BACKEND_ID) -> dict:
    require_materials(identity, backend_id)
    row = authentication(identity, backend_id)
    cert, key = paths(identity, backend_id)
    ca = ca_file(identity, backend_id)
    directory = _directory(backend_id)
    for path in (cert, key, ca):
        base._private_file(path, boundary=directory)
    execute = partial(command, backend_id=backend_id, certificate_row=row)
    execute("verify", "-CAfile", str(ca), "-purpose", "sslserver", "-verify_hostname", "localhost", str(cert))
    execute("x509", "-in", str(cert), "-checkend", "86400", "-noout")
    if execute("pkey", "-in", str(key), "-pubout") != execute("x509", "-in", str(cert), "-pubkey", "-noout"):
        raise ContractError("PROFILE_UNVERIFIED", "Reference certificate/key mismatch")
    details = execute("x509", "-in", str(cert), "-noout", "-text").decode()
    ca_details = execute("x509", "-in", str(ca), "-noout", "-text").decode()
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
def prepare(authentication_ids: list[str] | None = None, *, backend_id: str = reference.BACKEND_ID, validate_existing: bool = True, include_experimental: bool = True) -> dict:
    """Create missing materials; startup defers existing certificate checks to the selected experiment."""
    from benchmark.store import Store

    from .reference_bindings import bindings

    store = Store()
    directory = _directory(backend_id)
    store.directory(directory)
    selected = sorted({row["tls_authentication_id"] for row in bindings(backend_id)})
    if not include_experimental:
        selected = [identity for identity in selected if authentication(identity, backend_id).get("validation_status") != "experimental"]
    if authentication_ids is not None:
        if not set(authentication_ids) <= set(selected):
            raise ContractError("PROFILE_UNVERIFIED", "Unknown Reference authentication selection")
        selected = sorted(set(authentication_ids))
    created = set()
    for identity in selected:
        cert, key = paths(identity, backend_id)
        ca = ca_file(identity, backend_id)
        ca_key = directory / (identity + ".ca.key.pem")
        targets = (cert, key, ca, ca_key)
        if all(path.exists() for path in targets):
            for path in targets:
                base._private_file(path, boundary=directory)
            continue
        if any(path.exists() for path in targets):
            raise ContractError("PROFILE_UNVERIFIED", "Incomplete Reference certificate set; preserving files")
        row = authentication(identity, backend_id)

        def issue(operation: str, *args: str) -> bytes:
            try:
                return command(*args, backend_id=backend_id, certificate_row=row)
            except (ContractError, subprocess.TimeoutExpired) as error:
                raise _preparation_failure(identity, operation, error, backend_id) from error

        stage = Path(tempfile.mkdtemp(prefix=".prepare-", dir=directory))
        store.write(stage / "server.ext", EXTENSIONS.encode())
        staged = [stage / path.name for path in targets]
        leaf, leaf_key, root, root_key = staged
        key_type = row.get("openssl_name", row["tls_name"])
        if backend_id == openhitls.BACKEND_ID:
            from native.tls_hitls.issuer import for_signature

            key_type = for_signature(row)[1]
        key_args = ["genpkey", "-algorithm", key_type]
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
    ready_updated = False
    for identity in selected:
        if not validate_existing and identity not in created:
            result[identity] = {"status": "prepared"}
            continue
        try:
            result[identity] = certificate_metadata(identity) if backend_id == reference.BACKEND_ID else certificate_metadata(identity, backend_id)
        except (ContractError, subprocess.TimeoutExpired) as error:
            raise _preparation_failure(identity, "证书链与密钥验证", error, backend_id) from error
        row = authentication(identity, backend_id)
        if row.get("validation_status") == "experimental":
            cert, key = paths(identity, backend_id)
            files = (cert, key, ca_file(identity, backend_id))
            record = {
                "schema": "iccs-certificate-ready-1",
                "backend_id": backend_id,
                "module_sha256": row.get("module_sha256"),
                "artifacts": {path.name: _material_hash(path, directory) for path in files},
            }
            store.write_json(directory / (identity + ".ready.json"), record)
            ready_updated = True
    if created or ready_updated:
        invalidate()
    return result


if __name__ == "__main__":
    import json

    print(json.dumps(prepare()))
