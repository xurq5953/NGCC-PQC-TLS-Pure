"""Explicit optional application assembly; never an authorization bypass."""

from __future__ import annotations

import os


def enabled(name: str) -> bool:
    value = os.environ.get(name, "true")
    if value not in {"true", "false"}:
        raise RuntimeError(f"{name} must be exactly true or false")
    return value == "true"


PAYMENT_ENABLED = enabled("PQC_PAYMENT_ENABLED")
LEGACY_HISTORY_ENABLED = enabled("PQC_LEGACY_HISTORY_ENABLED")
