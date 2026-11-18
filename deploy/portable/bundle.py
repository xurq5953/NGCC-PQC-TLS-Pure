"""Export public runtime bytes and source, never the originating machine's data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
# The existing provider embeds module filenames. Preserve its build ABI inside
# the appliance instead of patching TLS binaries or changing historical proofs.
APP = "/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS"
HOME = "/home/xurq"
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
DATA = f"{HOME}/.local/state/ngcc-pqfin/{PROJECT_ID}"
CACHE = f"{HOME}/.cache/ngcc-pqfin/{PROJECT_ID}"
SCHEMA = "ngcc-pure-portable-appliance-1"
SOURCE_DIRS = {"app", "applications", "benchmark", "contracts", "native", "profiles", "tools", "worker", "web", "deploy", "scripts", "ngcc-pilot", "tests", "docs"}
PLAN_FILES = {".plan/environment.lock.json", ".plan/project.json"}
REPORTS = ("build-report.json", "provider-build-report.json", "transport-build-report.json", "validation-report.json", "handshake-report.json", "application-report.json")
TLS_COMPONENTS = ("tls-reference-native", "tls-tongsuo", "tls-tongsuo-native", "tls-hitls")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_allowed(relative: str) -> bool:
    path = PurePosixPath(relative)
    if relative in PLAN_FILES or relative in {
        "pyproject.toml",
        "uv.lock",
        "uv.toml",
        "ruff.toml",
        "README.md",
        "README.en.md",
        "LICENSE",
        "AGENTS.md",
        "CLAUDE.md",
        "justfile",
        "install.sh",
        "experiment-portable.sh",
        "experiment.sh",
        "experiment.ps1",
        ".env.example",
        ".gitignore",
        ".gitattributes",
        ".dockerignore",
        "docker-compose.yml",
    }:
        return True
    if (
        relative.startswith((
            "applications/payment/",
            "docs/financial-business/",
            "docs/competition/",
            "tests/financial-business/",
            "app/business/pqc/bank_transport/",
            "app/business/pqc/business/",
            "app/business/pqc/domain/",
            "app/business/pqc/experiments/",
            "app/business/pqc/orchestration/",
            "web/src/features/legacy/",
        ))
        or relative == "app/business/pqc/legacy_entrypoint.py"
    ):
        return False
    if not path.parts or path.parts[0] not in SOURCE_DIRS:
        return False
    if any(
        part in {".git", ".venv", "node_modules", "__pycache__", ".runtime", "downloads", "upstream", "upstream-top10", "evidence", "public-runtime", "source", "extracted", "work"}
        for part in path.parts
    ):
        return False
    if "build" in path.parts and not relative.startswith("web/build/"):
        return False
    if path.suffix.lower() in {".pem", ".key", ".crt", ".sqlite3", ".db", ".log", ".so", ".zip"}:
        return False
    if path.name.startswith(".env"):
        return relative in {"web/.env", "web/.env.prod", "web/.env.test"}
    return True


def source_member(relative: str, compiled_native: set[str]) -> str:
    path = PurePosixPath(relative)
    if (
        relative.startswith(("native/", "tests/native/"))
        and not relative.startswith("native/ngcc/")
        and (path.suffix in {".c", ".h"} or path.name == "CMakeLists.txt")
        and relative not in compiled_native
    ):
        # NativeRunner checks the entire native C tree against its build proof.
        # New, separately built NIST/probe sources are development material;
        # placing them in the runtime tree would invalidate that frozen proof.
        return "development-sources/" + relative
    return "app/" + relative


def copy_file(source: Path, target: Path) -> None:
    if not source.is_file():
        raise RuntimeError(f"Required public artifact is missing: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target, follow_symlinks=True)
    target.chmod(0o755 if os.access(source, os.X_OK) else 0o644)


def public_prefix(source: Path, target: Path) -> None:
    # Resolve library symlinks to regular archive entries. No links may point
    # outside the two public installation prefixes.
    if not source.is_dir():
        raise RuntimeError(f"Required public runtime directory is missing: {source}")
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(source.resolve()):
            raise RuntimeError(f"Public prefix symlink escapes: {path}")
        if path.suffix in {".pem", ".key", ".crt"}:
            raise RuntimeError(f"Certificate/key unexpectedly present in public runtime: {path}")
        copy_file(path, target / path.relative_to(source))


def collect_notices(rows: list[dict], destination: Path, runtime_source: Path) -> None:
    """Retain official distribution notices without shipping multi-GB ZIPs."""
    origins = {}
    for row in rows:
        if row.get("module") and row.get("archive"):
            origins[row["archive"]] = row
    inventory = []
    for relative, row in sorted(origins.items()):
        archive = runtime_source / "ngcc-pilot" / relative
        if not archive.resolve().is_relative_to(runtime_source / "ngcc-pilot") or sha256(archive) != row["archive_sha256"]:
            raise RuntimeError(f"Official source archive changed: {relative}")
        notices = []
        with zipfile.ZipFile(archive) as source:
            for entry in source.infolist():
                name = PurePosixPath(entry.filename).name.lower()
                if entry.is_dir() or not name.startswith(("license", "licence", "copying", "notice", "copyright")) or entry.file_size > 2 * 1024 * 1024:
                    continue
                identifier = hashlib.sha256(entry.filename.encode()).hexdigest()[:16] + "-" + PurePosixPath(entry.filename).name
                target = destination / archive.name / identifier
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read(entry))
                notices.append({"source_member": entry.filename, "notice_file": target.relative_to(destination).as_posix()})
        inventory.append({"archive": relative, "sha256": row["archive_sha256"], "source_url": row.get("source_url"), "notices": notices})
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "origins.json").write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n")


def dependency_notices(destination: Path, runtime_source: Path) -> None:
    lock = json.loads((runtime_source / ".plan/environment.lock.json").read_text())
    required = {"openssl", "liboqs", "oqs-provider", "curl", "nginx", "pqmagic"}
    for dependency in lock["dependencies"]:
        if dependency["id"] not in required:
            continue
        checkout = runtime_source / ".runtime/upstream" / dependency["id"]
        commit = dependency["commit"]
        names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit], cwd=checkout, text=True).splitlines()
        copied = 0
        for name in names:
            if not PurePosixPath(name).name.lower().startswith(("license", "licence", "copying", "notice", "copyright")):
                continue
            contents = subprocess.check_output(["git", "show", commit + ":" + name], cwd=checkout)
            target = destination / "dependencies" / dependency["id"] / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
            copied += 1
        if not copied:
            raise RuntimeError(f"No original license notices found for {dependency['id']}")
    copy_file(runtime_source / ".runtime/tls-reference/sources/openssl/LICENSE.txt", destination / "reference-openssl/LICENSE.txt")


def additional_runtimes(context: Path, runtime_source: Path) -> None:
    """Ship every supported TLS backend, including headers/static client libraries."""
    application = context / "app"
    for component in TLS_COMPONENTS:
        relative = Path(".runtime") / component
        public_prefix(runtime_source / relative / "install", application / relative / "install")
        for name in (*REPORTS, "interop-report.json"):
            report = runtime_source / relative / name
            if not report.is_file():
                continue
            copy_file(report, application / relative / name)
            for artifact, expected in json.loads(report.read_text()).get("artifacts", {}).items():
                source = runtime_source / artifact
                if not source.resolve().is_relative_to(runtime_source) or source.suffix in {".pem", ".key", ".crt"} or sha256(source) != expected:
                    raise RuntimeError(f"TLS public artifact differs from its report: {artifact}")
                copy_file(source, application / artifact)
    for relative in (".runtime/nist/lib", ".runtime/ngcc/install"):
        public_prefix(runtime_source / relative, application / relative)
    for source in sorted((runtime_source / ".runtime/nist/sources").rglob("*")):
        if source.is_file():
            copy_file(source, context / "third-party-sources/nist" / source.relative_to(runtime_source / ".runtime/nist/sources"))
    for component, filename in (("tls-hitls", "openhitls-source.tar"), ("tls-tongsuo", "tongsuo-source.tar")):
        with tarfile.open(runtime_source / ".runtime" / component / filename) as archive:
            for member in archive:
                name = PurePosixPath(member.name)
                if not member.isfile() or member.size > 2 * 1024 * 1024 or not name.name.lower().startswith(("license", "licence", "copying", "notice", "copyright")):
                    continue
                if name.is_absolute() or ".." in name.parts:
                    raise RuntimeError("Unsafe third-party notice path")
                destination = context / "third-party-notices" / component / str(name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.extractfile(member).read())


def verify(context: Path, *, checksums: bool = True) -> dict:
    manifest = json.loads((context / "manifest.json").read_text())
    if manifest.get("schema") != SCHEMA or manifest.get("platform") != "linux/amd64":
        raise RuntimeError("Unsupported portable runtime manifest")
    expected = manifest["files"]
    actual = {p.relative_to(context).as_posix() for p in context.rglob("*") if p.is_file() and p.relative_to(context).as_posix() != "manifest.json"}
    if actual != set(expected):
        raise RuntimeError("Portable runtime inventory differs from its manifest")
    for name, digest in expected.items():
        path = context / name
        if path.is_symlink() or not path.resolve().is_relative_to(context.resolve()):
            raise RuntimeError(f"Unsafe portable runtime entry: {name}")
        if checksums and sha256(path) != digest:
            raise RuntimeError(f"Portable runtime checksum mismatch: {name}")
    return manifest


def extract(archive: Path, destination: Path, *, checksums: bool = True) -> dict:
    if destination.exists():
        raise RuntimeError("Extraction destination must not already exist")
    destination.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as source:
        for member in source.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise RuntimeError("Unsafe archive entry")
        source.extractall(destination, filter="data")
    return verify(destination, checksums=checksums)


def source_git(*args: str) -> bytes:
    command = ["git"]
    marker = ROOT / ".git"
    if marker.is_file():
        location = marker.read_text().removeprefix("gitdir: ").strip()
        if re.match(r"^[A-Za-z]:[/\\\\]", location):
            git_dir = subprocess.check_output(["wslpath", "-u", location], text=True).strip()
            command.extend(["--git-dir", git_dir, "--work-tree", str(ROOT)])
    return subprocess.check_output([*command, *args], cwd=ROOT)


def export(output: Path, *, allow_dirty: bool = False, frontend: Path | None = None, runtime_source: Path = Path(APP), native_cache: Path = Path(CACHE) / "native") -> Path:
    if os.name != "posix" or str(runtime_source.resolve()) != APP:
        raise RuntimeError("Use WSL/Linux with the verified public runtime at its original ABI path")
    runtime_source = runtime_source.resolve()
    status = source_git("status", "--porcelain")
    if status and not allow_dirty:
        raise RuntimeError("Commit source first, or explicitly use --allow-dirty for a local review bundle")
    if output.exists():
        raise RuntimeError("Output already exists; choose a new version directory")
    native_provenance = json.loads((native_cache / "build-provenance.json").read_text())
    native_sources = {}
    for relative, expected in native_provenance["sources"].items():
        name = PurePosixPath(relative)
        if name.is_absolute() or ".." in name.parts or (name.suffix not in {".c", ".h"} and name.name != "CMakeLists.txt"):
            raise RuntimeError(f"Unexpected native proof source: {relative}")
        candidate = ROOT / relative
        source = candidate if candidate.is_file() else runtime_source / relative
        if not source.resolve().is_relative_to(ROOT if source == candidate else runtime_source) or sha256(source) != expected:
            raise RuntimeError(f"Native build proof differs from current source: {relative}. Supply a matching --native-cache.")
        native_sources[relative] = source
    for name in ("pqfin-native", "pqfin-kem-native", "pqfin-aigis-native"):
        if sha256(native_cache / name) != native_provenance["binaries"].get(name):
            raise RuntimeError(f"Native executable differs from its build proof: {name}")
    context = output / "context"
    application = context / "app"
    application.mkdir(parents=True)
    supplementary = context / "development-sources"
    supplementary.mkdir()
    (supplementary / "README.txt").write_text("Supplementary build sources are kept outside the runtime native tree to preserve its original build proof.\n")
    names = source_git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")
    source_files = {}
    for name in sorted(set(names)):
        if name and source_allowed(name) and (ROOT / name).is_file():
            if (ROOT / name).stat().st_size > 8 * 1024 * 1024:
                raise RuntimeError(f"Unexpected large source file; archive raw evidence separately: {name}")
            member = source_member(name, set(native_provenance["sources"]))
            copy_file(ROOT / name, context / member)
            source_files[name] = member
    for relative in (".runtime/crypto/install", ".runtime/tls-reference/install"):
        public_prefix(runtime_source / relative, application / relative)
    for report in REPORTS:
        copy_file(runtime_source / ".runtime/tls-reference" / report, application / ".runtime/tls-reference" / report)
    copy_file(runtime_source / ".runtime/crypto/build-report.json", application / ".runtime/crypto/build-report.json")
    additional_runtimes(context, runtime_source)
    provider = json.loads((runtime_source / ".runtime/tls-reference/provider-build-report.json").read_text())
    for relative, digest in provider["artifacts"].items():
        source = runtime_source / relative
        if not source.resolve().is_relative_to(runtime_source) or sha256(source) != digest:
            raise RuntimeError(f"Reference provider artifact changed: {relative}")
        copy_file(source, application / relative)
    # Also include every registered primitive module, including algorithms which
    # are correctly unavailable for TLS; do not silently turn failures into PASS.
    from native.ngcc.registry import algorithms

    rows = algorithms()
    for row in rows:
        if row.get("module") and row.get("module_sha256"):
            source = runtime_source / "ngcc-pilot" / row["module"]
            if sha256(source) != row["module_sha256"]:
                raise RuntimeError(f"NGCC module checksum changed: {row['id']}")
            copy_file(source, application / "ngcc-pilot" / row["module"])
    collect_notices(rows, context / "third-party-notices", runtime_source)
    dependency_notices(context / "third-party-notices", runtime_source)
    for path in sorted(native_cache.glob("*")):
        if path.is_file() and (path.name.startswith("pqfin-") or path.name.endswith(".json")):
            copy_file(path, context / "native-cache" / path.name)
    for name in ("pqfin-native", "pqfin-kem-native", "pqfin-aigis-native", "build-provenance.json"):
        if not (context / "native-cache" / name).is_file():
            raise RuntimeError(f"Required native runtime artifact is missing: {name}")
    # The generic primitive runner verifies its C source closure at startup.
    # Include only the explicitly recorded public C/header files, not an
    # unrestricted upstream checkout or historical runtime data.
    provenance = json.loads((context / "native-cache/build-provenance.json").read_text())
    if provenance != native_provenance:
        raise RuntimeError("Native build provenance changed while exporting")
    for relative, source in native_sources.items():
        destination = application / relative
        copy_file(source, destination)
        if sha256(destination) != provenance["sources"][relative]:
            raise RuntimeError(f"Native proof source changed while exporting: {relative}")
        source_files[relative] = "app/" + relative
    for name in ("Dockerfile", "entrypoint.sh", "compose.yaml"):
        copy_file(ROOT / "deploy/portable" / name, context / name)
    if frontend is not None:
        if not (frontend / "index.html").is_file():
            raise RuntimeError("Prebuilt frontend must contain index.html")
        public_prefix(frontend, application / "web/dist")
    copy_file(ROOT / "docs/portable-deployment.md", context / "README-MAC.md")
    source_files["docs/portable-deployment.md"] = "README-MAC.md"
    files = {p.relative_to(context).as_posix(): sha256(p) for p in sorted(context.rglob("*")) if p.is_file()}
    source_digest = hashlib.sha256("".join(f"{name}\0{files[source_files[name]]}\n" for name in sorted(source_files)).encode()).hexdigest()
    validation = json.loads((application / ".runtime/tls-reference/validation-report.json").read_text())
    manifest = {
        "schema": SCHEMA,
        "platform": "linux/amd64",
        "abi_root": APP,
        "source_commit": source_git("rev-parse", "HEAD").decode().strip(),
        "dirty_source": bool(status),
        "source_sha256": source_digest,
        "files": files,
        "ngcc_module_count": sum(bool(row.get("module")) for row in rows),
        "tls_available_ids": validation.get("tls_available_ids", []),
        "contains_private_data": False,
        "runtime_components": ["crypto", "tls-reference", *TLS_COMPONENTS, "nist", "ngcc"],
        "transfer_qualification": "worker_real_tls_on_start",
        "prebuilt_frontend": frontend is not None,
    }
    (context / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify(context)
    archive = output / "ngcc-portable-linux-amd64.tar.gz"
    with tarfile.open(archive, "w:gz", compresslevel=6) as target:
        for path in sorted(context.rglob("*")):
            if path.is_file():
                target.add(path, arcname=path.relative_to(context).as_posix(), recursive=False)
    (output / "SHA256SUMS").write_text(f"{sha256(archive)}  {archive.name}\n")
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("export")
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--allow-dirty", action="store_true")
    create.add_argument("--frontend", type=Path)
    create.add_argument("--native-cache", type=Path, default=Path(CACHE) / "native")
    create.add_argument("--runtime-source", type=Path, default=Path(APP))
    check = sub.add_parser("verify")
    check.add_argument("context", type=Path)
    check.add_argument("--checksums", action=argparse.BooleanOptionalAction, default=True)
    unpack = sub.add_parser("extract")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("destination", type=Path)
    unpack.add_argument("--checksums", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    if args.command == "export":
        print(export(args.output.resolve(), allow_dirty=args.allow_dirty, frontend=args.frontend, runtime_source=args.runtime_source, native_cache=args.native_cache))
    elif args.command == "extract":
        print(json.dumps(extract(args.archive, args.destination, checksums=args.checksums)))
    else:
        manifest = verify(args.context, checksums=args.checksums)
        print(json.dumps({key: value for key, value in manifest.items() if key != "files"}))


if __name__ == "__main__":
    main()
