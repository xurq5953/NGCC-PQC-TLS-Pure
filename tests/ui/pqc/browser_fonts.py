"""Read the bound Windows installation's CJK font for local browser evidence.

No Windows font bytes are exported to source, evidence, or a release package.
The private fontconfig link is a closed reference to this machine's OS font.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from tests.ui.pqc.runtime import ROOT, STAGE, private_directory


def font_config() -> str:
    source = Path("/mnt/c/Windows/Fonts/msyh.ttc")
    if source.is_symlink() or not source.is_file():
        raise RuntimeError("The bound Windows CJK system font is unavailable")
    directory = STAGE / "browser-fonts"
    private_directory(directory)
    links = directory / "system-font-reference"
    private_directory(links)
    private_directory(directory / "cache")
    expected = {"source": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "system_font_bytes_exported": False, "runtime_scope": "THIS_BOUND_WINDOWS_WSL_MACHINE"}
    record = directory / "binding.json"
    if record.exists():
        if record.is_symlink() or json.loads(record.read_text()) != expected:
            raise RuntimeError("The bound OS font changed after browser preparation")
    else:
        fd = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump(expected, output)
    link = links / "msyh.ttc"
    if link.is_symlink():
        if link.readlink() != source:
            raise RuntimeError("The fixed system-font reference changed")
    elif link.exists():
        raise RuntimeError("The CJK font reference is occupied")
    else:
        link.symlink_to(source)
    config = directory / "fonts.conf"
    content = (
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
        f"<fontconfig><dir>{links}</dir><dir>/usr/share/fonts</dir>"
        f"<cachedir>{directory / 'cache'}</cachedir></fontconfig>\n"
    )
    if config.exists():
        if config.is_symlink() or config.read_text() != content:
            raise RuntimeError("The private browser font configuration changed")
    else:
        fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as output:
            output.write(content)
    (ROOT / ".plan/reviews/P08-browser-system-font-binding.json").write_text(json.dumps(expected, indent=2) + "\n")
    return str(config)
