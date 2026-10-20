"""Run one registered packet through the frozen OQS curl TLS gateway.

This module deliberately has no public URL, curl argv, or header parameter.
Every request uses the P01-locked curl binary and CA, a fresh curl process,
and a private per-call directory under the Linux project runtime.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, NoReturn
from urllib.parse import urlsplit

from native.core.process_control import stop_group, wait_process
from profiles.tls import gateway
from tools.contracts.canonical_encoding import decode_payload, encode_record, load_json
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

_PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
_MAX_PACKET_BYTES = 16 * 1024 * 1024
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_MAX_HEADERS_BYTES = 1024 * 1024
_MAX_STDERR_BYTES = 64 * 1024
_MAX_EVIDENCE_BYTES = 64 * 1024
_CURL_TIMEOUT_S = 120
# Keep a bounded exit margin in the frozen libcurl's RAW timer domain.
# The network transfer deadline itself remains exactly 120s.
_PROCESS_TIMEOUT_S = _CURL_TIMEOUT_S + 5
_CIPHER = "TLS_AES_128_GCM_SHA256"


def _curl_deadline_clock() -> float:
    """Match curlx_now in the verified Linux libcurl; never switch domains."""
    try:
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    except AttributeError as exc:
        raise RuntimeError("The frozen curl deadline clock is unavailable") from exc


_GROUPS = {
    "tls-classical-v1": "X25519",
    "tls-hybrid-v1": "X25519MLKEM768",
}
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_NGINX_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
_HEADER_NAME_RE = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_STAT_FIELDS = (
    "http_code",
    "http_version",
    "time_connect",
    "time_appconnect",
    "time_starttransfer",
    "time_total",
    "size_upload",
    "size_download",
    "num_connects",
)
_WRITE_OUT = (
    '{"http_code":"%{http_code}","http_version":"%{http_version}",'
    '"time_connect":"%{time_connect}","time_appconnect":"%{time_appconnect}",'
    '"time_starttransfer":"%{time_starttransfer}","time_total":"%{time_total}",'
    '"size_upload":"%{size_upload}","size_download":"%{size_download}",'
    '"num_connects":"%{num_connects}"}\n'
)
_RESPONSE_ID_HEADER = "x-pqfin-request-id"
_FORBIDDEN_RESPONSE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "set-cookie",
    "x-pqfin-internal-token",
}
_CURL_PRE_SEND_EXIT_CODES = {2, 3, 5, 6, 7, 35, 51, 58, 60, 77, 82, 83, 90, 91}
_SAFE_MESSAGES = {
    "TLS_CERTIFICATE_ERROR": "The registered TLS certificate could not be verified.",
    "TLS_HANDSHAKE_FAILED": "The registered TLS handshake did not complete.",
    "TLS_TRANSPORT_ERROR": "The registered TLS transport did not complete.",
    "PROFILE_MISMATCH": "The negotiated TLS evidence does not match the registered profile.",
    "PROFILE_UNVERIFIED": "Trusted TLS profile evidence is incomplete.",
    "RESULT_INCOMPLETE": "The bank response is incomplete or inconsistent with the request.",
    "HTTP_ERROR": "The bank endpoint returned an unexpected HTTP status.",
    "KEY_REF_INVALID": "The packet input or private runtime file is invalid.",
    "SCHEMA_INVALID": "The packet or registered RunContext is invalid.",
    "RUN_CONTEXT_MISMATCH": "The packet does not match its registered RunContext.",
}


@dataclass(frozen=True, slots=True)
class PacketCall:
    """Immutable transport observation; it never represents business acceptance."""

    outcome: Literal["CONFIRMED", "TRANSPORT_FAILED", "UNKNOWN"]
    curl_exit_code: int | None
    http_status: int | None
    verification_result: dict[str, Any] | None
    error: dict[str, Any] | None
    evidence_refs: tuple[dict[str, Any], ...]
    tls_phase_observed_ms: float | None
    timings: dict[str, Any]
    request_bytes: int | None
    response_bytes: int | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "verification_result", _freeze(self.verification_result))
        object.__setattr__(self, "error", _freeze(self.error))
        object.__setattr__(self, "evidence_refs", tuple(_freeze(item) for item in self.evidence_refs))
        object.__setattr__(self, "timings", _freeze(self.timings))


class _TransportParseError(ValueError):
    """Malformed local curl output or untrusted response data."""


class _AccessEventContractError(ContractError):
    """Contract failure that retains the trusted access event for evidence."""

    trusted_access_event: dict[str, Any]

    def __init__(self, code: str, message: str, event: dict[str, Any]) -> None:
        super().__init__(code, message)
        self.trusted_access_event = event


class _FrozenDict(dict[str, Any]):
    """A JSON-compatible dict whose contents cannot be changed after creation."""

    def _immutable(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        raise TypeError("PacketCall values are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable

    def popitem(self) -> NoReturn:
        self._immutable()

    def setdefault(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenDict._immutable(self, *_args, **_kwargs)

    def update(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenDict._immutable(self, *_args, **_kwargs)

    def __ior__(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenDict._immutable(self, *_args, **_kwargs)


class _FrozenList(list[Any]):
    """A JSON-compatible list that preserves the P02 array type."""

    def _immutable(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        raise TypeError("PacketCall values are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    append = _immutable
    clear = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    reverse = _immutable

    def __iadd__(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenList._immutable(self, *_args, **_kwargs)

    def __imul__(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenList._immutable(self, *_args, **_kwargs)

    def sort(self: object, *_args: Any, **_kwargs: Any) -> NoReturn:
        _FrozenList._immutable(self, *_args, **_kwargs)


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _FrozenDict({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return _FrozenList(_freeze(item) for item in value)
    return value


def _call(
    outcome: Literal["CONFIRMED", "TRANSPORT_FAILED", "UNKNOWN"],
    *,
    curl_exit_code: int | None = None,
    http_status: int | None = None,
    result: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    evidence_refs: tuple[dict[str, Any], ...] = (),
    tls_phase_observed_ms: float | None = None,
    timings: dict[str, Any] | None = None,
    request_bytes: int | None = None,
    response_bytes: int | None = None,
) -> PacketCall:
    return PacketCall(
        outcome=outcome,
        curl_exit_code=curl_exit_code,
        http_status=http_status,
        verification_result=result,
        error=error,
        evidence_refs=evidence_refs,
        tls_phase_observed_ms=tls_phase_observed_ms,
        timings=timings or _empty_timings(),
        request_bytes=request_bytes,
        response_bytes=response_bytes,
    )


def _empty_timings(reason: str = "curl did not provide a complete write-out record") -> dict[str, Any]:
    return {
        "curl": {},
        "missing_reasons": {
            "time_connect": reason,
            "time_appconnect": reason,
            "time_starttransfer": reason,
            "time_total": reason,
            "size_upload": reason,
            "size_download": reason,
            "num_connects": reason,
            "http_version": reason,
        },
    }


def _make_error(code: str, message: str | None = None, field: str | None = None) -> dict[str, Any]:
    public = {
        "error_code": code,
        "message": message or _SAFE_MESSAGES.get(code, "The packet transport could not confirm a complete result."),
        "field": field,
    }
    validate("error", public)
    return public


def _contract_error(error: ContractError) -> dict[str, Any]:
    return _make_error(error.code, _SAFE_MESSAGES.get(error.code, "The packet was rejected by the frozen contract."))


def _load_frozen_json(path: Path) -> dict[str, Any]:
    value = load_json(path.read_bytes())
    if not isinstance(value, dict):
        raise ContractError("SCHEMA_INVALID", "Frozen P01 metadata must be a JSON object")
    return value


def _runtime_root() -> Path:
    if os.name != "posix":
        raise ContractError("PROFILE_UNVERIFIED", "P05 transport requires its frozen Linux runtime")
    root = gateway.RUNTIME
    if not root.is_absolute() or root.is_symlink():
        raise ContractError("KEY_REF_INVALID", "P05 runtime root is not a canonical private directory")
    try:
        root_info = root.stat(follow_symlinks=False)
        resolved_root = root.resolve(strict=True)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "P05 runtime root is unavailable") from error
    if resolved_root != root or not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "P05 runtime root must be owned mode 0700")

    project_root = gateway.ROOT
    lock = _load_frozen_json(project_root / ".plan/environment.lock.json")
    binding = _load_frozen_json(project_root / ".plan/repo_binding.local.json")
    project = _load_frozen_json(project_root / ".plan/project.json")
    data_root = Path(lock.get("runtime_data_root", ""))
    expected_data_root = Path.home() / ".local/state/ngcc-pqfin" / _PROJECT_ID
    if (
        lock.get("status") != "FROZEN"
        or lock.get("runtime_kind") != "wsl"
        or lock.get("project_id") != _PROJECT_ID
        or project.get("project_id") != _PROJECT_ID
        or binding.get("runtime_repo_root") != str(project_root)
        or lock.get("runtime_repo_root") != str(project_root)
        or data_root != expected_data_root
        or root != data_root / "tls-payments"
    ):
        raise ContractError("PROFILE_UNVERIFIED", "P05 runtime does not match the frozen P01 project binding")
    try:
        data_info = data_root.stat(follow_symlinks=False)
        if data_root.is_symlink() or data_root.resolve(strict=True) != data_root:
            raise OSError("runtime data root is symlinked")
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "P05 private project runtime is unavailable") from error
    if not stat.S_ISDIR(data_info.st_mode) or data_info.st_uid != os.getuid() or stat.S_IMODE(data_info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "P05 private project runtime must be owned mode 0700")
    return root


def _check_private_file(path: Path, *, boundary: Path, max_bytes: int) -> os.stat_result:
    if path.is_symlink() or not path.is_absolute():
        raise ContractError("KEY_REF_INVALID", "Private transport file is not a canonical regular file")
    try:
        if path.resolve(strict=True) != path or not path.is_relative_to(boundary):
            raise ContractError("KEY_REF_INVALID", "Private transport file is outside the project runtime")
        info = path.stat(follow_symlinks=False)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Private transport file is unavailable") from error
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        raise ContractError("KEY_REF_INVALID", "Private transport file has invalid ownership, mode, links, or size")
    if info.st_size > max_bytes:
        raise ContractError("LIMIT_EXCEEDED", "Private transport file exceeds its frozen byte bound")
    return info


def _read_payload_file(payload_file: Path, runtime: Path) -> tuple[bytes, int]:
    if not isinstance(payload_file, Path):
        raise ContractError("KEY_REF_INVALID", "payload_file must be a controlled Path")
    info = _check_private_file(payload_file, boundary=runtime, max_bytes=_MAX_PACKET_BYTES)
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(payload_file, flags)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Private packet payload cannot be opened safely") from error
    with os.fdopen(descriptor, "rb") as source:
        opened = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid != os.getuid()
            or stat.S_IMODE(opened.st_mode) != 0o600
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)
            or opened.st_size > _MAX_PACKET_BYTES
        ):
            raise ContractError("KEY_REF_INVALID", "Packet payload changed while it was being opened")
        raw = source.read(_MAX_PACKET_BYTES + 1)
    if len(raw) != opened.st_size or len(raw) > _MAX_PACKET_BYTES:
        raise ContractError("LIMIT_EXCEEDED", "Packet payload exceeds the actual 16 MiB P02 bound")
    return raw, len(raw)


def _plain_mapping(value: Any, active: set[int] | None = None) -> Any:
    if active is None:
        active = set()
    if isinstance(value, (Mapping, list)):
        identity = id(value)
        if identity in active:
            raise ContractError("SCHEMA_INVALID", "registered RunContext contains a cycle")
        active.add(identity)
        try:
            if isinstance(value, Mapping):
                return {key: _plain_mapping(item, active) for key, item in value.items()}
            return [_plain_mapping(item, active) for item in value]
        finally:
            active.remove(identity)
    return value


def _validate_packet_context(
    raw_packet: bytes,
    registered_run_context: Mapping[str, Any],
    profile_id: str,
    *,
    fixed_demo_fault: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    if not isinstance(registered_run_context, Mapping):
        raise ContractError("SCHEMA_INVALID", "registered_run_context must be a registered mapping")
    context = _plain_mapping(registered_run_context)
    validate("run_context", context)
    packet = load_json(raw_packet)
    validate("payment_packet", packet)
    if context["tls_profile_id"] != profile_id:
        raise ContractError("PROFILE_MISMATCH", "Registered RunContext uses a different TLS profile")
    if packet["run_id"] != context["run_id"]:
        raise ContractError("RUN_CONTEXT_MISMATCH", "Packet Run ID does not match the registered RunContext")

    if fixed_demo_fault and os.environ.get("DEMO_MODE") != "true":
        raise ContractError("UNAUTHORIZED", "Fixed demonstration requires DEMO_MODE")
    allowed_records = {item["payment_id"]: item["record_digest"] for item in context["allowed_records"]}
    payload_digests: dict[str, str] = {}
    for index, item in enumerate(packet["records"]):
        payload = base64.b64decode(item["payload_b64"], validate=True)
        signed_context, payment = decode_payload(payload)
        expected_context = {
            "run_id": context["run_id"],
            "dataset_id": context["dataset_id"],
            "dataset_digest": context["dataset_digest"],
            "algorithm_id": context["algorithm_id"],
            "parameter_set_id": context["parameter_set_id"],
            "key_id": context["key_id"],
            "tls_profile_id": context["tls_profile_id"],
        }
        if signed_context != expected_context or payment["payer_id"] != context["payer_id"]:
            raise ContractError(
                "RUN_CONTEXT_MISMATCH",
                "Signed packet identity does not match the registered RunContext",
                f"records[{index}].payload_b64",
            )
        payment_digest = hashlib.sha256(encode_record(payment)).hexdigest()
        if allowed_records.get(payment["payment_id"]) != payment_digest:
            # Only the exact S07 stimulus is permitted: first workload item,
            # first packet position, +1 fen and every other byte unchanged.
            original = dict(payment, amount_fen=payment["amount_fen"] - 1)
            permitted = (
                fixed_demo_fault
                and index == 0
                and payment["payment_id"] == context["allowed_records"][0]["payment_id"]
                and original["amount_fen"] >= 1
                and hashlib.sha256(encode_record(original)).hexdigest() == allowed_records.get(payment["payment_id"])
            )
            if not permitted:
                raise ContractError(
                    "CONTENT_CONFLICT",
                    "Signed payment does not match the registered frozen dataset",
                    f"records[{index}].payment_id",
                )
        payload_digests[payment["payment_id"]] = hashlib.sha256(payload).hexdigest()
    return packet, context, payload_digests


def _check_profile(profile_id: str) -> tuple[dict[str, Any], str, Path, Path, Path, dict[str, Any]]:
    if profile_id not in _GROUPS:
        raise ContractError("PROFILE_UNVERIFIED", "TLS profile is not registered for P05 transport")
    try:
        profile = gateway.resolve_profile(profile_id)
    except (OSError, RuntimeError, ValueError) as error:
        raise ContractError("PROFILE_UNVERIFIED", "Frozen TLS profile registry is unavailable") from error
    expected_group = _GROUPS[profile_id]
    if (
        profile.get("id") != profile_id
        or profile.get("expected_group") != expected_group
        or profile.get("tls_version") != "1.3"
        or profile.get("http_version") != "1.1"
        or profile.get("cipher_policy") != _CIPHER
        or profile.get("server_name") != "localhost"
        or profile.get("verify_peer") is not True
        or profile.get("verify_hostname") is not True
        or profile.get("early_data") is not False
        or profile.get("session_resumption") is not False
        or profile.get("connection_policy") != "fresh_per_packet"
    ):
        raise ContractError("PROFILE_UNVERIFIED", "Registered TLS profile does not match the frozen transport policy")

    root = gateway.ROOT
    lock = _load_frozen_json(root / ".plan/environment.lock.json")
    binary_path = Path(lock.get("native_build", {}).get("curl", {}).get("path", ""))
    expected_binary = root / ".runtime/crypto/install/bin/curl"
    if binary_path != expected_binary:
        raise ContractError("PROFILE_UNVERIFIED", "P01 locked OQS curl path differs from the frozen project binary")
    if Path(lock.get("native_build", {}).get("install_prefix", "")) != expected_binary.parent.parent:
        raise ContractError("PROFILE_UNVERIFIED", "P01 locked OQS curl install prefix is inconsistent")
    expected_hash = lock.get("native_artifact_sha256", {}).get(str(binary_path))
    try:
        binary_info = binary_path.stat(follow_symlinks=False)
        if binary_path.is_symlink() or not stat.S_ISREG(binary_info.st_mode) or not os.access(binary_path, os.X_OK):
            raise OSError("locked curl is not a regular executable")
        if not isinstance(expected_hash, str) or hashlib.sha256(binary_path.read_bytes()).hexdigest() != expected_hash:
            raise OSError("locked curl digest does not match P01")
    except OSError as error:
        raise ContractError("PROFILE_UNVERIFIED", "P01 locked OQS curl executable is unavailable or changed") from error

    config_path = expected_binary.parent.parent / "ssl/oqs-provider.cnf"
    expected_config_hash = lock.get("native_artifact_sha256", {}).get(str(config_path))
    try:
        config_info = config_path.stat(follow_symlinks=False)
        if (
            config_path.is_symlink()
            or not stat.S_ISREG(config_info.st_mode)
            or not isinstance(expected_config_hash, str)
            or hashlib.sha256(config_path.read_bytes()).hexdigest() != expected_config_hash
        ):
            raise OSError("locked OpenSSL provider configuration is invalid")
    except OSError as error:
        raise ContractError("PROFILE_UNVERIFIED", "P01 OQS provider configuration is unavailable or changed") from error

    try:
        endpoint = gateway.endpoint_url(profile_id, "verify-packet")
        client_headers, _gateway_token_file = gateway.credential_files()
        ca_file = gateway.ca_certificate_file()
        certificate = gateway.certificate_metadata()
    except (OSError, RuntimeError, ValueError) as error:
        raise ContractError("PROFILE_UNVERIFIED", "Frozen TLS gateway credentials or public certificate facts are unavailable") from error
    if endpoint != f"https://localhost:{20443 if profile_id == 'tls-classical-v1' else 21443}/api/pqc/v1/bank/verify-packet":
        raise ContractError("PROFILE_UNVERIFIED", "Registered gateway endpoint differs from the frozen local endpoint")
    if (
        certificate.get("server_name") != "localhost"
        or certificate.get("public_key_type") != profile["expected_cert_public_key_type"]
        or certificate.get("same_chain_for_both_profiles") is not True
        or certificate.get("handshake_certificate_verify_algorithm") is not None
        or certificate.get("handshake_certificate_verify_reason") != "not measured"
        or not isinstance(certificate.get("server_certificate_der_sha256"), str)
        or not _SHA256_RE.fullmatch(certificate["server_certificate_der_sha256"])
        or not isinstance(certificate.get("ca_certificate_der_sha256"), str)
        or not _SHA256_RE.fullmatch(certificate["ca_certificate_der_sha256"])
    ):
        raise ContractError("PROFILE_UNVERIFIED", "Frozen P01 public certificate metadata is incomplete")
    _check_private_file(client_headers, boundary=gateway.RUNTIME, max_bytes=1024)
    _check_private_file(ca_file, boundary=gateway.RUNTIME.parent / "tls-base", max_bytes=1024 * 1024)
    return profile, endpoint, binary_path, client_headers, ca_file, certificate


def _safe_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for key in tuple(environment):
        lowered = key.lower()
        if (
            lowered in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
            or lowered.startswith("curl_")
            or lowered.startswith("sslkeylogfile")
            or lowered in {"ssl_cert_file", "ssl_cert_dir", "curl_ca_bundle"}
            or key.startswith("LD_")
            or key in {"DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH"}
            or key.startswith("OPENSSL_")
        ):
            environment.pop(key, None)
    prefix = gateway.ROOT / ".runtime/crypto/install"
    environment["OPENSSL_CONF"] = str(prefix / "ssl/oqs-provider.cnf")
    environment["OPENSSL_MODULES"] = str(prefix / "lib/ossl-modules")
    return environment


def _ensure_private_directory(path: Path, boundary: Path) -> None:
    if path.is_symlink() or not path.is_absolute() or not path.is_relative_to(boundary):
        raise ContractError("KEY_REF_INVALID", "Transport output directory is outside the private runtime")
    try:
        path.resolve(strict=True)
    except FileNotFoundError:
        parent = path.parent
        _ensure_private_directory(parent, boundary)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    try:
        info = path.stat(follow_symlinks=False)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Private transport output directory is unavailable") from error
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700 or path.resolve(strict=True) != path:
        raise ContractError("KEY_REF_INVALID", "Private transport output directory must be owned mode 0700")


def _new_call_dir(runtime: Path) -> Path:
    parent = runtime / "transport" / "calls"
    _ensure_private_directory(parent, runtime)
    for _ in range(5):
        path = parent / uuid.uuid4().hex
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            continue
        info = path.stat(follow_symlinks=False)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700 or not stat.S_ISDIR(info.st_mode):
            raise ContractError("KEY_REF_INVALID", "New transport output directory is not private")
        return path
    raise ContractError("KEY_REF_INVALID", "Could not allocate a private transport output directory")


def _create_private_output(path: Path, boundary: Path, *, contents: bytes | None = None) -> None:
    if path.is_symlink() or not path.is_relative_to(boundary):
        raise ContractError("KEY_REF_INVALID", "Refusing an unsafe curl output path")
    if contents is not None and (not isinstance(contents, bytes) or len(contents) > _MAX_PACKET_BYTES):
        raise ContractError("LIMIT_EXCEEDED", "Private output exceeds the actual 16 MiB P02 bound")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Could not create a private curl output file") from error
    try:
        os.fchmod(descriptor, 0o600)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise ContractError("KEY_REF_INVALID", "New private curl output has an invalid identity")
        remaining = memoryview(contents) if contents is not None else memoryview(b"")
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("Could not write the complete private output")
            remaining = remaining[written:]
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Could not write a private curl output file") from error
    finally:
        os.close(descriptor)


def _open_private_output(path: Path, boundary: Path):
    _check_private_file(path, boundary=boundary, max_bytes=_MAX_PACKET_BYTES)
    flags = os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Could not open a private curl output file") from error
    info = os.fstat(descriptor)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
        os.close(descriptor)
        raise ContractError("KEY_REF_INVALID", "Curl output file changed during open")
    return os.fdopen(descriptor, "wb", buffering=0)


def _read_private_output(path: Path, boundary: Path, maximum: int) -> bytes:
    info = _check_private_file(path, boundary=boundary, max_bytes=maximum)
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise ContractError("KEY_REF_INVALID", "Curl output file cannot be read safely") from error
    with os.fdopen(descriptor, "rb") as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise ContractError("KEY_REF_INVALID", "Curl output file changed while being read")
        value = source.read(maximum + 1)
    if len(value) > maximum or len(value) != opened.st_size:
        raise ContractError("RESULT_INCOMPLETE", "Curl output exceeded its bounded private file")
    return value


def _write_request_snapshot(raw_packet: bytes, call_dir: Path) -> Path:
    if not isinstance(raw_packet, bytes):
        raise ContractError("KEY_REF_INVALID", "Validated packet snapshot must be raw bytes")
    if len(raw_packet) > _MAX_PACKET_BYTES:
        raise ContractError("LIMIT_EXCEEDED", "Packet snapshot exceeds the actual 16 MiB P02 bound")

    snapshot = call_dir / "request.snapshot"
    _create_private_output(snapshot, call_dir, contents=raw_packet)

    info = _check_private_file(snapshot, boundary=call_dir, max_bytes=_MAX_PACKET_BYTES)
    if info.st_size != len(raw_packet):
        raise ContractError("KEY_REF_INVALID", "Validated packet snapshot is incomplete")
    return snapshot


def _cleanup_call_dir(path: Path, runtime: Path) -> None:
    if path.is_symlink() or not path.is_relative_to(runtime):
        return
    try:
        directory = path.stat(follow_symlinks=False)
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700:
            return
        for name in ("body.bin", "response.headers", "curl.stats", "curl.stderr", "request.snapshot"):
            child = path / name
            if not child.exists() and not child.is_symlink():
                continue
            try:
                info = child.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600:
                    child.unlink()
            except OSError:
                continue
        path.rmdir()
    except OSError:
        return


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _TransportParseError("duplicate object member")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> None:
    raise _TransportParseError("non-finite JSON constant")


def parse_curl_stats(raw: bytes) -> dict[str, Any]:
    """Parse the fixed, bounded curl write-out record without accepting drift."""
    if not raw or len(raw) > 4096:
        raise _TransportParseError("curl write-out is empty or oversized")
    try:
        value = json.loads(
            raw.decode("ascii", errors="strict"),
            object_pairs_hook=_strict_object_pairs,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, json.JSONDecodeError, _TransportParseError) as error:
        raise _TransportParseError("curl write-out is not strict JSON") from error
    if not isinstance(value, dict) or set(value) != set(_STAT_FIELDS):
        raise _TransportParseError("curl write-out has an unexpected field set")
    if not isinstance(value["http_code"], str) or not re.fullmatch(r"[0-9]{3}", value["http_code"]):
        raise _TransportParseError("curl write-out HTTP status is malformed")
    version = value["http_version"]
    # Frozen curl reports "0" when TLS fails before an HTTP protocol exists.
    # Accept this spelling only with its no-response status, preserving the
    # strict HTTP/1.1 requirement for every actual HTTP response.
    if version == "0" and value["http_code"] == "000":
        version = ""
    if not isinstance(version, str) or version not in {"", "1.1"}:
        raise _TransportParseError("curl did not report the frozen HTTP/1.1 protocol")
    parsed: dict[str, Any] = {"http_code": value["http_code"], "http_version": version}
    for name in ("time_connect", "time_appconnect", "time_starttransfer", "time_total"):
        raw_number = value[name]
        if not isinstance(raw_number, str):
            raise _TransportParseError(f"curl {name} is not a string")
        try:
            number = float(raw_number)
        except ValueError as error:
            raise _TransportParseError(f"curl {name} is malformed") from error
        if not math.isfinite(number) or number < 0:
            raise _TransportParseError(f"curl {name} is outside the finite nonnegative range")
        parsed[name] = number
    for name in ("size_upload", "size_download", "num_connects"):
        raw_integer = value[name]
        if not isinstance(raw_integer, str) or not re.fullmatch(r"[0-9]+", raw_integer):
            raise _TransportParseError(f"curl {name} is malformed")
        parsed[name] = int(raw_integer)
    return parsed


def _timings(stats: dict[str, Any] | None, reason: str | None = None) -> dict[str, Any]:
    if stats is None:
        return _empty_timings(reason or "curl write-out was unavailable or invalid")
    return {
        "curl": {
            "http_code": stats["http_code"],
            "http_version": stats["http_version"] or None,
            "time_connect_s": stats["time_connect"],
            "time_appconnect_s": stats["time_appconnect"],
            "time_starttransfer_s": stats["time_starttransfer"],
            "time_total_s": stats["time_total"],
            "size_upload_bytes": stats["size_upload"],
            "size_download_bytes": stats["size_download"],
            "num_connects": stats["num_connects"],
        },
        "missing_reasons": {
            "http_version": (reason or "HTTP protocol was not negotiated") if not stats["http_version"] else None,
            "time_connect": None,
            "time_appconnect": None,
            "time_starttransfer": None,
            "time_total": None,
            "size_upload": None,
            "size_download": None,
            "num_connects": None,
        },
    }


def _parse_response_headers(raw: bytes) -> tuple[int, str, dict[str, str]]:
    if not raw or len(raw) > _MAX_HEADERS_BYTES or not raw.endswith(b"\r\n\r\n"):
        raise _TransportParseError("response headers are missing, incomplete, or oversized")
    blocks = raw[:-4].split(b"\r\n\r\n")
    final: tuple[int, dict[str, list[str]]] | None = None
    for block in blocks:
        lines = block.split(b"\r\n")
        if not lines or not lines[0].startswith(b"HTTP/1.1 "):
            raise _TransportParseError("response header block is not HTTP/1.1")
        status_match = re.fullmatch(rb"HTTP/1\.1 ([0-9]{3})(?: [\x20-\x7e]*)?", lines[0])
        if status_match is None:
            raise _TransportParseError("response HTTP status line is malformed")
        status = int(status_match.group(1))
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            if not line or line[:1] in {b" ", b"\t"} or b":" not in line:
                raise _TransportParseError("response contains a malformed or folded header")
            name, value = line.split(b":", 1)
            if not _HEADER_NAME_RE.fullmatch(name):
                raise _TransportParseError("response header name is malformed")
            try:
                key = name.decode("ascii").lower()
                text = value.decode("latin-1").strip(" \t")
            except UnicodeError as error:
                raise _TransportParseError("response header is not decodable") from error
            if any(ord(char) < 0x20 and char != "\t" for char in text) or "\x7f" in text:
                raise _TransportParseError("response header contains a control character")
            headers.setdefault(key, []).append(text)
        for forbidden in _FORBIDDEN_RESPONSE_HEADERS:
            if forbidden in headers:
                raise _TransportParseError("response exposed a credential-bearing header")
        if "content-length" in headers and len(headers["content-length"]) != 1:
            raise _TransportParseError("response has duplicate Content-Length headers")
        if "content-length" in headers and not re.fullmatch(r"[0-9]+", headers["content-length"][0]):
            raise _TransportParseError("response Content-Length is malformed")
        if "transfer-encoding" in headers and len(headers["transfer-encoding"]) != 1:
            raise _TransportParseError("response has multiple Transfer-Encoding headers")
        if "content-length" in headers and "transfer-encoding" in headers:
            raise _TransportParseError("response has conflicting body framing headers")
        if status >= 200:
            if final is not None:
                raise _TransportParseError("response contains multiple final status blocks")
            final = (status, headers)
        elif status == 101:
            raise _TransportParseError("HTTP protocol switching is forbidden")
    if final is None:
        raise _TransportParseError("response has no final HTTP status block")
    status, headers = final
    request_ids = headers.get(_RESPONSE_ID_HEADER, [])
    if len(request_ids) != 1 or not _NGINX_ID_RE.fullmatch(request_ids[0]):
        raise _TransportParseError("response lacks one trusted Nginx request ID")
    safe_headers = {name: values[0] for name, values in headers.items() if name in {_RESPONSE_ID_HEADER, "content-type", "content-length"} and len(values) == 1}
    return status, request_ids[0], safe_headers


def _validate_success_result(
    operation: str,
    value: Any,
    packet: dict[str, Any],
    payload_digests: dict[str, str],
) -> dict[str, Any]:
    if operation == "verify-packet":
        validate("verification_result", value)
        expected_items = {item["payment_id"] for item in packet["records"]}
        returned = value["items"]
        if (
            value["run_id"] != packet["run_id"]
            or value["packet_id"] != packet["packet_id"]
            or value["request_id"] != packet["request_id"]
            or len(returned) != len(expected_items)
            or {item["payment_id"] for item in returned} != expected_items
        ):
            raise _TransportParseError("verification result identity or item set differs from the submitted packet")
        for item in returned:
            if item["payload_digest"] != payload_digests[item["payment_id"]]:
                raise _TransportParseError("verification result payload digest differs from the submitted packet")
        return value

    validate("packet_result", value)
    expected_items = {item["payment_id"] for item in packet["records"]}
    returned = value["items"]
    if (
        value["run_id"] != packet["run_id"]
        or value["packet_id"] != packet["packet_id"]
        or value["request_id"] != packet["request_id"]
        or len(returned) != len(expected_items)
        or {item["payment_id"] for item in returned} != expected_items
    ):
        raise _TransportParseError("packet result identity or item set differs from the submitted packet")
    for item in returned:
        if item["payload_digest"] != payload_digests[item["payment_id"]]:
            raise _TransportParseError("packet result payload digest differs from the submitted packet")
    return value


def _parse_public_error(value: Any) -> dict[str, Any]:
    validate("error", value)
    code = value["error_code"]
    return _make_error(code, _SAFE_MESSAGES.get(code, "The bank endpoint rejected the packet."))


def _event_identity_status(event: Mapping[str, Any], packet: Mapping[str, Any]) -> str:
    expected = {
        "run_id": packet["run_id"],
        "packet_id": packet["packet_id"],
        "client_request_id": packet["request_id"],
    }
    observed = {field: event.get(field) for field in expected}
    if observed == expected:
        return "exact"
    if any(value not in {"", "-", expected[field]} for field, value in observed.items()):
        return "conflict"
    return "incomplete"


def _correlate_access_event(
    request_id: str,
    packet: dict[str, Any],
    profile_id: str,
    status: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    event = gateway.read_access_event(request_id)
    expected_group = _GROUPS[profile_id]
    if (
        event.get("nginx_request_id") != request_id
        or event.get("profile_id") != profile_id
        or event.get("protocol") != "TLSv1.3"
        or event.get("group") != expected_group
        or event.get("cipher") != _CIPHER
        or event.get("connection_requests") != "1"
        or event.get("session_reused") not in {".", ""}
        or event.get("early_data") not in {"0", "", "."}
        or event.get("status") != str(status)
    ):
        raise _AccessEventContractError(
            "PROFILE_MISMATCH",
            "Trusted Nginx TLS event does not match this packet and profile",
            event,
        )
    for field, expected in (
        ("run_id", packet["run_id"]),
        ("packet_id", packet["packet_id"]),
        ("client_request_id", packet["request_id"]),
    ):
        observed = event.get(field)
        if observed not in {"", "-", expected}:
            raise _AccessEventContractError(
                "RUN_CONTEXT_MISMATCH",
                "Trusted Nginx event identity differs from the submitted packet",
                event,
            )
        if 200 <= status < 300 and observed != expected:
            raise _AccessEventContractError(
                "RESULT_INCOMPLETE",
                "Successful TLS event lacks exact packet identity correlation",
                event,
            )
    if 200 <= status < 300 and event.get("upstream_status") != str(status):
        raise _AccessEventContractError(
            "RESULT_INCOMPLETE",
            "Successful TLS event lacks a matching upstream response",
            event,
        )
    if event.get("upstream_status") not in {"", "-", str(status)}:
        raise _AccessEventContractError(
            "RESULT_INCOMPLETE",
            "TLS access event upstream status differs from the response",
            event,
        )
    event_ref = {
        "kind": "nginx_access_event",
        "nginx_request_id": request_id,
        "line_sha256": event["line_sha256"],
    }
    tls_evidence = {
        "kind": "tls_observation",
        "request_id": packet["request_id"],
        "nginx_request_id": request_id,
        "run_id": packet["run_id"],
        "packet_id": packet["packet_id"],
        "client_request_id": packet["request_id"],
        "profile_id": profile_id,
        "server_connection_id": event["connection_id"],
        "protocol": event["protocol"],
        "actual_group": event["group"],
        "cipher": event["cipher"],
        "connection_policy": "fresh_per_packet",
        "connection_requests": 1,
        "session_reused": False,
        "early_data": False,
        "packet_identity_correlation": _event_identity_status(event, packet),
        "client_peer_verified": True,
        "client_hostname_verified": True,
        "gateway_event_sha256": event["line_sha256"],
    }
    return event, {"event_ref": event_ref, "tls_evidence": tls_evidence}


def _may_have_been_sent(stats: dict[str, Any] | None, header_bytes: bytes) -> bool:
    if stats is not None:
        if stats["http_code"] != "000" or stats["size_upload"] > 0 or stats["time_appconnect"] > 0:
            return True
    return b"HTTP/1.1 " in header_bytes


def _failure_outcome(
    *,
    curl_started: bool,
    exit_code: int | None,
    timed_out: bool,
    stats: dict[str, Any] | None,
    header_bytes: bytes,
) -> Literal["TRANSPORT_FAILED", "UNKNOWN"]:
    if timed_out or _may_have_been_sent(stats, header_bytes):
        return "UNKNOWN"
    if not curl_started or exit_code in _CURL_PRE_SEND_EXIT_CODES:
        return "TRANSPORT_FAILED"
    if exit_code == 28 and stats is not None and stats["http_code"] == "000" and stats["time_appconnect"] == 0 and stats["size_upload"] == 0 and not header_bytes:
        return "TRANSPORT_FAILED"
    return "UNKNOWN"


def _phase_ms(stats: dict[str, Any] | None, event: dict[str, Any] | None) -> float | None:
    if stats is None or event is None or stats["num_connects"] != 1 or stats["http_version"] != "1.1":
        return None
    connect = stats["time_connect"]
    appconnect = stats["time_appconnect"]
    if appconnect < connect or appconnect <= 0:
        return None
    return round((appconnect - connect) * 1000.0, 6)


def _ensure_evidence_directory(runtime: Path) -> Path:
    """Create or validate the private, runtime-owned evidence directory."""
    if runtime.is_symlink() or runtime.resolve(strict=True) != runtime:
        raise ContractError("KEY_REF_INVALID", "Evidence runtime is not canonical")
    runtime_info = runtime.stat(follow_symlinks=False)
    if not stat.S_ISDIR(runtime_info.st_mode) or runtime_info.st_uid != os.getuid() or stat.S_IMODE(runtime_info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "Evidence runtime must be owned mode 0700")
    directory = runtime / "evidence"
    try:
        os.mkdir(directory, 0o700)
    except FileExistsError:
        pass
    if directory.is_symlink() or directory.resolve(strict=True) != directory:
        raise ContractError("KEY_REF_INVALID", "Evidence directory is not canonical")
    info = directory.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ContractError("KEY_REF_INVALID", "Evidence directory must be owned mode 0700")
    return directory


def _persist_public_evidence(runtime: Path, record: dict[str, Any], controlled_name: str) -> dict[str, str]:
    """Atomically publish a bounded JSON evidence file without replacing prior evidence."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,100}\.json", controlled_name):
        raise ContractError("KEY_REF_INVALID", "Evidence name is not controlled")
    directory = _ensure_evidence_directory(runtime)
    encoded = (json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(encoded) > _MAX_EVIDENCE_BYTES:
        raise ContractError("LIMIT_EXCEEDED", "Persistent transport evidence exceeds its 64 KiB bound")
    digest = hashlib.sha256(encoded).hexdigest()
    target = directory / controlled_name
    temporary = directory / f".pending-{uuid.uuid4().hex}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", buffering=0) as output:
            descriptor = -1
            remaining = memoryview(encoded)
            while remaining:
                written = output.write(remaining)
                if written is None or written <= 0:
                    raise OSError("short write while persisting transport evidence")
                remaining = remaining[written:]
            os.fsync(output.fileno())
            info = os.fstat(output.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
                raise ContractError("KEY_REF_INVALID", "Evidence temporary file lost its private identity")
        # A hard-link publish is atomic and refuses to overwrite an earlier artifact.
        os.link(temporary, target, follow_symlinks=False)
        os.unlink(temporary)
        directory_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        published = target.stat(follow_symlinks=False)
        if not stat.S_ISREG(published.st_mode) or published.st_uid != os.getuid() or stat.S_IMODE(published.st_mode) != 0o600 or published.st_nlink != 1:
            raise ContractError("KEY_REF_INVALID", "Published evidence file lost its private identity")
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return {"controlled_name": controlled_name, "sha256": digest}


def _curl_argv(
    binary: Path,
    profile_id: str,
    url: str,
    ca_file: Path,
    client_headers: Path,
    payload_file: Path,
    output_dir: Path,
) -> list[str]:
    parsed = urlsplit(url)
    expected_port = 20443 if profile_id == "tls-classical-v1" else 21443
    if (
        parsed.scheme != "https"
        or parsed.hostname != "localhost"
        or parsed.path
        not in {
            "/api/pqc/v1/bank/verify-packet",
            "/api/pqc/v1/bank/packets",
        }
        or parsed.port != expected_port
    ):
        raise ContractError("PROFILE_UNVERIFIED", "Transport endpoint escaped the frozen local gateway")
    group = _GROUPS[profile_id]
    return [
        str(binary),
        "-q",
        "--silent",
        "--show-error",
        "--proto",
        "=https",
        "--http1.1",
        "--tlsv1.3",
        "--tls-max",
        "1.3",
        "--curves",
        group,
        "--tls13-ciphers",
        _CIPHER,
        "--resolve",
        f"localhost:{parsed.port}:127.0.0.1",
        "--cacert",
        str(ca_file),
        "--noproxy",
        "*",
        "--proxy",
        "",
        "--max-redirs",
        "0",
        "--connect-timeout",
        "10",
        "--max-time",
        str(_CURL_TIMEOUT_S),
        "--max-filesize",
        str(_MAX_RESPONSE_BYTES),
        "--header",
        "Content-Type: application/json",
        "--header",
        "Expect:",
        "--header",
        "@" + str(client_headers),
        "--data-binary",
        "@" + str(payload_file),
        "--output",
        str(output_dir / "body.bin"),
        "--dump-header",
        str(output_dir / "response.headers"),
        "--write-out",
        _WRITE_OUT,
        url,
    ]


def _terminate_and_wait(process: subprocess.Popen[bytes]) -> int | None:
    return stop_group(process, kind="curl")


def _run_packet(
    registered_profile_id: str,
    payload_file: Path,
    registered_run_context: Mapping[str, Any],
    *,
    operation: Literal["verify-packet", "packets"] = "verify-packet",
    _observation: dict[str, Any] | None = None,
    cancellation_check=None,
    process_observer=None,
    fixed_demo_fault: bool = False,
) -> PacketCall:
    """Submit one strict packet through a fresh locked OQS curl process.

    A complete HTTP response is ``CONFIRMED`` even when its per-item signature
    decisions are false or the endpoint returns a contract error. A request
    that may have reached the bank but lacks a complete trusted result is
    ``UNKNOWN``. Validation or transport failures known to precede submission
    are ``TRANSPORT_FAILED``.
    """
    runtime: Path | None = None
    call_dir: Path | None = None
    process: subprocess.Popen[bytes] | None = None
    packet: dict[str, Any] | None = None
    raw_packet = b""
    profile: dict[str, Any] = {}
    certificate: dict[str, Any] = {}
    request_size: int | None = None
    response_size: int | None = None
    exit_code: int | None = None
    timed_out = False
    curl_started = False
    raw_stats = b""
    raw_headers = b""
    raw_body = b""
    stats: dict[str, Any] | None = None
    status: int | None = None
    nginx_request_id: str | None = None
    event: dict[str, Any] | None = None
    tls_evidence: dict[str, Any] | None = None
    response_safe_headers: dict[str, str] = {}
    evidence_refs: list[dict[str, Any]] = []
    sent_possible = False
    try:
        if operation not in {"verify-packet", "packets"}:
            raise ContractError("SCHEMA_INVALID", "Unsupported registered bank operation")
        runtime = _runtime_root()
        raw_packet, request_size = _read_payload_file(payload_file, runtime)
        packet, _context, payload_digests = _validate_packet_context(raw_packet, registered_run_context, registered_profile_id, fixed_demo_fault=fixed_demo_fault)
        profile, url, binary, client_headers, ca_file, certificate = _check_profile(registered_profile_id)
        # P07 may use the second fixed operation, while P05 remains verify-only.
        if operation == "packets":
            url = gateway.endpoint_url(registered_profile_id, "packets")
        call_dir = _new_call_dir(runtime)
        paths = {name: call_dir / name for name in ("body.bin", "response.headers", "curl.stats", "curl.stderr")}
        for path in paths.values():
            _create_private_output(path, call_dir)
        request_snapshot = _write_request_snapshot(raw_packet, call_dir)
        argv = _curl_argv(binary, registered_profile_id, url, ca_file, client_headers, request_snapshot, call_dir)
        environment = _safe_environment()
        if process_observer is not None:
            process_observer(dict(kind="curl", phase="prepared", workspace=str(call_dir), command_sha256=hashlib.sha256(b"\0".join(os.fsencode(a) for a in argv) + b"\0").hexdigest()))
        try:
            with _open_private_output(paths["curl.stats"], call_dir) as stats_output, _open_private_output(paths["curl.stderr"], call_dir) as stderr_output:
                process = subprocess.Popen(
                    argv,
                    cwd=gateway.ROOT,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=stats_output,
                    stderr=stderr_output,
                    close_fds=True,
                    start_new_session=True,
                    umask=0o077,
                )
                curl_started = True
                try:
                    exit_code = wait_process(
                        process,
                        _PROCESS_TIMEOUT_S,
                        kind="curl",
                        cancellation_check=cancellation_check,
                        process_observer=process_observer,
                        deadline_clock=_curl_deadline_clock,
                    )
                except subprocess.TimeoutExpired:
                    timed_out = True
                    exit_code = _terminate_and_wait(process)
        except OSError:
            exit_code = None

        if process is not None and process.poll() is None:
            return _call(
                "UNKNOWN",
                curl_exit_code=None,
                error=_make_error("TLS_TRANSPORT_ERROR"),
                timings=_empty_timings("curl did not terminate after bounded shutdown"),
                request_bytes=request_size,
            )

        raw_stats = _read_private_output(paths["curl.stats"], call_dir, 4096)
        raw_headers = _read_private_output(paths["response.headers"], call_dir, _MAX_HEADERS_BYTES)
        raw_body = _read_private_output(paths["body.bin"], call_dir, _MAX_RESPONSE_BYTES)
        _read_private_output(paths["curl.stderr"], call_dir, _MAX_STDERR_BYTES)
        response_size = len(raw_body)
        try:
            stats = parse_curl_stats(raw_stats)
        except _TransportParseError:
            stats = None
        sent_possible = timed_out or _may_have_been_sent(stats, raw_headers)
        if stats is not None and stats["http_code"] != "000":
            try:
                status, nginx_request_id, response_safe_headers = _parse_response_headers(raw_headers)
                if int(stats["http_code"]) != status:
                    raise _TransportParseError("curl and HTTP header status disagree")
            except _TransportParseError:
                status = None
                nginx_request_id = None
        if status is not None and nginx_request_id is not None:
            try:
                event, correlation = _correlate_access_event(nginx_request_id, packet, registered_profile_id, status)
                tls_evidence = correlation["tls_evidence"]
                evidence_refs.extend((correlation["event_ref"],))
            except (ContractError, TimeoutError, ValueError, OSError) as error:
                if isinstance(error, _AccessEventContractError):
                    event = error.trusted_access_event
                if isinstance(error, ContractError):
                    failure_code = error.code
                elif isinstance(error, ValueError) and any(
                    marker in str(error)
                    for marker in (
                        "does not match the selected profile",
                        "protocol or cipher violates",
                        "did not use a fresh connection",
                        "session resumption or early data was observed",
                    )
                ):
                    failure_code = "PROFILE_MISMATCH"
                else:
                    failure_code = "PROFILE_UNVERIFIED"
                message = _SAFE_MESSAGES.get(failure_code, "Trusted TLS evidence could not be correlated.")
                return _call(
                    "UNKNOWN" if sent_possible else "TRANSPORT_FAILED",
                    curl_exit_code=exit_code,
                    http_status=status,
                    error=_make_error(failure_code, message),
                    evidence_refs=tuple(evidence_refs),
                    timings=_timings(stats),
                    request_bytes=request_size,
                    response_bytes=len(raw_body),
                )

        if raw_stats:
            evidence_refs.append({"kind": "curl_write_out", "sha256": hashlib.sha256(raw_stats).hexdigest()})
        if event is not None:
            evidence_refs.append({
                "kind": "tls_observation",
                "request_id": packet["request_id"],
                "nginx_request_id": nginx_request_id,
                "run_id": packet["run_id"],
                "packet_id": packet["packet_id"],
                "client_request_id": packet["request_id"],
                "profile_id": registered_profile_id,
                "server_connection_id": event["connection_id"],
                "protocol": event["protocol"],
                "actual_group": event["group"],
                "cipher": event["cipher"],
                "certificate_public_key_type": profile["expected_cert_public_key_type"],
                "certificate_der_sha256": certificate["server_certificate_der_sha256"],
                "client_peer_verified": True,
                "client_hostname_verified": True,
                "connection_policy": "fresh_per_packet",
                "session_reused": False,
                "early_data": False,
                "gateway_event_sha256": event["line_sha256"],
            })

        if timed_out or exit_code != 0:
            if exit_code == 60:
                error = _make_error("TLS_CERTIFICATE_ERROR")
            elif exit_code == 35:
                error = _make_error("TLS_HANDSHAKE_FAILED")
            else:
                error = _make_error("TLS_TRANSPORT_ERROR")
            return _call(
                _failure_outcome(
                    curl_started=curl_started,
                    exit_code=exit_code,
                    timed_out=timed_out,
                    stats=stats,
                    header_bytes=raw_headers,
                ),
                curl_exit_code=exit_code,
                http_status=status,
                error=error,
                evidence_refs=tuple(evidence_refs),
                timings=_timings(stats, "curl timed out before producing complete write-out data" if timed_out else None),
                request_bytes=request_size,
                response_bytes=len(raw_body),
            )

        if stats is None or status is None or event is None:
            return _call(
                _failure_outcome(
                    curl_started=curl_started,
                    exit_code=exit_code,
                    timed_out=timed_out,
                    stats=stats,
                    header_bytes=raw_headers,
                ),
                curl_exit_code=exit_code,
                http_status=status,
                error=_make_error("RESULT_INCOMPLETE"),
                evidence_refs=tuple(evidence_refs),
                timings=_timings(stats),
                request_bytes=request_size,
                response_bytes=len(raw_body),
            )
        if (
            stats["http_version"] != "1.1"
            or stats["num_connects"] != 1
            or stats["size_upload"] != request_size
            or stats["size_download"] != len(raw_body)
            or ("content-length" in response_safe_headers and int(response_safe_headers["content-length"]) != len(raw_body))
        ):
            return _call(
                "UNKNOWN",
                curl_exit_code=exit_code,
                http_status=status,
                error=_make_error("RESULT_INCOMPLETE"),
                evidence_refs=tuple(evidence_refs),
                timings=_timings(stats),
                tls_phase_observed_ms=_phase_ms(stats, event),
                request_bytes=request_size,
                response_bytes=len(raw_body),
            )

        if status == 200:
            try:
                value = load_json(raw_body)
                result = _validate_success_result(operation, value, packet, payload_digests)
            except (ContractError, _TransportParseError, TypeError, ValueError):
                return _call(
                    "UNKNOWN",
                    curl_exit_code=exit_code,
                    http_status=status,
                    error=_make_error("RESULT_INCOMPLETE"),
                    evidence_refs=tuple(evidence_refs),
                    timings=_timings(stats),
                    tls_phase_observed_ms=_phase_ms(stats, event),
                    request_bytes=request_size,
                    response_bytes=len(raw_body),
                )
            return _call(
                "CONFIRMED",
                curl_exit_code=exit_code,
                http_status=status,
                result=result,
                evidence_refs=tuple(evidence_refs),
                timings=_timings(stats),
                tls_phase_observed_ms=_phase_ms(stats, event),
                request_bytes=request_size,
                response_bytes=len(raw_body),
            )

        try:
            response_error = _parse_public_error(load_json(raw_body))
        except (ContractError, _TransportParseError, TypeError, ValueError):
            response_error = _make_error("HTTP_ERROR")
        return _call(
            "CONFIRMED",
            curl_exit_code=exit_code,
            http_status=status,
            error=response_error,
            evidence_refs=tuple(evidence_refs),
            timings=_timings(stats),
            tls_phase_observed_ms=_phase_ms(stats, event),
            request_bytes=request_size,
            response_bytes=len(raw_body),
        )
    except ContractError as error:
        return _call(
            "UNKNOWN" if curl_started or sent_possible else "TRANSPORT_FAILED",
            curl_exit_code=exit_code,
            http_status=status,
            error=_contract_error(error),
            evidence_refs=tuple(evidence_refs),
            timings=_timings(stats),
            request_bytes=request_size,
            response_bytes=response_size if response_size is not None else (len(raw_body) if raw_body else None),
        )
    except (OSError, RuntimeError, ValueError, TypeError):
        return _call(
            "UNKNOWN" if curl_started or sent_possible else "TRANSPORT_FAILED",
            curl_exit_code=exit_code,
            http_status=status,
            error=_make_error("TLS_TRANSPORT_ERROR"),
            evidence_refs=tuple(evidence_refs),
            timings=_timings(stats),
            request_bytes=request_size,
            response_bytes=response_size if response_size is not None else (len(raw_body) if raw_body else None),
        )
    finally:
        if process is not None and process.poll() is None:
            exit_code = _terminate_and_wait(process)
        if call_dir is not None and runtime is not None and (process is None or process.poll() is not None):
            _cleanup_call_dir(call_dir, runtime)
        if _observation is not None:
            _observation.update({
                "runtime": runtime,
                "packet": packet,
                "request_body": raw_packet,
                "raw_stats": raw_stats,
                "stats": stats,
                "raw_body": raw_body,
                "status": status,
                "curl_exit_code": exit_code,
                "timed_out": timed_out,
                "nginx_request_id": nginx_request_id,
                "event": event,
                "tls_evidence": tls_evidence,
                "profile_id": registered_profile_id,
                "profile": profile,
                "certificate": certificate,
                "operation": operation,
                "request_size": request_size,
                "response_size": response_size,
                "send_possible": sent_possible or timed_out,
            })


def _public_certificate_facts(certificate: Mapping[str, Any]) -> dict[str, Any]:
    allowed = (
        "server_name",
        "public_key_type",
        "issuer_signature_algorithm",
        "handshake_certificate_verify_algorithm",
        "handshake_certificate_verify_reason",
        "server_certificate_der_sha256",
        "ca_certificate_der_sha256",
        "same_chain_for_both_profiles",
    )
    return {key: certificate[key] for key in allowed if key in certificate}


def _persistent_record(observation: Mapping[str, Any], call: PacketCall) -> tuple[dict[str, Any], str] | None:
    packet = observation.get("packet")
    runtime = observation.get("runtime")
    if not isinstance(packet, dict) or not isinstance(runtime, Path):
        return None
    request_body = observation.get("request_body", b"")
    raw_body = observation.get("raw_body", b"")
    raw_stats = observation.get("raw_stats", b"")
    stats = observation.get("stats")
    event = observation.get("event")
    nginx_request_id = observation.get("nginx_request_id")
    if not isinstance(request_body, bytes) or not isinstance(raw_body, bytes) or not isinstance(raw_stats, bytes):
        return None
    if not isinstance(nginx_request_id, str) or not _NGINX_ID_RE.fullmatch(nginx_request_id):
        nginx_request_id = None
    request_id = packet["request_id"]
    if nginx_request_id is None:
        controlled_name = f"p05-{request_id}.json"
        bank_journal_ref = None
    else:
        controlled_name = f"bank-verify-{nginx_request_id}.json"
        bank_journal_ref = f"bank-verify-{nginx_request_id}"

    access_event: dict[str, Any] | None = None
    identity_correlation = "unavailable"
    if isinstance(event, dict):
        raw_line = event.get("raw_line")
        line_sha256 = event.get("line_sha256")
        if (
            isinstance(raw_line, str)
            and len(raw_line.encode("utf-8")) <= 8192
            and isinstance(line_sha256, str)
            and _SHA256_RE.fullmatch(line_sha256)
            and hashlib.sha256(raw_line.encode("utf-8")).hexdigest() == line_sha256
        ):
            access_event = {"raw_line": raw_line, "sha256": line_sha256}
            identity_correlation = _event_identity_status(event, packet)

    stats_sha256 = hashlib.sha256(raw_stats).hexdigest() if raw_stats else None
    stats_raw_json: str | None = None
    if stats is not None and raw_stats:
        try:
            stats_raw_json = raw_stats.decode("ascii", errors="strict")
        except UnicodeDecodeError:
            stats_raw_json = None
    observation_stats = stats if isinstance(stats, dict) else None
    tls_phase_ms = _phase_ms(observation_stats, event if isinstance(event, dict) else None)
    profile_id = observation.get("profile_id")
    expected_group = _GROUPS.get(profile_id) if isinstance(profile_id, str) else None
    certificate = observation.get("certificate")
    certificate = certificate if isinstance(certificate, Mapping) else {}
    tls: dict[str, Any] = {
        "expected_group": expected_group,
        "protocol_policy": "TLSv1.3",
        "cipher_policy": _CIPHER,
        "connection_policy": "fresh_per_packet",
        "certificate_public_facts": _public_certificate_facts(certificate),
        "trusted_access_event": access_event,
        "packet_identity_correlation": identity_correlation,
        "tls_phase_observed_ms": call.tls_phase_observed_ms if call.tls_phase_observed_ms is not None else tls_phase_ms,
        "tls_phase_time_basis": "(curl time_appconnect - curl time_connect) * 1000; cumulative direct-connection timings",
        "tls_phase_interpretation": "observed TLS phase; not KEM cost",
    }
    if isinstance(event, dict):
        tls["observed"] = {
            "nginx_request_id": nginx_request_id,
            "run_id": event.get("run_id"),
            "packet_id": event.get("packet_id"),
            "client_request_id": event.get("client_request_id"),
            "profile_id": event.get("profile_id"),
            "server_connection_id": event.get("connection_id"),
            "protocol": event.get("protocol"),
            "group": event.get("group"),
            "cipher": event.get("cipher"),
            "connection_requests": event.get("connection_requests"),
            "session_reused": event.get("session_reused"),
            "early_data": event.get("early_data"),
            "status": event.get("status"),
            "upstream_status": event.get("upstream_status"),
        }
    stats_record = {
        "raw_json": stats_raw_json,
        "sha256": stats_sha256,
        "parse_status": "valid" if observation_stats is not None else "unavailable_or_invalid",
    }
    error = call.error if isinstance(call.error, Mapping) else {}
    response_size = observation.get("response_size")
    request_size = observation.get("request_size")
    record = {
        "evidence_schema": "p05-transport-evidence-v1",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "operation": observation.get("operation"),
        "profile_id": profile_id,
        "identities": {
            "request_id": request_id,
            "run_id": packet["run_id"],
            "packet_id": packet["packet_id"],
            "client_request_id": request_id,
            "nginx_request_id": nginx_request_id,
        },
        "native_bank_journal_controlled_ref": bank_journal_ref,
        "transport": {
            "outcome": call.outcome,
            "http_status": call.http_status,
            "curl_exit_code": call.curl_exit_code,
            "curl_timed_out": observation.get("timed_out") is True,
            "possible_submission": observation.get("send_possible") is True,
            "error_code": error.get("error_code"),
            "request_bytes": request_size,
            "response_bytes": response_size,
            "request_body_sha256": hashlib.sha256(request_body).hexdigest(),
            "response_body_sha256": hashlib.sha256(raw_body).hexdigest() if response_size is not None else None,
        },
        "tls": tls,
        "curl_write_out": stats_record,
        "bank_verification_claim": "not_asserted_by_transport",
    }
    return record, controlled_name


def run_packet(
    registered_profile_id: str,
    payload_file: Path,
    registered_run_context: Mapping[str, Any],
    *,
    operation: Literal["verify-packet", "packets"] = "verify-packet",
    cancellation_check=None,
    process_observer=None,
    fixed_demo_fault: bool = False,
    expected_profile: Mapping[str, Any] | None = None,
) -> PacketCall:
    """Submit one packet and preserve a bounded private public-facts evidence record."""
    if expected_profile is not None:
        if gateway.resolve_profile(registered_profile_id) != dict(expected_profile):
            raise ContractError("CONTENT_CONFLICT", "TLS profile changed since immutable Run configuration was saved")
    observation: dict[str, Any] = {}
    call = _run_packet(
        registered_profile_id,
        payload_file,
        registered_run_context,
        operation=operation,
        _observation=observation,
        cancellation_check=cancellation_check,
        process_observer=process_observer,
        fixed_demo_fault=fixed_demo_fault,
    )
    prepared = _persistent_record(observation, call)
    if prepared is None:
        return call
    record, controlled_name = prepared
    try:
        reference = _persist_public_evidence(observation["runtime"], record, controlled_name)
    except (ContractError, OSError, RuntimeError, TypeError, ValueError):
        if call.outcome != "CONFIRMED":
            return call
        return PacketCall(
            outcome="UNKNOWN",
            curl_exit_code=call.curl_exit_code,
            http_status=call.http_status,
            verification_result=call.verification_result,
            error=_make_error("RESULT_INCOMPLETE"),
            evidence_refs=call.evidence_refs,
            tls_phase_observed_ms=call.tls_phase_observed_ms,
            timings=call.timings,
            request_bytes=call.request_bytes,
            response_bytes=call.response_bytes,
        )
    return PacketCall(
        outcome=call.outcome,
        curl_exit_code=call.curl_exit_code,
        http_status=call.http_status,
        verification_result=call.verification_result,
        error=call.error,
        evidence_refs=call.evidence_refs + ({"kind": "persistent_packet_evidence", **reference},),
        tls_phase_observed_ms=call.tls_phase_observed_ms,
        timings=call.timings,
        request_bytes=call.request_bytes,
        response_bytes=call.response_bytes,
    )


__all__ = ["PacketCall", "parse_curl_stats", "run_packet"]
