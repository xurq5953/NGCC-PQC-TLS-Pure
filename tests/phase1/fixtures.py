"""Root-owned shared live context, with no import-time runtime configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LiveContext:
    checks: Any
    actor: Any
    settings: Any
    tortoise: Any
    bank_runtime: Any


_CONTEXT: LiveContext | None = None


def current() -> LiveContext:
    if _CONTEXT is None:
        raise RuntimeError("P09 live context is not active")
    return _CONTEXT


def install(context: LiveContext | None) -> None:
    global _CONTEXT
    if context is not None and _CONTEXT is not None:
        raise RuntimeError("P09 context already installed")
    _CONTEXT = context
