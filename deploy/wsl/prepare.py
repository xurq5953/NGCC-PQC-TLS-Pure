"""Install the public TLS runtime and local service tools for a standalone WSL instance."""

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

from deploy.portable.bundle import APP, SCHEMA, TLS_COMPONENTS, sha256
from native.platform_support import PROJECT_ID, ROOT, WSL_BINDING, WSL_DATA, WSL_LOCAL, WSL_REPO_ALIAS, save_json, wsl_abi_path

PACKAGE_SCHEMAS = {SCHEMA, "ngcc-portable-appliance-1"}
RUNTIME_NAMES = {"crypto", "tls-reference", *TLS_COMPONENTS, "nist", "ngcc", "upstream"}


def unpack_public_runtime(archive: Path, stage: Path) -> dict[str, str]:
    hashes = {}
    manifest = None
    with tarfile.open(archive, "r|gz") as source:
        for member in source:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise RuntimeError("Unexpected path in the public runtime package")
            if member.name == "manifest.json" and member.isfile():
                manifest = json.load(source.extractfile(member))
                continue
            parts = path.parts
            if not ((len(parts) > 3 and parts[:2] == ("app", ".runtime") and parts[2] in RUNTIME_NAMES) or (parts[:2] == ("app", "ngcc-pilot") and path.suffix == ".so")):
                continue
            if not member.isfile() or path.suffix.lower() in {".pem", ".key", ".crt", ".sqlite3"} or path.name.startswith("repo_binding"):
                raise RuntimeError(f"Unexpected runtime package member {member.name}")
            name = Path(*parts[1:]).as_posix()
            destination = stage / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as reader, destination.open("xb") as output:
                shutil.copyfileobj(reader, output)
            destination.chmod(0o755 if member.mode & 0o111 else 0o644)
            hashes[name] = sha256(destination)
    if not manifest or manifest.get("schema") not in PACKAGE_SCHEMAS or (manifest.get("platform"), manifest.get("abi_root"), manifest.get("contains_private_data")) != ("linux/amd64", APP, False):
        raise RuntimeError("Expected a public linux/amd64 runtime package with the supported build ABI")
    if any(manifest["files"].get(f"app/{name}") != digest for name, digest in hashes.items()):
        raise RuntimeError("The public runtime package contains a changed artifact")
    required = {".runtime/crypto/install/nginx/sbin/nginx", *(f".runtime/{name}/validation-report.json" for name in {"tls-reference", *TLS_COMPONENTS})}
    if not required.issubset(hashes) or not any(name.startswith("ngcc-pilot/") for name in hashes):
        raise RuntimeError("Public runtime package is missing required TLS or NGCC files")
    return hashes


def install_public_runtime(archive: Path) -> dict[str, str]:
    source_path = APP.encode()
    local_path = wsl_abi_path(APP)
    with tempfile.TemporaryDirectory(dir=WSL_DATA, prefix="public-") as directory:
        stage = Path(directory)
        original = unpack_public_runtime(archive, stage)
        installed = {}
        replacements = []
        for name, expected in original.items():
            staged = stage / name
            with staged.open("rb") as file:
                elf = file.read(4) == b"\x7fELF"
            if elf or staged.suffix in {".cnf", ".conf", ".pc", ".cmake", ".la"} or staged.name == "curl-config":
                raw = staged.read_bytes()
                if source_path in raw:
                    if local_path in raw:
                        raise RuntimeError(f"Ambiguous build path in {name}")
                    relocated = raw.replace(source_path, local_path)
                    staged.write_bytes(relocated)
                    installed[name] = hashlib.sha256(relocated).hexdigest()
            target = ROOT / name
            if target.is_symlink() or not target.parent.resolve().is_relative_to(ROOT):
                raise RuntimeError(f"Unsafe runtime artifact location: {name}")
            new_hash = installed.get(name, expected)
            prior_hash = sha256(target) if target.is_file() else None
            if prior_hash == new_hash:
                continue
            if target.exists() and prior_hash != expected:
                raise RuntimeError(f"Refusing to overwrite a changed local runtime artifact: {name}")
            replacements.append((staged, target))
        for staged, target in replacements:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".runtime-", delete=False) as output:
                pending = Path(output.name)
            try:
                shutil.copy2(staged, pending)
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
    return installed


def install_tool(name: str, directory: Path, source: Path | None = None) -> Path:
    target = directory / name
    if source is None:
        if target.is_file() and os.access(target, os.X_OK):
            return target
        found = shutil.which(name)
        if found is None:
            raise RuntimeError(f"Install {name} for WSL and run preparation again")
        source = Path(found)
    source = source.resolve(strict=True)
    if not source.is_file() or not os.access(source, os.X_OK):
        raise RuntimeError(f"Expected an executable WSL tool: {source}")
    if source != target:
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return target


def build_frontend() -> None:
    with tempfile.TemporaryDirectory(dir=WSL_DATA, prefix="web-build-") as directory:
        work = Path(directory) / "web"
        shutil.copytree(ROOT / "web", work, ignore=shutil.ignore_patterns("node_modules", "dist", ".cache"))
        env = dict(os.environ, CI="true", VITE_SERVICE_BASE_URL="/api/v1")
        subprocess.run(["pnpm", "install", "--frozen-lockfile"], cwd=work, env=env, check=True)
        subprocess.run(["pnpm", "run", "build"], cwd=work, env=env, check=True)
        (work / "dist").replace(WSL_DATA / "frontend")


def prepare(archive: Path, redis_server: Path | None) -> None:
    if os.name != "posix" or "microsoft" not in os.uname().release.lower():
        raise RuntimeError("Prepare this instance inside Ubuntu WSL")
    python_environment = WSL_DATA / "python"
    if Path(sys.prefix) != python_environment or not (python_environment / "bin/granian").is_file():
        raise RuntimeError("Run preparation with pure's Python environment under its private WSL state directory")
    os.umask(0o077)
    WSL_LOCAL.mkdir(parents=True, exist_ok=True)
    WSL_DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if WSL_DATA.resolve() != WSL_DATA or WSL_DATA.stat().st_uid != os.getuid() or WSL_DATA.stat().st_mode & 0o077:
        raise RuntimeError("Pure WSL private state directory must be owned mode 0700")
    if WSL_REPO_ALIAS.is_symlink():
        if WSL_REPO_ALIAS.resolve() != ROOT:
            raise RuntimeError("The WSL state directory belongs to another pure checkout")
    else:
        WSL_REPO_ALIAS.symlink_to(ROOT, target_is_directory=True)

    tools = ROOT / ".runtime/tools"
    just = install_tool("just", tools)
    uv = install_tool("uv", tools)
    redis = install_tool("redis-server", WSL_DATA / "tools", redis_server)
    if not (WSL_DATA / "frontend/index.html").is_file():
        build_frontend()
    relocated = install_public_runtime(archive)

    binding = {
        "instance": "pure-wsl",
        "project_id": PROJECT_ID,
        "runtime_kind": "wsl",
        "wsl_distro": "Ubuntu-24.04",
        "host_repo_root": subprocess.check_output(["wslpath", "-w", str(ROOT)], text=True).strip(),
        "runtime_repo_root": str(ROOT),
        "runtime_data_root": str(WSL_DATA),
        "python_environment": str(python_environment),
    }
    source_lock = json.loads((ROOT / ".plan/environment.lock.json").read_text())
    local_lock = {
        **source_lock,
        **binding,
        "runtime_relocation": {"source_abi": APP, "installed_sha256": relocated},
        "installed_tool_sha256": {str(path): sha256(path) for path in (just, uv, redis)},
        "native_build": json.loads(json.dumps(source_lock["native_build"]).replace(APP + "/", str(ROOT) + "/")),
        "native_artifact_sha256": {},
    }
    for location, digest in source_lock["native_artifact_sha256"].items():
        relative = Path(location).relative_to(APP)
        if (ROOT / relative).is_file():
            local_lock["native_artifact_sha256"][str(ROOT / relative)] = relocated.get(relative.as_posix(), digest)
    save_json(WSL_LOCAL / "environment.lock.json", local_lock)
    save_json(WSL_BINDING, binding)
    print(f"Native WSL runtime prepared in {ROOT} with {len(relocated)} relocated public artifacts")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-package", required=True, type=Path)
    parser.add_argument("--redis-server", type=Path)
    arguments = parser.parse_args()
    prepare(arguments.runtime_package.resolve(strict=True), arguments.redis_server)


if __name__ == "__main__":
    main()
