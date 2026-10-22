"""TLS-library capabilities are separate from algorithm selections."""

from . import reference


def registered() -> dict:
    return {reference.BACKEND_ID: reference}


def choices() -> list[dict]:
    return [{**backend.backend(), "available": True} for backend in registered().values()]
