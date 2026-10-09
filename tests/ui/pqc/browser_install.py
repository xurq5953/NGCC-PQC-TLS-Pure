"""Bounded official-archive recovery for the pinned Playwright headless shell."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

from tests.ui.pqc.runtime import NODE, ROOT, STAGE, WEB, call, environment, preflight, private_directory

URL = "https://cdn.playwright.dev/builds/cft/147.0.7727.15/linux64/chrome-headless-shell-linux64.zip"


def diagnose_extracted() -> None:
    preflight()
    work = STAGE / "browser-download-93f0924f902c483bbd30d293ff98be5d"
    executable = work / "unpacked/chrome-headless-shell-linux64/chrome-headless-shell"
    if work.resolve() != work or executable.resolve() != executable or work.stat().st_uid != os.getuid():
        raise RuntimeError("Extracted browser diagnostic binding refused")
    probe = subprocess.run([str(executable), "--version"], text=True, capture_output=True, check=False, timeout=10)
    deps = subprocess.run(["/usr/bin/ldd", str(executable)], text=True, capture_output=True, check=False, timeout=10)
    value = {
        "status": "EXTRACTED_BROWSER_RUNTIME_DEPENDENCY_DIAGNOSTIC",
        "work": str(work),
        "executable": str(executable),
        "archive_sha256": hashlib.sha256((work / "headless-shell.zip").read_bytes()).hexdigest(),
        "executable_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "probe_exit_code": probe.returncode,
        "loader_diagnostic": probe.stderr.strip(),
        "ldd": deps.stdout,
        "version_confirmed": probe.returncode == 0,
        "no_mutation": True,
    }
    (ROOT / ".plan/reviews/P08-browser-runtime-dependencies.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))


def main() -> None:
    preflight()
    registry = WEB / "node_modules/.pnpm/playwright-core@1.59.1/node_modules/playwright-core/lib/server/registry/index.js"
    code = "const r=require(process.argv[1]).registry.findExecutable('chromium-headless-shell'); console.log(JSON.stringify({directory:r.directory,path:r.executablePath(),version:r.browserVersion}));"
    target = json.loads(call([str(NODE), "-e", code, str(registry)], capture=True))
    directory = Path(target["directory"])
    executable = Path(target["path"])
    if directory.parent != STAGE / "browsers" or directory.name != "chromium_headless_shell-1217" or not executable.is_relative_to(directory):
        raise RuntimeError("Pinned Playwright headless shell binding differs")
    if directory.is_symlink() or executable.is_symlink():
        raise RuntimeError("Browser recovery refuses a symlinked installation")
    if executable.is_file():
        version = subprocess.run([str(executable), "--version"], text=True, capture_output=True, check=True, timeout=10).stdout.strip()
        if "147.0.7727.15" not in version:
            raise RuntimeError("Existing browser differs from pinned Playwright version")
        value = {
            "status": "SDK_DOWNLOADED_BINARY_VERSION_CONFIRMED",
            "playwright": "1.59.1",
            "revision": "1217",
            "executable": str(executable),
            "executable_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "version": version,
            "sdk_install_command_completed": False,
            "installation_marker": (directory / "INSTALLATION_COMPLETE").is_file(),
        }
        (ROOT / ".plan/reviews/P08-official-browser-install.json").write_text(json.dumps(value, indent=2) + "\n")
        print(json.dumps(value))
        return
    preserved_partial = None
    if directory.exists():
        value = {
            "status": "EXISTING_PARTIAL_BROWSER_DIRECTORY",
            "directory": str(directory),
            "executable": str(executable),
            "children": sorted(p.name for p in directory.iterdir()),
            "no_mutation": True,
        }
        (ROOT / ".plan/reviews/P08-partial-browser-install.json").write_text(json.dumps(value, indent=2) + "\n")
        if directory.resolve() != directory or directory.stat().st_uid != os.getuid():
            raise RuntimeError("Partial browser directory ownership differs")
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal():
                continue
            try:
                cmd = (proc / "cmdline").read_bytes()
                if b"playwright" in cmd and (proc / "cwd").resolve() == WEB:
                    raise RuntimeError("A prior browser installer is still live; partial directory is preserved in place")
            except OSError:
                continue
        preserved_partial = STAGE / ("browser-partial-" + uuid4().hex)
        directory.rename(preserved_partial)
    private_directory(STAGE / "browsers")
    work = STAGE / ("browser-download-" + uuid4().hex)
    private_directory(work)
    archive = work / "headless-shell.zip"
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
            "--tlsv1.2",
            "--connect-timeout",
            "10",
            "--max-time",
            "180",
            "--output",
            str(archive),
            URL,
        ],
        check=True,
        env=environment(),
        timeout=190,
    )
    unpacked = work / "unpacked"
    private_directory(unpacked)
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.infolist()
        if sum(item.file_size for item in members) > 1024 * 1024 * 1024:
            raise RuntimeError("Browser archive exceeds fixed bound")
        for item in members:
            relative = PurePosixPath(item.filename)
            if relative.is_absolute() or ".." in relative.parts or "\\" in item.filename or stat.S_ISLNK(item.external_attr >> 16):
                raise RuntimeError("Browser archive contains unsafe member")
            destination = unpacked.joinpath(*relative.parts)
            if destination.resolve() != destination or not destination.is_relative_to(unpacked):
                raise RuntimeError("Browser archive path escaped private directory")
            if item.is_dir():
                destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700 if (item.external_attr >> 16) & 0o111 else 0o600)
            with os.fdopen(descriptor, "wb") as output, bundle.open(item) as source:
                while chunk := source.read(1024 * 1024):
                    output.write(chunk)
    expected = unpacked / executable.relative_to(directory)
    if not expected.is_file():
        raise RuntimeError("Official archive differs from SDK executable layout")
    probe = subprocess.run([str(expected), "--version"], text=True, capture_output=True, check=False, timeout=10)
    if probe.returncode != 0:
        deps = subprocess.run(["/usr/bin/ldd", str(expected)], text=True, capture_output=True, check=False, timeout=10)
        value = {
            "status": "EXTRACTED_BROWSER_RUNTIME_DEPENDENCIES_MISSING",
            "work": str(work),
            "executable": str(expected),
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "executable_sha256": hashlib.sha256(expected.read_bytes()).hexdigest(),
            "probe_exit_code": probe.returncode,
            "loader_diagnostic": probe.stderr.strip(),
            "ldd": deps.stdout,
            "version_confirmed": False,
            "prior_partial_preserved": str(preserved_partial) if preserved_partial else None,
        }
        (ROOT / ".plan/reviews/P08-browser-runtime-dependencies.json").write_text(json.dumps(value, indent=2) + "\n")
        print(json.dumps(value))
        raise RuntimeError("Official Chromium loader dependencies are missing; extracted bytes preserved")
    version = probe.stdout.strip()
    if "147.0.7727.15" not in version:
        raise RuntimeError("Official browser version differs from pinned Playwright build")
    digest = hashlib.sha256(expected.read_bytes()).hexdigest()
    unpacked.rename(directory)
    (directory / "INSTALLATION_COMPLETE").write_text("")
    value = {
        "status": "PINNED_OFFICIAL_ARCHIVE_INSTALLED",
        "playwright": "1.59.1",
        "revision": "1217",
        "official_url": URL,
        "archive": str(archive),
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "executable": str(executable),
        "executable_sha256": digest,
        "version": version,
        "curl_sha256": hashlib.sha256(Path("/usr/bin/curl").read_bytes()).hexdigest(),
        "TLS_verification": True,
        "prior_partial_preserved": str(preserved_partial) if preserved_partial else None,
    }
    (ROOT / ".plan/reviews/P08-official-browser-install.json").write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value))
