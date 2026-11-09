"""Locate separately compiled sources in a checkout or portable appliance."""

from pathlib import Path


def source_file(root: Path, relative: str) -> Path:
    original = root / relative
    if original.is_file() or not (root / "portable-manifest.json").is_file():
        return original
    return root / "development-sources" / relative
