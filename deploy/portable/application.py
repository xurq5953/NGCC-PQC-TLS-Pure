"""Assemble the existing ASGI application with this instance's private settings."""

from .runtime import configure

configure()

from app.business.pqc.entrypoint import app  # noqa: E402, F401
