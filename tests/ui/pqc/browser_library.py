"""Project-local ALSA loader dependency; never install or modify system packages."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from tests.ui.pqc.runtime import ROOT, STAGE, preflight, private_directory


def main() -> None:
    preflight()
    diagnostic = json.loads((ROOT / ".plan/reviews/P08-browser-runtime-dependencies.json").read_text())
    missing = re.findall(r"^\s*(\S+)\s+=> not found$", diagnostic["ldd"], re.MULTILINE)
    if missing != ["libasound.so.2"]:
        raise RuntimeError("Browser dependency recovery only permits the observed ALSA library")
    metadata = subprocess.run(["/usr/bin/apt-cache", "show", "libasound2t64"], capture_output=True, text=True, check=True, timeout=10).stdout
    paragraph = metadata.split("\n\n")[0]
    fields = dict(line.split(": ", 1) for line in paragraph.splitlines() if ": " in line and not line.startswith(" "))
    if fields.get("Package") != "libasound2t64" or fields.get("Architecture") != "amd64" or not re.fullmatch(r"[0-9a-f]{64}", fields.get("SHA256", "")):
        raise RuntimeError("ALSA signed-repository metadata is incomplete")
    package = "libasound2t64=" + fields["Version"]
    uri_output = subprocess.run(["/usr/bin/apt-get", "--print-uris", "download", package], capture_output=True, text=True, check=True, timeout=15).stdout
    lines = [line for line in uri_output.splitlines() if line.startswith("'")]
    if len(lines) != 1:
        raise RuntimeError("ALSA package URI is ambiguous")
    uri = urlsplit(shlex.split(lines[0])[0])
    filename = fields.get("Filename", "")
    if (
        uri.scheme not in {"http", "https"}
        or uri.username
        or uri.password
        or uri.query
        or uri.fragment
        or not re.fullmatch(r"pool/main/a/alsa-lib/libasound2t64_[A-Za-z0-9.+~\-]+_amd64\.deb", filename)
        or not uri.path.endswith("/" + filename)
    ):
        raise RuntimeError("ALSA package URI differs from signed repository metadata")
    # The configured Tsinghua mirror uses the same signed Ubuntu pool metadata.
    # Fetch its exact Filename from the publisher, retaining the APT SHA256 pin.
    url = urlunsplit(("https", "archive.ubuntu.com", "/ubuntu/" + filename, "", ""))
    private_directory(STAGE / "browser-libs")
    archive = STAGE / "browser-libs/alsa.deb"
    if not archive.exists():
        descriptor = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(descriptor)
        subprocess.run(
            [
                "/usr/bin/curl",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--connect-timeout",
                "10",
                "--max-time",
                "120",
                "-o",
                str(archive),
                url,
            ],
            check=True,
            timeout=130,
        )
    if archive.is_symlink() or hashlib.sha256(archive.read_bytes()).hexdigest() != fields["SHA256"]:
        raise RuntimeError("Downloaded ALSA package differs from signed APT metadata")
    subprocess.run(["/usr/bin/dpkg-deb", "--extract", str(archive), str(STAGE / "browser-libs")], check=True, timeout=30)
    libraries = STAGE / "browser-libs/usr/lib/x86_64-linux-gnu"
    library = libraries / "libasound.so.2"
    if not library.is_file() or not library.resolve().is_relative_to(STAGE / "browser-libs"):
        raise RuntimeError("ALSA library escaped the private package extraction")
    work = Path(diagnostic["work"])
    executable = Path(diagnostic["executable"])
    if work.parent != STAGE or work.resolve() != work or hashlib.sha256(executable.read_bytes()).hexdigest() != diagnostic["executable_sha256"]:
        raise RuntimeError("Preserved browser bytes changed during library recovery")
    env = dict(os.environ, LD_LIBRARY_PATH=str(libraries))
    probe = subprocess.run([str(executable), "--version"], text=True, capture_output=True, check=True, timeout=10, env=env)
    version = probe.stdout.strip()
    if "147.0.7727.15" not in version:
        raise RuntimeError("Recovered browser version differs from pinned SDK")
    target = STAGE / "browsers/chromium_headless_shell-1217"
    if target.exists() or target.is_symlink():
        raise RuntimeError("Recovered browser cannot replace an existing installation")
    (work / "unpacked").rename(target)
    (target / "INSTALLATION_COMPLETE").write_text("")
    value = {
        "status": "PINNED_BROWSER_READY_WITH_PROJECT_LOCAL_LIBRARY",
        "version": version,
        "executable": str(target / executable.relative_to(work / "unpacked")),
        "executable_sha256": diagnostic["executable_sha256"],
        "archive_sha256": diagnostic["archive_sha256"],
        "library_package": package,
        "library_source_url": url,
        "configured_apt_mirror": uri.hostname,
        "library_archive_sha256": fields["SHA256"],
        "library_sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
        "library_directory": str(libraries),
        "system_packages_modified": False,
        "browser_only_loader_environment": True,
        "actual_browser_launch": False,
    }
    (ROOT / ".plan/reviews/P08-official-browser-install.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))
