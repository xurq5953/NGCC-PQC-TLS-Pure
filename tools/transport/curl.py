"""Shared bounded curl parsing, private call files and process environment."""

from __future__ import annotations

import json
import math
import os
import re
import stat
import time
import uuid
from pathlib import Path
from typing import Any

from profiles.tls import gateway
from tools.contracts.errors import ContractError

_MAX_PACKET_BYTES = 16 * 1024 * 1024


_MAX_HEADERS_BYTES = 1024 * 1024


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


_RESPONSE_ID_HEADER = "x-pqfin-request-id"


_FORBIDDEN_RESPONSE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "set-cookie",
    "x-pqfin-internal-token",
}


def _curl_deadline_clock() -> float:
    """Match curlx_now in the verified Linux libcurl; never switch domains."""
    try:
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    except AttributeError as exc:
        raise RuntimeError("The frozen curl deadline clock is unavailable") from exc


class _TransportParseError(ValueError):
    """Malformed local curl output or untrusted response data."""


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


def _safe_environment(*, ngcc: bool = False) -> dict[str, str]:
    if ngcc:
        from native.ngcc.registry import environment as ngcc_environment

        return ngcc_environment()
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


def parse_curl_stats(raw: bytes, *, include_lookup: bool = False) -> dict[str, Any]:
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
    if not isinstance(value, dict) or set(value) != set((*_STAT_FIELDS, "time_namelookup") if include_lookup else _STAT_FIELDS):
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
    for name in (("time_namelookup",) if include_lookup else ()) + ("time_connect", "time_appconnect", "time_starttransfer", "time_total"):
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
