"""TLS-library capabilities are separate from algorithm selections."""

import json
from types import ModuleType

from . import openhitls, reference, tongsuo


def registered() -> dict:
    return {backend.BACKEND_ID: backend for backend in (reference, tongsuo, openhitls)}


def version(backend: ModuleType) -> str | None:
    try:
        build = json.loads((backend.prefix().parent / "build-report.json").read_bytes())
        if build.get("backend_id") == backend.BACKEND_ID:
            release = build.get("backend_version") or build.get("release") or build.get("tongsuo_version") or build.get("openssl_version")
            if isinstance(release, str):
                return release.removeprefix("openssl-").removeprefix("openhitls-")
    except (OSError, ValueError):
        pass
    return None


def choices() -> list[dict]:
    return [{"available": True, **backend.backend(), "backend_version": version(backend)} for backend in registered().values()]
