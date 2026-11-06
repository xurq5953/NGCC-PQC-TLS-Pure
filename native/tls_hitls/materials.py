"""Issue interoperable X.509 fixtures with the project's Reference CA tooling."""

from pathlib import Path

from native.ngcc import registry
from native.nist import catalog
from native.tls_reference import handshake

from . import issuer


def certificate_materials(signature: dict, folder: Path) -> tuple[Path, Path, Path]:
    """The issuer uses the common certificate OID, independent of the peer's TLS name."""
    identity = signature.get("source_id") or signature["id"]
    source = next(row for row in (*catalog.algorithms(), *registry.algorithms()) if row["id"] == identity and row["kind"] == "signature")
    cli, name = issuer.for_signature(source)
    return handshake.certificate({**source, "openssl_name": name}, folder, backend=cli)
