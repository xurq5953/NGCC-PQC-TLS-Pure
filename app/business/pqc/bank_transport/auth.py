"""Socket-source and constant-time credentials before framework logging."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from profiles.tls.gateway import credential_files, resolve_profile
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from .storage import read_private

_SEAL = object()
_GROUPS = {"0x001D": "X25519", "0x11EC": "X25519MLKEM768", "X25519": "X25519", "X25519MLKEM768": "X25519MLKEM768"}


@dataclass(frozen=True, init=False)
class TrustedGateway:
    metadata: Mapping[str, object]

    def __init__(self, metadata: Mapping[str, object], *, seal: object = None):
        if seal is not _SEAL:
            raise ContractError("UNAUTHORIZED", "Gateway context requires source and credential validation")
        object.__setattr__(self, "metadata", MappingProxyType(dict(metadata)))

    def context(self, request_id: str) -> dict[str, object]:
        value = dict(self.metadata, request_id=request_id)
        validate("gateway_context", value)
        return value


def authenticate_scope(scope) -> TrustedGateway:
    if scope.get("client", ("",))[0] != "127.0.0.1":
        raise ContractError("UNAUTHORIZED", "Bank requests require the private gateway socket source")
    headers = {}
    for key, value in scope.get("headers", ()):
        key = key.lower()
        if key in headers:
            raise ContractError("UNAUTHORIZED", "Duplicate bank headers are forbidden")
        headers[key] = value
    client_file, internal_file = credential_files()
    client = read_private(client_file, 1024).strip()
    if not client.startswith(b"Authorization: Bearer "):
        raise ContractError("UNAUTHORIZED", "Experiment credentials are unavailable")
    expected_auth = client.split(b": ", 1)[1]
    token = read_private(internal_file, 1024).strip()
    if not (hmac.compare_digest(headers.get(b"authorization", b""), expected_auth) and hmac.compare_digest(headers.get(b"x-pqfin-internal-token", b""), token)):
        raise ContractError("UNAUTHORIZED", "Bank credentials are invalid")
    try:

        def text(name):
            key = ("x-pqfin-" + name).encode("ascii")
            if key not in headers:
                from app.utils import radar_log

                radar_log("PQC trusted gateway metadata missing", level="WARNING", data={"header": name})
                raise ContractError("PROFILE_UNVERIFIED", "Gateway metadata is incomplete", "x-pqfin-" + name)
            return headers[key].decode("ascii", errors="strict")

        profile_id = text("tls-profile")
        profile = resolve_profile(profile_id)
        group = _GROUPS.get(text("tls-group"))
        # Explicit scalar mapping from the frozen OpenSSL registry, never a
        # supported-group list or inferred cipher property.
        if group != profile["expected_group"]:
            raise ContractError("PROFILE_MISMATCH", "Gateway negotiated group differs from the registered profile")
        reused, early = text("session-reused"), text("early-data")
        if reused != "." or early not in ("", "0") or text("connection-requests") != "1":
            raise ContractError("PROFILE_MISMATCH", "The packet requires a fresh connection without early data")
        metadata = dict(
            nginx_request_id=text("request-id"),
            tls_profile_id=profile_id,
            tls_version=text("tls-version"),
            actual_group=group,
            cipher=text("tls-cipher"),
            connection_id=text("connection-id"),
            connection_requests=1,
            session_reused=False,
            early_data=False,
            gateway_auth_ref="p05-local-gateway-credential-v1",
        )
        # The UUID is taken from the authenticated parsed packet later.
        validate("gateway_context", dict(metadata, request_id="00000000-0000-4000-8000-000000000000"))
        return TrustedGateway(metadata, seal=_SEAL)
    except (KeyError, UnicodeError, ValueError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError("PROFILE_UNVERIFIED", "Gateway metadata is incomplete or invalid") from exc
