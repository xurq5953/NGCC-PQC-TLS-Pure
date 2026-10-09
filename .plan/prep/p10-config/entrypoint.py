"""ASGI bootstrap for future ``deploy.phase1.entrypoint:app`` integration."""

from __future__ import annotations

from .config import configure

configure()

# Preserve the original framework startup, including its official menus,
# API reconciliation, stock-role/R_SUPER reconciliation, and user seed helper.
# Explicit provision randomizes the four stock passwords via
# ensure_user(reset_password=True); normal startup retains them because the
# framework's standard ensure_user path does not reset passwords.
from worker.pqc.entrypoint import app as app  # noqa: E402,F401
