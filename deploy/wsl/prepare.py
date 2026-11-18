"""Prepare independent WSL assets from the original project's public runtime package."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from deploy.portable.bundle import TLS_COMPONENTS, sha256
from native.platform_support import PROJECT_ID, ROOT, WSL_BINDING, WSL_DATA, WSL_LOCAL

RUNTIME_NAMES = {"crypto", "tls-reference", *TLS_COMPONENTS, "nist", "ngcc", "upstream"}


def copy_public_artifacts(archive: Path) -> None:
    with tempfile.TemporaryDirectory(dir=WSL_LOCAL, prefix="public-") as stage:
        extract_public_artifacts(archive, Path(stage))


def extract_public_artifacts(archive: Path, staging: Path) -> None:
    hashes = {}
    manifest = None
    with tarfile.open(archive, "r|gz") as source:
        for member in source:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise RuntimeError("Unexpected path in the public runtime package")
            if member.name == "manifest.json" and member.isfile():
                manifest = json.load(source.extractfile(member))
                continue
            parts = name.parts
            if not ((len(parts) > 3 and parts[:2] == ("app", ".runtime") and parts[2] in RUNTIME_NAMES) or (parts[:2] == ("app", "ngcc-pilot") and name.suffix == ".so")):
                continue
            if not member.isfile() or name.suffix.lower() in {".pem", ".key", ".crt", ".sqlite3"} or name.name.startswith("repo_binding"):
                raise RuntimeError(f"Unexpected runtime package member {member.name}")
            destination = staging.joinpath(*parts[1:])
            destination.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with source.extractfile(member) as reader, destination.open("wb") as output:
                while block := reader.read(1024 * 1024):
                    digest.update(block)
                    output.write(block)
            destination.chmod(0o755 if member.mode & 0o111 else 0o644)
            hashes[member.name] = digest.hexdigest()
    if not manifest or manifest.get("contains_private_data") is not False or manifest.get("platform") != "linux/amd64":
        raise RuntimeError("Expected a public linux/amd64 runtime package")
    if any(manifest["files"].get(name) != digest for name, digest in hashes.items()):
        raise RuntimeError("The public runtime package contains a changed artifact")
    for name in (".runtime/crypto/install/nginx/sbin/nginx", ".runtime/tls-hitls/validation-report.json"):
        if not (staging / name).is_file():
            raise RuntimeError(f"Public runtime package is missing {name}")
    prefixes = list((staging / ".runtime").iterdir())
    modules = list((staging / "ngcc-pilot").rglob("*.so"))
    if not modules:
        raise RuntimeError("Expected public NGCC algorithm modules in the runtime package")
    for child in (*prefixes, *modules):
        target = ROOT / child.relative_to(staging)
        if target.exists():
            raise RuntimeError(f"Refusing to replace existing runtime artifacts at {target}")
    for child in (*prefixes, *modules):
        target = ROOT / child.relative_to(staging)
        target.parent.mkdir(parents=True, exist_ok=True)
        child.replace(target)


def build_frontend(source: Path, installed: Path) -> None:
    web = ROOT / "web"
    if (web / "pnpm-lock.yaml").read_bytes() != (source / "web/pnpm-lock.yaml").read_bytes():
        raise RuntimeError("Pinned frontend environment does not match the pure lockfile")
    with tempfile.TemporaryDirectory(dir=WSL_DATA, prefix="web-build-") as build:
        build_web(web, source, installed, Path(build) / "web")


def build_web(web: Path, source: Path, installed: Path, work: Path) -> None:
    shutil.copytree(web, work, ignore=shutil.ignore_patterns("node_modules", "dist", ".cache"))
    (work / "node_modules").symlink_to(installed / "node_modules", target_is_directory=True)
    for package in (work / "packages").iterdir():
        modules = installed / "packages" / package.name / "node_modules"
        if modules.is_dir():
            (package / "node_modules").symlink_to(modules, target_is_directory=True)
    env = dict(os.environ, CI="true", VITE_SERVICE_BASE_URL="/api/v1")
    env["PATH"] = str(source / ".runtime/tools/node-v24.16.0-linux-x64/bin") + ":/usr/local/bin:/usr/bin:/bin"
    subprocess.run([str(source / ".runtime/tools/pnpm"), "--config.verifyDepsBeforeRun=false", "run", "build"], cwd=work, env=env, check=True)
    (work / "dist").replace(WSL_DATA / "frontend")


def prepare(source: Path, archive: Path) -> None:
    if os.name != "posix" or "microsoft" not in os.uname().release.lower():
        raise RuntimeError("Prepare this instance inside Ubuntu WSL")
    if source == ROOT or WSL_BINDING.exists() or (WSL_LOCAL / "environment.lock.json").exists():
        raise RuntimeError("Expected a new worktree without a local instance binding")
    if (ROOT / "uv.lock").read_bytes() != (source / "uv.lock").read_bytes():
        raise RuntimeError("Pinned Python environment does not match the pure lockfile")
    os.umask(0o077)
    WSL_LOCAL.mkdir(parents=True, exist_ok=True)
    WSL_DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if WSL_DATA.resolve() != WSL_DATA or WSL_DATA.stat().st_uid != os.getuid() or WSL_DATA.stat().st_mode & 0o077:
        raise RuntimeError("Pure WSL private state directory must be owned mode 0700")
    source_lock = json.loads((source / ".plan/environment.lock.json").read_text())
    source_data = Path(source_lock["runtime_data_root"])
    redis = source_data / "framework/redis-7.2.16/bin/redis-server"
    if sha256(redis) != source_lock["installed_tool_sha256"][str(redis)]:
        raise RuntimeError("Redis executable differs from the pinned original")
    tools = ROOT / ".runtime/tools"
    tools.mkdir(exist_ok=True)
    for name in ("just", "uv"):
        shutil.copy2(source / ".runtime/tools" / name, tools / name)
    (WSL_DATA / "tools").mkdir(exist_ok=True)
    shutil.copy2(redis, WSL_DATA / "tools/redis-server")
    if not (ROOT / ".runtime/crypto/install/nginx/sbin/nginx").is_file():
        copy_public_artifacts(archive)
    if not (WSL_DATA / "frontend/index.html").is_file():
        build_frontend(source, source_data / "framework/p08-stage/project/web")

    binding = {
        "instance": "pure-wsl",
        "project_id": PROJECT_ID,
        "runtime_kind": "wsl",
        "wsl_distro": "Ubuntu-24.04",
        "host_repo_root": subprocess.check_output(["wslpath", "-w", str(ROOT)], text=True).strip(),
        "runtime_repo_root": str(ROOT),
        "runtime_data_root": str(WSL_DATA),
        "python_environment": sys.prefix,
    }
    lock = {**source_lock, **binding}
    lock["native_artifact_sha256"] = {
        str(ROOT / Path(name).relative_to(source)): digest
        for name, digest in source_lock["native_artifact_sha256"].items()
        if Path(name).is_relative_to(source) and (ROOT / Path(name).relative_to(source)).is_file()
    }
    WSL_BINDING.write_text(json.dumps(binding, indent=2) + "\n")
    (WSL_LOCAL / "environment.lock.json").write_text(json.dumps(lock, indent=2) + "\n")
    print(f"Native WSL binding prepared for {ROOT} in {WSL_DATA}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--runtime-package", required=True, type=Path)
    arguments = parser.parse_args()
    prepare(arguments.original.resolve(strict=True), arguments.runtime_package.resolve(strict=True))


if __name__ == "__main__":
    main()
