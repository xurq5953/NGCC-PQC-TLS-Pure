"""Strict adapters for the control wrapper and the raw bank protocol."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .errors import ContractError

_ROOT = Path(__file__).resolve().parents[2]
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z])[A-Z]|(?<!^)[A-Z](?=[a-z])")
_SNAKE_KEY = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_ERRORS_PATH = _ROOT / "contracts/v1/errors.json"


class BankHTTPError(ContractError):
    """Stable bank error category with the original transport status retained."""

    def __init__(self, code: str, http_status: int):
        super().__init__(code, "bank request failed")
        self.http_status = http_status


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _to_snake(key: str) -> str:
    return _CAMEL_BOUNDARY.sub(r"_\g<0>", key).lower()


def _normalize_keys(value: Any) -> Any:
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                _fail("SCHEMA_INVALID", "response object has an invalid member name")
            canonical = _to_snake(key)
            if not _SNAKE_KEY.fullmatch(canonical):
                _fail("SCHEMA_INVALID", "response object has a noncanonical member name")
            if canonical in normalized:
                _fail("SCHEMA_INVALID", "response aliases collide after snake_case normalization")
            normalized[canonical] = _normalize_keys(item)
        return normalized
    if isinstance(value, list):
        return [_normalize_keys(item) for item in value]
    return value


def normalize_control(http_status: int, body: Any) -> Any:
    """Unwrap one successful FastSoy response and recursively normalize data keys.

    Any transport or wrapper failure has the single stable category
    ``CONTROL_API_ERROR``; response text and unknown framework codes are not
    copied into the core error surface.
    """
    if type(http_status) is not int or not 200 <= http_status < 300:
        _fail("CONTROL_API_ERROR", "control API request failed")
    if not isinstance(body, dict) or set(body) != {"code", "msg", "data"}:
        _fail("CONTROL_API_ERROR", "control API response wrapper is invalid")
    if type(body["code"]) is not str or body["code"] != "0000":
        _fail("CONTROL_API_ERROR", "control API request failed")
    if not isinstance(body["msg"], str):
        _fail("CONTROL_API_ERROR", "control API response wrapper is invalid")
    return _normalize_keys(body["data"])


def _error_registry() -> dict[str, Any]:
    try:
        value = json.loads(_ERRORS_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _bank_error(http_status: int, body: Any) -> ContractError:
    """Build a fixed, allowlisted error category without exposing body text."""
    if isinstance(body, dict):
        code = body.get("error_code")
        registry = _error_registry()
        record = registry.get(code) if isinstance(code, str) else None
        if isinstance(record, dict) and type(record.get("bank_http_status")) is int:
            if record["bank_http_status"] == http_status:
                return BankHTTPError(code, http_status)

    return BankHTTPError("HTTP_ERROR", http_status)


def _validate_raw_snake(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not _SNAKE_KEY.fullmatch(key):
                _fail("SCHEMA_INVALID", "bank response must use canonical snake_case keys")
            _validate_raw_snake(item)
    elif isinstance(value, list):
        for item in value:
            _validate_raw_snake(item)


def normalize_bank(http_status: int, body: Any) -> dict[str, Any]:
    """Accept only a successful raw bank DTO; never unwrap/repair HTTP errors."""
    if type(http_status) is not int:
        _fail("HTTP_ERROR", "bank HTTP status is invalid")
    if http_status != 200:
        raise _bank_error(http_status, body)
    if not isinstance(body, dict):
        _fail("SCHEMA_INVALID", "bank response must be a raw object DTO")
    if not body:
        _fail("SCHEMA_INVALID", "bank response DTO cannot be empty")
    if "code" in body:
        _fail("CONTROL_API_ERROR", "bank endpoint returned a framework wrapper")
    _validate_raw_snake(body)
    return body
