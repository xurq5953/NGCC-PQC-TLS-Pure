"""P10 mandatory gates with private originals and sanitized evidence mirrors."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import mmap
import os
import re
import stat
import tarfile
import traceback
from pathlib import Path, PurePosixPath
from typing import Any, Callable

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
GATE_RE = re.compile(r"P10-G0[1-6]\Z")
RUN_RE = re.compile(r"[0-9]{8}T[0-9]{6}-[0-9a-f]{12}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
PRESERVED_PORTS = (16379, 19999, 19527, 18443, 19443)
_PRIVATE_MODE = 0o600
_MAX_GATE_ARTIFACT = 8 * 1024 * 1024

# Keep this fixed source inventory in sync with the reviewed G06 package
# allowlist generator. The roots are deliberately bounded: no repository-wide
# walk, private runtime, generated frontend output, user data, or upstream
# checkout is admitted by this completeness check.
_G06_SOURCE_ROOTS = (
    "app",
    "contracts/v1",
    "deploy/phase1",
    "deploy/pqfin-tls",
    "deploy/pqfin-base/crypto",
    "deploy/pqfin-base/tls",
    "migrations",
    "native",
    "profiles/tls",
    "scripts/bootstrap",
    "tests/native",
    "tools",
    "web/build",
    "web/packages",
    "web/public",
    "web/src",
    "worker",
)
_G06_SOURCE_SUFFIXES = frozenset({
    ".c",
    ".cc",
    ".cpp",
    ".css",
    ".h",
    ".hpp",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".md",
    ".mjs",
    ".py",
    ".rst",
    ".scss",
    ".sh",
    ".sql",
    ".jpeg",
    ".jpg",
    ".png",
    ".svg",
    ".template",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".vue",
    ".yaml",
    ".yml",
    ".webmanifest",
    ".xml",
})
_G06_SOURCE_BASENAMES = frozenset({"CMakeLists.txt", "Justfile", "Makefile"})
_G06_DENIED_SOURCE_PARTS = frozenset({
    ".env",
    ".git",
    ".plan",
    ".pytest_cache",
    ".ruff_cache",
    ".runtime",
    ".venv",
    "__pycache__",
    "cache",
    "coverage",
    "database",
    "dist",
    "dist-ssr",
    "logs",
    "node_modules",
    "playwright-report",
    "private",
    "secrets",
    "test-results",
    "uploads",
})
_G06_DENIED_SOURCE_SUFFIXES = frozenset({
    ".cer",
    ".crt",
    ".csr",
    ".db",
    ".der",
    ".eot",
    ".font",
    ".jks",
    ".key",
    ".otf",
    ".p12",
    ".p7b",
    ".p7c",
    ".pem",
    ".pfx",
    ".sqlite",
    ".sqlite3",
    ".ttf",
    ".woff",
    ".woff2",
})
_G06_SOURCE_FILES = (
    "Plan/plan_index.json",
    "Plan/tools/route_plan.py",
    "README.md",
    "README.en.md",
    "justfile",
    "pyproject.toml",
    "run.py",
    "uv.toml",
    "uv.lock",
    "deploy/phase1/Justfile",
    "deploy/phase1/__init__.py",
    "deploy/phase1/cli.py",
    "deploy/phase1/entrypoint.py",
    "deploy/phase1/run.sh",
    "deploy/phase1/web.conf.template",
    "deploy/phase1/worker.py",
    "deploy/pqfin-tls/bank_runtime.py",
    "deploy/pqfin-tls/nginx.conf.template",
    "tests/__init__.py",
    "tests/phase1/__init__.py",
    "tests/phase1/test_p10_startup.py",
    "tests/phase1/p10_startup_probe.py",
    "tests/ui/pqc/__init__.py",
    "tests/ui/pqc/browser_fonts.py",
    "tests/ui/pqc/runtime.py",
    "web/index.html",
    "web/README.md",
    "web/README.en_US.md",
    "web/.editorconfig",
    "web/.oxfmtrc.json",
    "web/.oxlintrc.json",
    "web/eslint.config.js",
    "web/package.json",
    "web/pnpm-lock.yaml",
    "web/pnpm-workspace.yaml",
    "web/src/assets/imgs/soybean.jpg",
    "web/tsconfig.json",
    "web/uno.config.ts",
    "web/vite.config.ts",
)
_G06_LICENSE_FILES = (
    "LICENSE",
    "web/LICENSE",
    "deploy/pqfin-base/licenses/curl-COPYING",
    "deploy/pqfin-base/licenses/just-LICENSE",
    "deploy/pqfin-base/licenses/liboqs-LICENSE.txt",
    "deploy/pqfin-base/licenses/nginx-LICENSE",
    "deploy/pqfin-base/licenses/node-LICENSE",
    "deploy/pqfin-base/licenses/openssl-LICENSE.txt",
    "deploy/pqfin-base/licenses/oqs-provider-LICENSE.txt",
    "deploy/phase1/licenses/pqmagic-LICENSE.txt",
    "deploy/pqfin-base/licenses/pnpm-LICENSE",
    "deploy/pqfin-base/licenses/python-LICENSE.txt",
    "deploy/pqfin-base/licenses/redis-COPYING",
    "deploy/pqfin-base/licenses/uv-LICENSE-APACHE",
    "deploy/pqfin-base/licenses/uv-LICENSE-MIT",
)
_G06_EXECUTABLE_PACKAGE_FILES = frozenset({
    "deploy/phase1/public-runtime/crypto/bin/openssl",
    "deploy/phase1/public-runtime/crypto/bin/curl",
    "deploy/phase1/public-runtime/crypto/sbin/nginx",
    "deploy/phase1/public-runtime/native/bin/pqfin-native",
    "deploy/phase1/public-runtime/native/bin/pqfin-aigis-native",
    "deploy/phase1/public-runtime/native/bin/pqfin-kem-native",
})


def _repo_root() -> Path:
    from profiles.tls import gateway

    root = Path(gateway.ROOT)
    if root.is_symlink() or root.resolve(strict=True) != root:
        raise RuntimeError("fixed P10 repository root is not canonical")
    project = json.loads((root / ".plan/project.json").read_text(encoding="utf-8"))
    if project.get("project_id") != PROJECT_ID:
        raise RuntimeError("fixed P10 project identity changed")
    return root


def _gate_checks_class():
    return _release_module("runtime").GateChecks


def _route_module(root: Path):
    path = root / "Plan/tools/route_plan.py"
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("fixed read-only route checker is not canonical")
    spec = importlib.util.spec_from_file_location("_p10_read_only_route_plan", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("fixed read-only route checker is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _strict_json(raw: bytes, *, maximum: int = _MAX_GATE_ARTIFACT) -> Any:
    if len(raw) > maximum:
        raise ValueError("bounded P10 JSON input exceeded its limit")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate P10 JSON member")
            result[key] = value
        return result

    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=pairs,
        parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("nonfinite JSON")),
    )


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _source_metadata_sha256(value: Any) -> str:
    """Match the package generator's UTF-8 hash for Iconify source metadata."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _read_regular(path: Path, *, maximum: int = _MAX_GATE_ARTIFACT) -> bytes:
    before = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
        raise RuntimeError("fixed P10 input is not a bounded regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise RuntimeError("fixed P10 input changed while opening")
        chunks = bytearray()
        while block := os.read(fd, min(1024 * 1024, maximum + 1 - len(chunks))):
            chunks.extend(block)
            if len(chunks) > maximum:
                raise RuntimeError("fixed P10 input exceeded its bound")
        return bytes(chunks)
    finally:
        os.close(fd)


def _sha_regular(path: Path, *, maximum: int = 4 * 1024 * 1024 * 1024) -> str:
    before = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
        raise RuntimeError("fixed P10 package is not a bounded regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    digest = hashlib.sha256()
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino, opened.st_size) != (before.st_dev, before.st_ino, before.st_size):
            raise RuntimeError("fixed P10 package changed while opening")
        total = 0
        while block := os.read(fd, 1024 * 1024):
            total += len(block)
            if total > maximum:
                raise RuntimeError("fixed P10 package exceeded its hash bound")
            digest.update(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, total):
            raise RuntimeError("fixed P10 package changed while hashing")
        return digest.hexdigest()
    finally:
        os.close(fd)


def _private_json(path: Path, value: Any, *, create_only: bool = True) -> None:
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
    if len(raw) > _MAX_GATE_ARTIFACT:
        raise RuntimeError("P10 gate summary exceeded its fixed output bound")
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    flags |= os.O_EXCL if create_only else os.O_TRUNC
    fd = os.open(path, flags, _PRIVATE_MODE)
    try:
        os.fchmod(fd, _PRIVATE_MODE)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != _PRIVATE_MODE:
            raise RuntimeError("P10 gate output is outside the private regular-file policy")
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _run_id() -> str:
    value = os.environ.get("PLAN_GATE_RUN_ID", "")
    if not RUN_RE.fullmatch(value):
        raise RuntimeError("P10 gate runner did not provide its fixed run ID")
    return value


def _ensure_private_directory(path: Path) -> None:
    created = False
    try:
        os.mkdir(path, 0o700)
        created = True
    except FileExistsError:
        pass
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private P10 evidence directory is not canonical")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    try:
        if created:
            os.fchmod(fd, 0o700)
        info = os.fstat(fd)
        current = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError("private P10 evidence directory is not owned mode 0700")
    finally:
        os.close(fd)


def _private_evidence_dir(root: Path) -> Path:
    from profiles.tls import gateway

    runtime = Path(gateway.RUNTIME)
    if Path(gateway.ROOT).resolve(strict=True) != root or runtime.is_symlink() or runtime.resolve(strict=True) != runtime or not runtime.is_dir():
        raise RuntimeError("fixed P10 private evidence runtime root is unavailable or noncanonical")
    evidence_root = runtime / "p10-evidence"
    _ensure_private_directory(evidence_root)
    run_dir = evidence_root / _run_id()
    _ensure_private_directory(run_dir)
    return run_dir


def _private_evidence_path(root: Path, name: str) -> Path:
    if not re.fullmatch(r"P10-G0[1-6]-[a-z0-9-]+(?:\.json|\.tar\.gz)", name):
        raise ValueError("private P10 evidence filename is outside the fixed schema")
    directory = _private_evidence_dir(root)
    path = directory / name
    if path.parent != directory or path.is_symlink():
        raise RuntimeError("private P10 evidence file path is not a direct child of the fixed run directory")
    return path


def _private_evidence_file_info(root: Path, path: Path, *, maximum: int) -> os.stat_result:
    directory = _private_evidence_dir(root)
    if path.parent != directory or path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private P10 evidence file is outside its canonical run directory")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != _PRIVATE_MODE or info.st_size > maximum:
        raise RuntimeError("private P10 evidence file is not a bounded owner-only regular file")
    return info


def _read_private_evidence(root: Path, name: str, *, maximum: int = _MAX_GATE_ARTIFACT) -> bytes:
    path = _private_evidence_path(root, name)
    before = _private_evidence_file_info(root, path, maximum=maximum)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if (
            not stat.S_ISREG(opened.st_mode)
            or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
            or stat.S_IMODE(opened.st_mode) != _PRIVATE_MODE
        ):
            raise RuntimeError("private P10 evidence file changed while opening")
        content = bytearray()
        while block := os.read(fd, min(1024 * 1024, maximum + 1 - len(content))):
            content.extend(block)
            if len(content) > maximum:
                raise RuntimeError("private P10 evidence file exceeded its fixed size limit")
        after = os.fstat(fd)
        current = path.lstat()
        if (
            (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, len(content))
            or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
            or not stat.S_ISREG(current.st_mode)
            or current.st_uid != os.getuid()
            or current.st_nlink != 1
            or stat.S_IMODE(current.st_mode) != _PRIVATE_MODE
        ):
            raise RuntimeError("private P10 evidence file changed while reading")
        return bytes(content)
    finally:
        os.close(fd)


def _published_raw_path(root: Path, name: str) -> Path:
    if not re.fullmatch(r"P10-G0[1-6]-[a-z0-9-]+(?:\.json|\.tar\.gz)", name):
        raise ValueError("published P10 evidence filename is outside the fixed schema")
    directory = _raw_dir(root)
    path = directory / name
    if path.parent != directory or path.is_symlink():
        raise RuntimeError("published P10 evidence path is not a direct child of the fixed raw run directory")
    return path


def _publish_bytes(root: Path, name: str, raw: bytes) -> dict[str, Any]:
    if not isinstance(raw, bytes) or len(raw) > _MAX_GATE_ARTIFACT or _has_private_material(raw):
        raise RuntimeError("only bounded, sanitized P10 evidence bytes may be published to repository raw evidence")
    path = _published_raw_path(root, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid() or opened.st_nlink != 1:
            raise RuntimeError("published P10 evidence copy is not a current-owner single-link regular file")
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise RuntimeError("short write while publishing P10 evidence copy")
            view = view[written:]
        os.fsync(fd)
        after = os.fstat(fd)
        current = path.lstat()
        if (
            (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
            or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
            or not stat.S_ISREG(current.st_mode)
            or current.st_uid != os.getuid()
            or current.st_nlink != 1
            or after.st_size != len(raw)
            or path.resolve(strict=True) != path
        ):
            raise RuntimeError("published P10 evidence copy failed its path, inode, owner, link, or size check")
    finally:
        os.close(fd)
    source_sha = hashlib.sha256(raw).hexdigest()
    published_sha = _sha_regular(path, maximum=_MAX_GATE_ARTIFACT)
    published_info = path.lstat()
    if (
        published_sha != source_sha
        or (published_info.st_dev, published_info.st_ino) != (opened.st_dev, opened.st_ino)
        or published_info.st_uid != os.getuid()
        or published_info.st_nlink != 1
        or not stat.S_ISREG(published_info.st_mode)
        or path.resolve(strict=True) != path
    ):
        raise RuntimeError("published P10 evidence copy differs from its private original bytes")
    return {"path": path.relative_to(root).as_posix(), "sha256": published_sha, "bytes": len(raw)}


def _publish_private_file(root: Path, name: str, *, maximum: int = 4 * 1024 * 1024 * 1024) -> dict[str, Any]:
    source = _private_evidence_path(root, name)
    before = _private_evidence_file_info(root, source, maximum=maximum)
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    destination = _published_raw_path(root, name)
    destination_fd = -1
    source_digest = hashlib.sha256()
    copied = 0
    try:
        source_info = os.fstat(source_fd)
        if (
            (source_info.st_dev, source_info.st_ino) != (before.st_dev, before.st_ino)
            or source_info.st_uid != os.getuid()
            or source_info.st_nlink != 1
            or stat.S_IMODE(source_info.st_mode) != _PRIVATE_MODE
        ):
            raise RuntimeError("private P10 package changed before publishing")
        destination_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
        destination_info = os.fstat(destination_fd)
        if not stat.S_ISREG(destination_info.st_mode) or destination_info.st_uid != os.getuid() or destination_info.st_nlink != 1:
            raise RuntimeError("published P10 package is not a current-owner single-link regular file")
        while block := os.read(source_fd, 1024 * 1024):
            copied += len(block)
            if copied > maximum:
                raise RuntimeError("private P10 package exceeded its copy limit")
            source_digest.update(block)
            view = memoryview(block)
            while view:
                written = os.write(destination_fd, view)
                if written <= 0:
                    raise RuntimeError("short write while publishing P10 package copy")
                view = view[written:]
        os.fsync(destination_fd)
        source_after = os.fstat(source_fd)
        source_current = source.lstat()
        destination_after = os.fstat(destination_fd)
        current = destination.lstat()
        if (
            (source_after.st_dev, source_after.st_ino, source_after.st_size) != (source_info.st_dev, source_info.st_ino, copied)
            or not stat.S_ISREG(source_after.st_mode)
            or source_after.st_uid != os.getuid()
            or source_after.st_nlink != 1
            or stat.S_IMODE(source_after.st_mode) != _PRIVATE_MODE
            or (source_current.st_dev, source_current.st_ino, source_current.st_size) != (source_info.st_dev, source_info.st_ino, copied)
            or not stat.S_ISREG(source_current.st_mode)
            or source_current.st_uid != os.getuid()
            or source_current.st_nlink != 1
            or stat.S_IMODE(source_current.st_mode) != _PRIVATE_MODE
            or source.resolve(strict=True) != source
            or (destination_after.st_dev, destination_after.st_ino) != (destination_info.st_dev, destination_info.st_ino)
            or (current.st_dev, current.st_ino) != (destination_info.st_dev, destination_info.st_ino)
            or not stat.S_ISREG(current.st_mode)
            or current.st_uid != os.getuid()
            or current.st_nlink != 1
            or destination_after.st_size != copied
            or destination.resolve(strict=True) != destination
        ):
            raise RuntimeError("published P10 package failed its path, inode, owner, link, or size check")
    finally:
        os.close(source_fd)
        if destination_fd >= 0:
            os.close(destination_fd)
    source_sha = source_digest.hexdigest()
    published_sha = _sha_regular(destination, maximum=maximum)
    published_info = destination.lstat()
    if (
        published_sha != source_sha
        or (published_info.st_dev, published_info.st_ino) != (destination_info.st_dev, destination_info.st_ino)
        or published_info.st_uid != os.getuid()
        or published_info.st_nlink != 1
        or not stat.S_ISREG(published_info.st_mode)
        or destination.resolve(strict=True) != destination
    ):
        raise RuntimeError("published P10 package copy differs from the private original SHA-256")
    return {"path": destination.relative_to(root).as_posix(), "sha256": published_sha, "bytes": copied}


def _raw_dir(root: Path) -> Path:
    path = root / ".plan/evidence/raw/P10" / _run_id()
    if path.is_symlink() or path.resolve(strict=True) != path or not path.is_dir():
        raise RuntimeError("P10 gate raw evidence directory is not the runner-owned canonical directory")
    return path


def _write_artifact(root: Path, name: str, value: Any) -> str:
    if not re.fullmatch(r"P10-G0[1-6]-[a-z0-9-]+\.json", name):
        raise ValueError("P10 raw artifact filename is outside the fixed schema")
    private_path = _private_evidence_path(root, name)
    _private_json(private_path, value)
    raw = _read_private_evidence(root, name)
    published = _publish_bytes(root, name, raw)
    if published["sha256"] != hashlib.sha256(raw).hexdigest():
        raise RuntimeError("published P10 gate artifact differs from its private original")
    return published["path"]


def _exception_diagnostic(error: BaseException, root: Path) -> dict[str, Any]:
    """Keep useful failure locations without copying exception text or locals."""
    frames = []
    for frame in traceback.extract_tb(error.__traceback__)[-20:]:
        filename = Path(frame.filename)
        try:
            shown_file = filename.relative_to(root).as_posix() if filename.is_absolute() else filename.name
        except ValueError:
            shown_file = filename.name
        frames.append({"file": shown_file, "function": frame.name, "line": frame.lineno})
    return {"exception_type": type(error).__name__, "frames": frames}


def _guard(
    checks,
    label: str,
    action: Callable[[], Any],
    *,
    diagnostics: list[dict[str, Any]] | None = None,
    root: Path | None = None,
) -> Any:
    try:
        return action()
    except Exception as error:
        if diagnostics is not None and root is not None:
            diagnostics.append({"operation": label, **_exception_diagnostic(error, root)})
        checks.check(False, label)
        return None


def _write_diagnostic_artifact(root: Path, gate: str, diagnostics: list[dict[str, Any]], checks) -> str | None:
    if not diagnostics:
        return None
    try:
        return _write_artifact(
            root,
            f"{gate}-diagnostics.json",
            {
                "schema": "P10_PRIVATE_FAILURE_DIAGNOSTICS_1",
                "project_id": PROJECT_ID,
                "gate_id": gate,
                "diagnostics": diagnostics,
                "exception_messages_included": False,
                "traceback_locals_included": False,
                "formal_p10_pass": False,
            },
        )
    except Exception:
        checks.check(False, "private exception-location diagnostics are safely retained")
        return None


def _release_module(name: str):
    if name not in {"acceptance", "acceptance_actions", "assets", "config", "lifecycle", "manager", "namespace", "package_material", "runtime"}:
        raise ValueError("unapproved fixed P10 release module")
    return __import__(f"deploy.phase1.{name}", fromlist=[name])


def _profile_paths(profile: str) -> dict[str, Any]:
    if profile not in {"main", "clean"}:
        raise ValueError("P10 profile is outside the fixed pair")
    config = _release_module("config")
    old = os.environ.get("PQFIN_DEMO_PROFILE")
    os.environ["PQFIN_DEMO_PROFILE"] = profile
    try:
        value = config.profile_paths(profile)
    finally:
        if old is None:
            os.environ.pop("PQFIN_DEMO_PROFILE", None)
        else:
            os.environ["PQFIN_DEMO_PROFILE"] = old
    expected = {
        "profile_id": profile,
        "project_id": PROJECT_ID,
        "runtime_root": value.get("runtime_root"),
        "framework_root": value.get("framework_root"),
        "application": value.get("runtime_root") / f"application-p10-{profile}",
        "database": value.get("runtime_root") / f"application-p10-{profile}" / "application.sqlite3",
        "runs": value.get("runtime_root") / f"runs-p10-{profile}",
        "redis_database": 12 if profile == "main" else 13,
    }
    if value != expected:
        raise RuntimeError("closed P10 profile mapping differs from the reviewed layout")
    return value


def _listener_baseline() -> dict[str, list[dict[str, Any]]]:
    namespace = _release_module("namespace")
    _gateway, lifecycle = namespace._runtime_modules()
    first = namespace._listener_identities(lifecycle, PRESERVED_PORTS)
    second = namespace._listener_identities(lifecycle, PRESERVED_PORTS)
    if first != second or any(len(first[str(port)]) < 1 for port in PRESERVED_PORTS):
        raise RuntimeError("original project listener identity baseline is not stable")
    return first


def _save_health_record(root: Path, profile: str = "main") -> dict[str, Any]:
    acceptance = _release_module("acceptance")
    paths = _profile_paths(profile)
    record = acceptance._read_health_record(paths)
    if not isinstance(record, dict) or record.get("state") != "READY" or len(record.get("runs", [])) != 2:
        raise RuntimeError("real health action did not persist both completed TLS Runs")
    return record


def gate_g01():
    checks = _gate_checks_class()("P10-G01")
    root = _repo_root()
    router = _route_module(root)
    index = router.read_json(root / "Plan/plan_index.json")
    project = router.read_json(root / ".plan/project.json")
    checks.equal(project.get("project_id"), PROJECT_ID, "project identity is the frozen P10 project")
    checks.equal(index.get("pack_version"), "1.0.0", "plan index uses the frozen contract pack")
    plans = {item["id"]: item for item in index.get("plans", []) if isinstance(item, dict) and isinstance(item.get("id"), str)}
    p10 = plans.get("P10")
    checks.require(p10 is not None, "P10 exists in the current plan index")
    checks.equal(p10.get("depends_on"), ["P08", "P09"], "P10 has exactly the frozen P08 and P09 hard dependencies")
    scope_map = router.read_json(root / ".plan/repo-map.json").get("scopes", {})
    release_scope = scope_map.get("release", [])
    checks.check("deploy/phase1" in release_scope and "docs/phase1" in release_scope, "release scope covers the release package and operator documentation")
    try:
        snapshot = router.snapshot_for_plan(root, p10, index)
        checks.check(all(snapshot[key].get("present_files", 0) > 0 for key in p10.get("scope_keys", [])), "all release source scopes have current tracked files")
        checks.check(snapshot.get("_gate_registration", {}).get("present_files", 0) > 0, "P10 gate registration is present in the current source snapshot")
    except Exception:
        snapshot = None
        checks.check(False, "current P10 source snapshot is computable from the frozen repo map")

    inspected = router.inspect(root, index)
    states = {item.get("id"): item for item in inspected.get("plans", []) if isinstance(item, dict)}
    prior: dict[str, str] = {}
    for number in range(1, 10):
        plan_id = f"P{number:02d}"
        item = states.get(plan_id, {})
        state = item.get("status")
        prior[plan_id] = str(state)
        checks.equal(state, "PASS", f"current {plan_id} evidence and its scoped source/artifact hashes are valid")

    prior_hashes: dict[str, str] = {}
    for number in range(1, 10):
        path = root / f".plan/evidence/P{number:02d}.json"
        if path.is_file() and not path.is_symlink():
            prior_hashes[path.stem] = router.sha_file(path)
        else:
            checks.check(False, f"current P{number:02d} evidence file is a regular file")
    lock_path = root / ".plan/environment.lock.json"
    lock = router.read_json(lock_path)
    checks.equal(lock.get("project_id"), PROJECT_ID, "environment lock is bound to the frozen project")
    checks.equal(lock.get("status"), "FROZEN", "environment and dependency locks are frozen")
    checks.check(isinstance(lock.get("native_artifact_sha256"), dict) and bool(lock["native_artifact_sha256"]), "locked native artifact provenance is recorded")
    checks.check((root / "Plan/P10_部署固化与最终验收.md").is_file(), "the P10 operator plan source is present")

    artifact = {
        "schema": "P10_G01_SOURCE_FRESHNESS_1",
        "project_id": PROJECT_ID,
        "pack_version": "1.0.0",
        "current_prior_status": prior,
        "prior_evidence_sha256": prior_hashes,
        "environment_lock_sha256": router.sha_file(lock_path),
        "p10_source_snapshot": snapshot,
        "route_inspector_warning": "matching evidence is not a proof of correctness",
        "formal_p10_pass": False,
    }
    path = _guard(checks, "post-freeze P10 freshness artifact is safely retained", lambda: _write_artifact(root, "P10-G01-freshness.json", artifact))
    checks.check(path is not None, "post-freeze P10 freshness artifact was recorded")
    return checks.report(artifacts=[] if path is None else [path])


def gate_g02():
    checks = _gate_checks_class()("P10-G02")
    root = _repo_root()
    if Path.cwd().resolve(strict=True) != root:
        checks.check(False, "lifecycle gate runs only from the bound repository root")
        return checks.report()
    baseline = _guard(checks, "original service listener identities are stable before P10 start", _listener_baseline)
    if baseline is None:
        return checks.report()

    manager = _release_module("manager")
    acceptance = _release_module("acceptance")
    control = manager.MARKER
    checks.check(not control.exists() and not control.is_symlink() and not manager.SOCKET.exists() and not manager.SOCKET.is_symlink(), "no prior P10 owner is reused or stopped by G02")
    if control.exists() or control.is_symlink() or manager.SOCKET.exists() or manager.SOCKET.is_symlink():
        return checks.report()

    own_identity: dict[str, Any] | None = None
    first_record: dict[str, Any] | None = None
    report_artifact = None
    diagnostics: list[dict[str, Any]] = []
    try:
        started = manager.start("main")
        owner = manager._read_manager_owner()
        own_identity = dict(owner["owner_identity"])
        checks.check(started.get("status") == "running" and started.get("profile_id") == "main", "owned main release services start through the fixed manager")
        checks.check(manager.request("status").get("api") == "running" and manager.request("status").get("tls") == "running", "owned API and P05 TLS gateway are healthy after start")
        checks.check(_listener_baseline() == baseline, "P10 start preserves all five pre-existing project listener identities")

        healthy_before = manager.request("health-check")
        checks.check(healthy_before.get("status") == "SAFE" and healthy_before.get("profile_id") == "main", "real authenticated health action completes for main profile")
        first_record = _save_health_record(root)
        first_ids = [item["run_id"] for item in first_record["runs"]]
        checks.check(
            len(set(first_ids)) == 2 and {item["tls_profile_id"] for item in first_record["runs"]} == {"tls-classical-v1", "tls-hybrid-v1"},
            "real health action completes both TLS profiles on distinct Runs",
        )

        paths = _profile_paths("main")
        token = acceptance._login(paths, acceptance.Checks())
        active_id = None
        try:
            caps = acceptance._data(acceptance._api_request("GET", "/api/v1/business/pqc/v1/capabilities", token=token))
            triple = acceptance._capability(caps, "ecdsa", "p256-sha256")
            draft = acceptance._data(
                acceptance._api_request(
                    "POST",
                    "/api/v1/business/pqc/v1/datasets/generate",
                    body={"n": 1000, "seed": 0xA10A020},
                    token=token,
                )
            )
            dataset_id = acceptance._canonical_uuid(draft.get("dataset_id"))
            checks.check(draft.get("state") == "DRAFT" and len(draft.get("items", [])) == 1000, "authenticated control API creates the one real 1000-item cancel probe Dataset")
            frozen = acceptance._data(acceptance._api_request("POST", f"/api/v1/business/pqc/v1/datasets/{dataset_id}/freeze", token=token))
            checks.check(
                frozen.get("state") == "FROZEN" and frozen.get("dataset_id") == dataset_id and SHA_RE.fullmatch(str(frozen.get("dataset_digest", ""))) is not None,
                "cancel probe Dataset is frozen by the real API",
            )
            created = acceptance._data(
                acceptance._api_request(
                    "POST",
                    "/api/v1/business/pqc/v1/runs",
                    body={
                        "datasetId": dataset_id,
                        "algorithm": triple,
                        "tlsProfileId": "tls-classical-v1",
                        "packetSize": 100,
                    },
                    token=token,
                )
            )
            active_id = acceptance._canonical_uuid(created.get("run_id"))
            checks.check(created.get("state") in acceptance.NONTERMINAL_STATES, "real API acknowledges the exact cancel-probe Run as nonterminal before cancellation")
        finally:
            token = ""

        stopped = manager.request("prepare-stop")
        checks.check(stopped.get("status") == "SAFE" and stopped.get("safe_to_stop") is True, "manager prepare-stop cancels and awaits every exact owned nonterminal Run")
        checks.check(stopped.get("run_ids") == [active_id] and stopped.get("cancelled_or_observed_run_count") == 1, "prepare-stop selected only the exact authenticated 1000-item Run")
        checks.check(
            "CANCELLED" in stopped.get("terminal_states", [])
            and set(stopped.get("terminal_states", [])) <= acceptance.TERMINAL_STATES
            and stopped.get("api_cancellation_via_authenticated_route") is True,
            "the real Run reaches CANCELLED through the authenticated cancel route",
        )

        stopped_services = manager.request("stop-demo")
        checks.check(stopped_services.get("status") == "stopped", "first exact P10 stop completes")
        checks.check(_listener_baseline() == baseline, "first P10 stop preserves all five pre-existing project listener identities")
        restarted = manager.start("main")
        owner = manager._read_manager_owner()
        own_identity = dict(owner["owner_identity"])
        checks.check(restarted.get("status") == "running" and restarted.get("profile_id") == "main", "same main profile restarts under a new exact owner")
        history = manager.request("health-check")
        second_record = _save_health_record(root)
        checks.check(history.get("status") == "SAFE" and history.get("history_checked") is True, "restarted application reads existing authenticated Run history")
        checks.check(second_record == first_record, "both result fingerprints and the Dataset digest are byte-stable across stop/restart")
        checks.check(
            history.get("run_ids") == first_ids and history.get("dataset_id") == first_record.get("dataset_id") and history.get("dataset_digest") == first_record.get("dataset_digest"),
            "restart preserves the same two Run IDs and frozen Dataset identity",
        )
        checks.check(_listener_baseline() == baseline, "restart preserves all five pre-existing project listener identities")
        report_artifact = _write_artifact(
            root,
            "P10-G02-restart.json",
            {
                "schema": "P10_G02_RESTART_1",
                "project_id": PROJECT_ID,
                "profile_id": "main",
                "health_run_ids": first_ids,
                "dataset_id": first_record["dataset_id"],
                "dataset_digest": first_record["dataset_digest"],
                "result_sha256": {item["run_id"]: item["result_sha256"] for item in first_record["runs"]},
                "cancelled_1000_run_id": active_id,
                "cancelled_terminal_states": stopped.get("terminal_states", []),
                "baseline_listener_identities": baseline,
                "formal_p10_pass": False,
            },
        )
    except Exception as error:
        diagnostics.append({"operation": "owned start/health/cancel/stop/restart", **_exception_diagnostic(error, root)})
        checks.check(False, "the real owned start/health/cancel/stop/restart sequence completed without error")
    finally:
        # A passing G02 deliberately leaves its exact main manager alive for
        # the next namespace gate. Any failed/incomplete G02 stops only this
        # unchanged owner; it never recovers or signals a foreign one.
        try:
            preserve_main = report_artifact is not None and not checks.failures
            if own_identity is not None and manager.MARKER.exists():
                current_owner = manager._read_manager_owner()
                if current_owner.get("owner_identity") == own_identity and current_owner.get("profile_id") == "main":
                    status = manager.request("status")
                    checks.check(status.get("status") == "running" and status.get("profile_id") == "main", "the restored main manager remains healthy for the following namespace gate")
                    checks.check(_listener_baseline() == baseline, "G02 completed with the original project listener identities unchanged")
                    preserve_main = preserve_main and not checks.failures
                    if not preserve_main:
                        stopped = manager.request("stop-demo")
                        checks.check(stopped.get("status") == "stopped", "failed G02 cleanup stops only its unchanged owned main manager")
                else:
                    checks.check(False, "cleanup refused a P10 manager whose full identity differs from this gate's owner")
            elif not preserve_main:
                checks.check(not manager.MARKER.exists() and not manager.SOCKET.exists(), "failed G02 leaves no owned manager control artifacts")
            checks.check(_listener_baseline() == baseline, "G02 leaves the original project listener identities unchanged")
        except Exception as error:
            diagnostics.append({"operation": "owned manager cleanup and listener recheck", **_exception_diagnostic(error, root)})
            checks.check(False, "G02 cleanup and preserved-listener recheck completed safely")
    diagnostic_artifact = _write_diagnostic_artifact(root, "P10-G02", diagnostics, checks)
    artifacts = [item for item in (report_artifact, diagnostic_artifact) if item is not None]
    return checks.report(artifacts=artifacts)


def gate_g03():
    checks = _gate_checks_class()("P10-G03")
    root = _repo_root()
    diagnostics: list[dict[str, Any]] = []
    observed = _guard(
        checks,
        "one fixed no-egress namespace demo returns a sanitized observation",
        lambda: _release_module("namespace").run_offline_demo(),
        diagnostics=diagnostics,
        root=root,
    )
    artifact = None
    if observed is not None:
        child = observed.get("child_report")
        demo = child.get("demo") if isinstance(child, dict) else None
        projection = demo.get("g04_projection") if isinstance(demo, dict) else None
        projection_sha256 = demo.get("g04_projection_sha256") if isinstance(demo, dict) else None
        checks.check(
            observed.get("status") == "OBSERVED" and observed.get("formal_p10_pass") is False and observed.get("observations_only") is True,
            "namespace helper reports OBSERVED only and cannot claim formal P10 PASS",
        )
        checks.check(observed.get("private_values_emitted") is False, "namespace helper emits only its fixed sanitized observation")
        checks.check(
            observed.get("main_restored") is True and SHA_RE.fullmatch(str(observed.get("parent_preserved_listener_identity_sha256", ""))) is not None,
            "parent services were restored with a recorded unchanged-listener identity digest",
        )
        checks.check(
            isinstance(child, dict) and child.get("cleanup_complete") is True and child.get("external_tcp_443_errno") == 101,
            "isolated child cleanup completed and direct external TCP 443 was unreachable",
        )
        checks.check(
            isinstance(child, dict) and child.get("loopback_tcp_echo") is True and child.get("redis_authenticated_ping") is True and child.get("clean_profile_id") == "clean",
            "child proves loopback-only reachability and its private Redis service",
        )
        checks.check(
            isinstance(demo, dict) and len(demo.get("run_ids", [])) == 3 and len(set(demo.get("run_ids", []))) == 3, "three actual browser-created Runs are present in the isolated child summary"
        )
        checks.check(isinstance(demo, dict) and len(demo.get("dataset_ids", [])) == 2 and len(set(demo.get("dataset_ids", []))) == 2, "actual browser Runs reference the two fixed synthetic Datasets")
        checks.check(
            isinstance(demo, dict)
            and demo.get("all_real_run_counts_match_database") is True
            and demo.get("distinct_run_keys_proven_by_public_context") is True
            and demo.get("historical_gets_left_result_acceptance_attempts_unchanged") is True,
            "real browser summary reconciles database counts, distinct keys, and read-only history",
        )
        checks.check(isinstance(demo, dict) and demo.get("missing_resource_refused") is True, "required absent resource is refused by the real offline asset-manifest loader")
        technical_details = projection.get("public_technical_details") if isinstance(projection, dict) else None
        technical_details_valid = _guard(
            checks,
            "two public technical-detail records validate against the actual classic/hybrid Run projections",
            lambda: _release_module("acceptance_actions")._validate_public_technical_details(technical_details, projection["runs"]),
            diagnostics=diagnostics,
            root=root,
        )
        projection_ok = (
            isinstance(projection, dict)
            and projection.get("schema") == "P10_G04_SANITIZED_OBSERVATION_1"
            and projection.get("formal_pass") is False
            and projection.get("profile_id") == "clean"
            and projection.get("run_ids") == demo.get("run_ids")
            and projection.get("dataset_ids") == sorted(demo.get("dataset_ids", []))
            and isinstance(projection.get("runs"), list)
            and len(projection["runs"]) == 3
            and [row.get("run_id") for row in projection["runs"] if isinstance(row, dict)] == demo.get("run_ids")
            and isinstance(projection.get("datasets"), list)
            and len(projection["datasets"]) == 2
            and isinstance(projection.get("screenshots"), list)
            and [item.get("name") for item in projection["screenshots"] if isinstance(item, dict)]
            == [
                "tamper-100-terminal.png",
                "classical-1000-terminal.png",
                "hybrid-1000-terminal.png",
                "history-classical.png",
                "history-hybrid.png",
            ]
            and all(SHA_RE.fullmatch(str(item.get("sha256", ""))) for item in projection["screenshots"] if isinstance(item, dict))
            and bool(SHA_RE.fullmatch(str(projection.get("source_snapshot_sha256", ""))))
            and bool(SHA_RE.fullmatch(str(projection.get("source_evidence_sha256", ""))))
            and set(projection.get("source_sha256", {})) == {"offline_demo.py", "namespace.py", "browser_driver.mjs", "boundary.ts"}
            and all(SHA_RE.fullmatch(str(item)) for item in projection.get("source_sha256", {}).values())
            and projection.get("create_run_posts") == 3
            and projection.get("repeat_gets_read_only") is True
            and projection.get("history_fingerprints_unchanged") is True
            and technical_details_valid == technical_details
            and projection.get("actor_secret_exported") is False
            and projection.get("token_exported") is False
            and projection.get("private_key_exported") is False
            and projection.get("raw_business_fields_exported") is False
            and bool(SHA_RE.fullmatch(str(projection_sha256)))
            and _canonical_sha256(projection) == projection_sha256
        )
        checks.check(projection_ok, "G03 retains a canonical-hashed real browser projection bound to the exact demo IDs and repeat-query observation")
        safe = {
            "schema": "P10_G03_NAMESPACE_OBSERVATION_1",
            "project_id": PROJECT_ID,
            "status": observed.get("status"),
            "formal_p10_pass": False,
            "attempt_id": child.get("attempt_id") if isinstance(child, dict) else None,
            "parent_netns_inode": child.get("parent_netns_inode") if isinstance(child, dict) else None,
            "child_netns_inode": child.get("child_netns_inode") if isinstance(child, dict) else None,
            "external_tcp_443_errno": child.get("external_tcp_443_errno") if isinstance(child, dict) else None,
            "loopback_tcp_echo": child.get("loopback_tcp_echo") if isinstance(child, dict) else None,
            "redis_sha256": child.get("redis_sha256") if isinstance(child, dict) else None,
            "redis_authenticated_ping": child.get("redis_authenticated_ping") if isinstance(child, dict) else None,
            "demo": demo,
            "g04_projection": projection,
            "g04_projection_sha256": projection_sha256,
            "parent_preserved_listener_identity_sha256": observed.get("parent_preserved_listener_identity_sha256"),
            "main_restored": observed.get("main_restored"),
            "private_values_emitted": observed.get("private_values_emitted"),
        }
        artifact = _guard(
            checks,
            "same-run namespace observation is saved for G04",
            lambda: _write_artifact(root, "P10-G03-namespace.json", safe),
            diagnostics=diagnostics,
            root=root,
        )
        checks.check(artifact is not None, "the sanitized G03 observation is available to the subsequent G04 gate")
    diagnostic_artifact = _write_diagnostic_artifact(root, "P10-G03", diagnostics, checks)
    artifacts = [item for item in (artifact, diagnostic_artifact) if item is not None]
    return checks.report(artifacts=artifacts)


def _g03_observation(root: Path) -> dict[str, Any]:
    name = "P10-G03-namespace.json"
    path = _published_raw_path(root, name)
    before = path.lstat()
    if before.st_uid != os.getuid() or before.st_nlink != 1 or not stat.S_ISREG(before.st_mode):
        raise RuntimeError("G03 published observation is not an owned single-link regular file")
    mirror = _read_regular(path, maximum=256 * 1024)
    original = _read_private_evidence(root, name, maximum=256 * 1024)
    after = path.lstat()
    if (
        mirror != original
        or (after.st_dev, after.st_ino, after.st_size) != (before.st_dev, before.st_ino, len(mirror))
        or after.st_uid != os.getuid()
        or after.st_nlink != 1
        or not stat.S_ISREG(after.st_mode)
        or path.resolve(strict=True) != path
    ):
        raise RuntimeError("G03 published observation differs from its strict private original")
    value = _strict_json(original, maximum=256 * 1024)
    if not isinstance(value, dict) or value.get("schema") != "P10_G03_NAMESPACE_OBSERVATION_1" or value.get("project_id") != PROJECT_ID or value.get("formal_p10_pass") is not False:
        raise RuntimeError("G04 cannot identify the exact sanitized result produced by G03")
    demo = value.get("demo")
    projection = value.get("g04_projection")
    projection_sha256 = value.get("g04_projection_sha256")
    if (
        not isinstance(demo, dict)
        or not isinstance(value.get("attempt_id"), str)
        or not re.fullmatch(r"[0-9a-f]{32}", value["attempt_id"])
        or not isinstance(projection, dict)
        or projection.get("schema") != "P10_G04_SANITIZED_OBSERVATION_1"
        or projection.get("formal_pass") is not False
        or not SHA_RE.fullmatch(str(projection_sha256))
        or _canonical_sha256(projection) != projection_sha256
    ):
        raise RuntimeError("G03 did not retain its fixed namespace attempt and real demo IDs")
    return value


def gate_g04():
    checks = _gate_checks_class()("P10-G04")
    root = _repo_root()
    observation = _guard(checks, "G04 reuses the same run's G03 observation", lambda: _g03_observation(root))
    artifact = None
    if observation is None:
        return checks.report()
    demo = observation["demo"]
    run_ids = demo.get("run_ids")
    dataset_ids = demo.get("dataset_ids")
    checks.check(isinstance(run_ids, list) and len(run_ids) == 3 and len(set(run_ids)) == 3, "G04 uses the three exact G03 Run IDs")
    checks.check(isinstance(dataset_ids, list) and len(dataset_ids) == 2 and len(set(dataset_ids)) == 2, "G04 uses the two exact G03 Dataset IDs")

    main = _release_module("manager")
    paths = _profile_paths("clean")
    attempt_id = observation["attempt_id"]
    projection = observation.get("g04_projection")
    projection_sha256 = observation.get("g04_projection_sha256")
    if not isinstance(projection, dict) or not isinstance(projection.get("browser_attempt_id"), str) or not SHA_RE.fullmatch(str(projection_sha256)):
        checks.check(False, "G03 retained its sanitized browser projection and content binding for G04")
        return checks.report()
    request_path = Path(paths["application"]) / f"p10-g04-request-{attempt_id}.json"
    request_value = {
        "schema": "P10_G04_DEMO_AUDIT_REQUEST_1",
        "project_id": PROJECT_ID,
        "profile_id": "clean",
        "attempt_id": attempt_id,
        "browser_attempt_id": projection["browser_attempt_id"],
        "projection_sha256": projection_sha256,
        "run_ids": sorted(run_ids),
        "dataset_ids": sorted(dataset_ids),
    }
    request_created = False
    try:
        _private_json(request_path, request_value)
        request_created = True
    except Exception:
        checks.check(False, "G04 creates one private exact-ID audit request for its fixed demo attempt")

    baseline = _guard(checks, "original project listeners remain stable before the read-only G04 audit", _listener_baseline)
    switched_clean = False
    audit = None
    try:
        if request_created and baseline is not None:
            main_owner = main._read_manager_owner()
            checks.check(main_owner.get("profile_id") == "main", "G04 begins under the restored exact main manager")
            stopped = main.request("stop-demo")
            checks.check(stopped.get("status") == "stopped", "G04 temporarily stops only the registered main manager")
            started = main.start("clean")
            switched_clean = started.get("status") == "running" and started.get("profile_id") == "clean"
            checks.check(switched_clean, "G04 starts the existing exact clean profile to read its G03 database")
            if switched_clean:
                audit = main.request("demo-audit")
    except Exception:
        checks.check(False, "manager-owned read-only G03 audit completed without an ownership or profile error")
    finally:
        if switched_clean:
            try:
                owner = main._read_manager_owner()
                if owner.get("profile_id") == "clean":
                    stopped = main.request("stop-demo")
                    checks.check(stopped.get("status") == "stopped", "clean profile is stopped after the exact G03 audit")
                restarted = main.start("main")
                restored = main.request("status")
                checks.check(restarted.get("status") == "running" and restored.get("status") == "running" and restored.get("profile_id") == "main", "G04 restores the original main release manager")
            except Exception:
                checks.check(False, "G04 lifecycle cleanup restored only the owned main manager")
        if request_created:
            try:
                current = _strict_json(_read_regular(request_path, maximum=4096), maximum=4096)
                if current == request_value and stat.S_IMODE(request_path.stat(follow_symlinks=False).st_mode) == _PRIVATE_MODE:
                    request_path.unlink()
                else:
                    checks.check(False, "G04 retained an audit request whose identity/content changed")
            except FileNotFoundError:
                pass
            except Exception:
                checks.check(False, "G04 audit request cleanup is exact and private")

        checks.check(isinstance(audit, dict) and audit.get("status") == "SAFE" and audit.get("profile_id") == "clean", "manager child independently re-reads the G03 browser and ORM observations")
    if isinstance(audit, dict):
        checks.check(
            audit.get("attempt_id") == attempt_id
            and audit.get("browser_attempt_id") == projection["browser_attempt_id"]
            and audit.get("projection_sha256") == projection_sha256
            and audit.get("run_ids") == sorted(run_ids)
            and audit.get("dataset_ids") == sorted(dataset_ids),
            "independent audit is bound to the exact G03 namespace attempt, browser output, Runs and Datasets",
        )
        rows = audit.get("runs")
        checks.check(
            isinstance(rows, list) and len(rows) == 3 and {row.get("run_id") for row in rows if isinstance(row, dict)} == set(run_ids),
            "independent audit returns exactly three real persisted Run projections",
        )
        checks.check(audit.get("source_snapshot_sha256") and SHA_RE.fullmatch(str(audit.get("source_snapshot_sha256"))) is not None, "independent audit binds the current frozen P08 source snapshot")
        checks.check(
            audit.get("valid_repeat_query_preserved") is True and audit.get("repeat_gets_read_only") is True and audit.get("history_fingerprints_unchanged") is True,
            "the same actual demo proves repeat history GETs are read-only and preserve committed fingerprints",
        )
        checks.check(
            isinstance(audit.get("screenshots"), list)
            and len(audit["screenshots"]) == 5
            and all(isinstance(row, dict) and SHA_RE.fullmatch(str(row.get("sha256", ""))) for row in audit["screenshots"]),
            "same-demo screenshot bytes are privately re-read and hashed",
        )
        checks.check(audit.get("source_evidence_sha256") == projection.get("source_evidence_sha256"), "the independent audit retains the exact G03 frozen P08 evidence digest")
        checks.check(
            audit.get("public_technical_details") == projection.get("public_technical_details"),
            "independent action re-reads and matches the exact visible public TLS/certificate details for the same two Runs",
        )
        if isinstance(rows, list) and len(rows) == 3:
            checks.check(
                sum(int(row.get("counts", {}).get("total", -1)) for row in rows if isinstance(row, dict)) == 2100, "the exact persisted result projections reconcile 100+1000+1000 instructions"
            )
            checks.check(sum(int(row.get("attempt_count", -1)) for row in rows if isinstance(row, dict)) == 21, "the same exact Runs reconcile all 21 confirmed transport Attempts")
            checks.check(
                len({row.get("key_id") for row in rows if isinstance(row, dict)}) == 3 and len({row.get("public_key_digest") for row in rows if isinstance(row, dict)}) == 3,
                "real public RunContext values prove distinct per-Run keys",
            )
            pair = [row for row in rows if isinstance(row, dict) and row.get("item_count") == 1000]
            checks.check(
                len(pair) == 2 and len({row.get("dataset_id") for row in pair}) == 1 and len({row.get("dataset_digest") for row in pair}) == 1 and len({row.get("run_id") for row in pair}) == 2,
                "classical and hybrid 1000-item Runs share one frozen Dataset but retain distinct Run identities",
            )
            checks.check(
                all(
                    SHA_RE.fullmatch(str(row.get("result_sha256", ""))) and SHA_RE.fullmatch(str(row.get("acceptance_sha256", ""))) and SHA_RE.fullmatch(str(row.get("attempt_sha256", "")))
                    for row in rows
                    if isinstance(row, dict)
                ),
                "result, Acceptance and Attempt projections are fingerprinted from the committed rows",
            )
            technical_details = audit.get("public_technical_details")
            checks.check(
                isinstance(technical_details, list)
                and len(technical_details) == 2
                and all(
                    item.get("tls_facts", {}).get("actual_group", {}).get("state") == "OBSERVED"
                    and item.get("certificate_public_facts", {}).get("server_certificate_der_sha256", {}).get("state") == "OBSERVED"
                    and item.get("certificate_public_facts", {}).get("ca_certificate_der_sha256", {}).get("state") == "OBSERVED"
                    for item in technical_details
                    if isinstance(item, dict)
                ),
                "actual packet/request-bound TLS groups and public certificate digests are re-read from visible details",
            )
            projected = projection.get("runs")
            projection_by_id = {row.get("run_id"): row for row in projected if isinstance(row, dict)} if isinstance(projected, list) else {}
            projection_fields = (
                "run_id",
                "dataset_id",
                "dataset_digest",
                "item_count",
                "algorithm",
                "tls_profile_id",
                "state",
                "counts",
                "attempt_count",
                "key_id",
                "public_key_digest",
                "config_sha256",
                "result_sha256",
                "acceptance_sha256",
                "attempt_sha256",
                "tamper_fault_enabled",
            )
            checks.check(
                len(projection_by_id) == 3
                and set(projection_by_id) == set(run_ids)
                and all(all(row.get(field) == projection_by_id[row["run_id"]].get(field) for field in projection_fields) for row in rows if isinstance(row, dict)),
                "independent ORM projections exactly match the same G03 browser summary for config, result, acceptance, attempt, dataset, and tamper facts",
            )
            projected_datasets = {row.get("dataset_id"): row for row in projection.get("datasets", []) if isinstance(row, dict)}
            audited_datasets = {row.get("dataset_id"): row for row in audit.get("datasets", []) if isinstance(row, dict)}
            dataset_fields = ("dataset_id", "dataset_digest", "item_count", "state")
            checks.check(
                set(projected_datasets) == set(audited_datasets) == set(dataset_ids)
                and all(all(projected_datasets[key].get(field) == audited_datasets[key].get(field) for field in dataset_fields) for key in projected_datasets),
                "independent ORM reads preserve both exact frozen Dataset projections and their digests",
            )
            projected_shots = {item.get("name"): item.get("sha256") for item in projection.get("screenshots", []) if isinstance(item, dict)}
            audited_shots = {item.get("name"): item.get("sha256") for item in audit.get("screenshots", []) if isinstance(item, dict)}
            checks.check(bool(projected_shots) and audited_shots == projected_shots, "privately re-read screenshot bytes match the exact G03 browser output projection")
        artifact = _guard(
            checks,
            "G04 exact-demo read-only projection is retained",
            lambda: _write_artifact(
                root,
                "P10-G04-same-demo-audit.json",
                {
                    "schema": "P10_G04_SAME_DEMO_AUDIT_1",
                    "project_id": PROJECT_ID,
                    "attempt_id": attempt_id,
                    "source_snapshot_sha256": audit.get("source_snapshot_sha256"),
                    "source_evidence_sha256": audit.get("source_evidence_sha256"),
                    "run_ids": audit.get("run_ids"),
                    "dataset_ids": audit.get("dataset_ids"),
                    "runs": rows,
                    "screenshots": audit.get("screenshots"),
                    "valid_repeat_query_preserved": audit.get("valid_repeat_query_preserved"),
                    "repeat_gets_read_only": audit.get("repeat_gets_read_only"),
                    "history_fingerprints_unchanged": audit.get("history_fingerprints_unchanged"),
                    "public_technical_details": audit.get("public_technical_details"),
                    "formal_p10_pass": False,
                },
            ),
        )
    checks.check(_listener_baseline() == baseline if baseline is not None else False, "G04 profile switching and audit preserve all five original project listener identities")
    return checks.report(artifacts=[] if artifact is None else [artifact])


def gate_g05():
    checks = _gate_checks_class()("P10-G05")
    root = _repo_root()
    router = _route_module(root)
    before = _guard(
        checks,
        "release source snapshot is readable before isolated reset",
        lambda: router.snapshot_for_plan(root, next(item for item in router.read_json(root / "Plan/plan_index.json")["plans"] if item["id"] == "P10"), router.read_json(root / "Plan/plan_index.json")),
    )
    manager = _release_module("manager")
    baseline = _guard(checks, "fixed project listeners remain stable before controlled reset", _listener_baseline)
    sentinel = None
    reset_result = None
    switched_clean = False
    main_stopped = False
    try:
        owner = manager._read_manager_owner()
        checks.require(owner.get("profile_id") == "main", "G05 begins under the exact restored main manager")
        stopped = manager.request("stop-demo")
        main_stopped = stopped.get("status") == "stopped"
        checks.check(stopped.get("status") == "stopped", "G05 stops only the registered main manager before switching fixed profiles")
        started = manager.start("clean")
        switched_clean = started.get("status") == "running" and started.get("profile_id") == "clean"
        checks.check(switched_clean, "G05 selects the already provisioned isolated clean demo database")
        if switched_clean:
            sentinel = manager.request("reset-sentinel-seed")
            sentinel_ready = sentinel.get("status") == "SAFE" and sentinel.get("created_or_reused") is True
            checks.check(sentinel_ready, "an exact foreign-owner synthetic sentinel is recorded in the isolated clean database")
            if not sentinel_ready:
                raise RuntimeError("positive reset requires its exact foreign-owner preservation sentinel")
            probes = manager.request("reset-boundary-probes")
            probes_ready = probes.get("status") == "SAFE" and probes.get("negative_cases") == ["empty", "root", "symlink", "foreign_database", "active_worker"]
            checks.check(
                probes_ready,
                "all mandatory reset-boundary refusals ran only against fixed private sentinel paths/locks",
            )
            if not probes_ready:
                raise RuntimeError("positive reset requires every mandatory boundary refusal")
            reset_result = manager.request("reset-demo", yes_test_data=True)
            checks.check(reset_result.get("status") == "RESET" and reset_result.get("reset_status") == "reset", "explicit --yes-test-data reset removes only reviewed actor-owned generated rows")
            removed = reset_result.get("removed_counts")
            checks.check(
                isinstance(removed, dict) and type(removed.get("runs")) is int and removed["runs"] >= 3 and type(removed.get("datasets")) is int and removed["datasets"] >= 2,
                "positive reset actually deletes the three demo Runs and two generated Datasets",
            )
            retained = manager.request("reset-sentinel-audit")
            checks.check(
                retained.get("status") == "SAFE"
                and retained.get("foreign_dataset_preserved") is True
                and retained.get("default_users_preserved") is True
                and retained.get("operator_preserved") is True
                and retained.get("actor_generated_rows_empty") is True,
                "foreign dataset, seeded accounts, operator and role remain while actor generated rows are gone",
            )
    except Exception:
        checks.check(False, "owned clean-profile reset and its bounded sentinel actions completed without error")
    finally:
        if main_stopped:
            try:
                if manager.MARKER.exists():
                    owner = manager._read_manager_owner()
                    if owner.get("profile_id") == "clean":
                        stopped = manager.request("stop-demo")
                        checks.check(stopped.get("status") == "stopped", "clean-profile reset manager stops through its own control socket")
                    elif owner.get("profile_id") != "main":
                        raise RuntimeError("G05 restoration encountered an unexpected profile owner")
                restored = manager.start("main")
                checks.check(restored.get("status") == "running" and restored.get("profile_id") == "main", "G05 restores the original main profile after the reset")
            except Exception:
                checks.check(False, "G05 restoration retains only the fixed main profile")

    after = _guard(
        checks,
        "release source snapshot remains byte-stable after private reset",
        lambda: router.snapshot_for_plan(root, next(item for item in router.read_json(root / "Plan/plan_index.json")["plans"] if item["id"] == "P10"), router.read_json(root / "Plan/plan_index.json")),
    )
    checks.check(before is not None and after == before, "reset leaves release source and operator documentation unchanged")
    checks.check(baseline is not None and _listener_baseline() == baseline, "reset and profile restoration preserve all five original project listener identities")
    artifact = None
    if reset_result is not None:
        artifact = _guard(
            checks,
            "G05 positive reset and negative sentinel results are retained",
            lambda: _write_artifact(
                root,
                "P10-G05-reset.json",
                {
                    "schema": "P10_G05_RESET_1",
                    "project_id": PROJECT_ID,
                    "reset": reset_result,
                    "foreign_sentinel": sentinel,
                    "negative_cases": ["empty", "root", "symlink", "foreign_database", "active_worker"],
                    "source_unchanged": before == after,
                    "formal_p10_pass": False,
                },
            ),
        )
    return checks.report(artifacts=[] if artifact is None else [artifact])


def _safe_relative(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        raise RuntimeError("offline allowlist path is not a fixed repository-relative path")
    parsed = PurePosixPath(value)
    if parsed.is_absolute() or any(part in {"", ".", ".."} for part in parsed.parts):
        raise RuntimeError("offline allowlist path escapes the repository")
    return parsed.as_posix()


def _expected_g06_source_paths(root: Path) -> set[str]:
    """Recompute the exact fixed source inventory without hashing or copying it."""
    expected = set(_G06_SOURCE_FILES) | set(_G06_LICENSE_FILES)
    for root_name in _G06_SOURCE_ROOTS:
        source_root = root / Path(*PurePosixPath(root_name).parts)
        if source_root.is_symlink() or not source_root.is_dir() or source_root.resolve(strict=True) != source_root:
            raise RuntimeError("fixed G06 source root is unavailable or noncanonical")
        for directory, folders, names in os.walk(source_root, topdown=True, followlinks=False):
            base = Path(directory)
            folders.sort()
            for folder in tuple(folders):
                child = base / folder
                relative = child.relative_to(root).as_posix()
                if child.is_symlink():
                    raise RuntimeError("fixed G06 source tree contains a symlink directory")
                if folder.lower() in _G06_DENIED_SOURCE_PARTS or relative == "deploy/phase1/public-runtime" or not child.is_dir():
                    folders.remove(folder)
            for filename in sorted(names):
                path = base / filename
                relative = path.relative_to(root).as_posix()
                parts = PurePosixPath(relative).parts
                if any(part.lower() in _G06_DENIED_SOURCE_PARTS for part in parts):
                    raise RuntimeError("fixed G06 source tree contains a denied private/generated path")
                if PurePosixPath(relative).suffix.lower() in _G06_DENIED_SOURCE_SUFFIXES:
                    raise RuntimeError("fixed G06 source tree contains a denied private-material suffix")
                if filename not in _G06_SOURCE_BASENAMES and path.suffix.lower() not in _G06_SOURCE_SUFFIXES:
                    continue
                if relative.startswith("deploy/phase1/") and PurePosixPath(relative).name in {
                    "source-files.json",
                    "runtime-files.json",
                }:
                    continue
                if relative == "deploy/phase1/provenance/environment-lock-summary.json":
                    continue
                if relative.startswith("scripts/bootstrap/") and filename.lower().startswith("test_"):
                    continue
                if path.is_symlink():
                    raise RuntimeError("fixed G06 source candidate is a symlink")
                expected.add(relative)
    return expected


_PRIVATE_PEM_BLOCK = re.compile(
    rb"-----BEGIN (?P<label>(?:[A-Z0-9]+ )*PRIVATE KEY)-----"
    rb"[ \t\r\n]+[A-Za-z0-9+/=\r\n]{32,}[ \t\r\n]+"
    rb"-----END (?P=label)-----"
)
_BEARER_VALUE = re.compile(
    rb"(?i)authorization\s*:\s*bearer\s+"
    rb"(?:eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|[A-Za-z0-9._~-]{64,})"
)
_JWT_VALUE = re.compile(rb"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")


def _has_private_material(content: Any) -> bool:
    return bool(_PRIVATE_PEM_BLOCK.search(content) or _BEARER_VALUE.search(content) or _JWT_VALUE.search(content) or content[:16] == b"SQLite format 3\x00")


def _check_public_file(root: Path, relative: str, expected_sha: str) -> tuple[Path, os.stat_result]:
    name = _safe_relative(relative)
    lower = PurePosixPath(name).name.lower()
    parts = {part.lower() for part in PurePosixPath(name).parts}
    if (
        ".runtime" in parts
        or any(part in {".env", "secrets", "credentials", "cache", "database", "logs"} for part in parts)
        or lower.startswith(".env")
        or lower in {"actor.json", "credentials.json", "secret.json", "passwords.json", "settings.json"}
        or lower.endswith(".env")
        or lower.endswith((".sqlite", ".sqlite3", ".db", ".pem", ".key", ".p12", ".pfx"))
    ):
        raise RuntimeError("offline allowlist contains a path class reserved for private runtime material")
    path = root.joinpath(*PurePosixPath(name).parts)
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("allowlisted offline file has a symlink or noncanonical parent")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise RuntimeError("allowlisted offline file is not a single-link regular file")
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("allowlisted offline file changed while opening")
        while block := os.read(fd, 1024 * 1024):
            digest.update(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, before.st_size):
            raise RuntimeError("allowlisted offline file changed while hashing")
        if before.st_size:
            with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:
                _release_module("package_material")._scan_public_bytes(mapped, name)
                if _has_private_material(mapped):
                    raise RuntimeError("offline allowlist includes private key, database, or actual bearer credential material")
    finally:
        os.close(fd)
    if digest.hexdigest() != expected_sha:
        raise RuntimeError("offline allowlist SHA-256 differs from the checked bytes")
    return path, before


def _load_file_allowlist(root: Path, path: Path, expected_kind: str) -> tuple[list[dict[str, Any]], set[str]]:
    value = _strict_json(_read_regular(path, maximum=2 * 1024 * 1024), maximum=2 * 1024 * 1024)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "project_id", "files"}
        or value.get("schema_version") != "1.0.0"
        or value.get("project_id") != PROJECT_ID
        or not isinstance(value.get("files"), list)
    ):
        raise RuntimeError("offline source/runtime allowlist schema is not the fixed reviewed schema")
    seen: set[str] = set()
    files: list[dict[str, Any]] = []
    for row in value["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "sha256", "kind", "license_path"}:
            raise RuntimeError("offline allowlist row has an unexpected field set")
        name = _safe_relative(row["path"])
        license_path = _safe_relative(row["license_path"])
        if name in seen or not SHA_RE.fullmatch(str(row["sha256"])) or row["kind"] not in {expected_kind, "license", "documentation", "native-source", "native-binary", "runtime"}:
            raise RuntimeError("offline allowlist row is duplicated or has an invalid kind/hash")
        seen.add(name)
        if name != license_path and not license_path:
            raise RuntimeError("offline file is not bound to a license record")
        files.append(dict(row))
    if not files:
        raise RuntimeError("offline allowlist is empty")
    return files, seen


def _archive_file(tar: tarfile.TarFile, root: Path, relative: str, expected_sha: str, *, archive_root: str = "project") -> None:
    path, before = _check_public_file(root, relative, expected_sha)
    name = _safe_relative(relative)
    info = tarfile.TarInfo(archive_root.rstrip("/") + "/" + name)
    info.size = before.st_size
    info.mode = 0o755 if name in _G06_EXECUTABLE_PACKAGE_FILES or name.endswith(".sh") else 0o644
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise RuntimeError("offline file changed between verification and packaging")

        class HashingReader:
            def __init__(self, source):
                self.source = source
                self.digest = hashlib.sha256()

            def read(self, size=-1):
                block = self.source.read(size)
                self.digest.update(block)
                return block

        with os.fdopen(os.dup(fd), "rb") as source:
            reader = HashingReader(source)
            tar.addfile(info, reader)
        if os.fstat(fd).st_size != before.st_size:
            raise RuntimeError("offline file changed while packaging")
        if reader.digest.hexdigest() != expected_sha:
            raise RuntimeError("offline file content changed while packaging")
    finally:
        os.close(fd)


def _archive_bytes(tar: tarfile.TarFile, archive_name: str, raw: bytes) -> str:
    safe_name = _safe_relative(archive_name)
    if _has_private_material(raw):
        raise RuntimeError("sanitized offline provenance contains private key, database, or actual bearer credential material")
    info = tarfile.TarInfo(safe_name)
    info.size = len(raw)
    info.mode = 0o644
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    tar.addfile(info, io.BytesIO(raw))
    return hashlib.sha256(raw).hexdigest()


def _iconify_provenance(root: Path, assets, manifest: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    """Validate package-material's source-bound Iconify license record."""
    material = _release_module("package_material")
    value = material.iconify_license_provenance(root=root)
    raw = material.iconify_license_provenance_bytes(root=root)
    if not isinstance(value, dict) or not isinstance(raw, bytes) or len(raw) > 2 * 1024 * 1024:
        raise RuntimeError("fixed Iconify provenance API returned an invalid bounded payload")
    parsed = _strict_json(raw, maximum=2 * 1024 * 1024)
    canonical_raw = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
    if parsed != value or raw != canonical_raw:
        raise RuntimeError("Iconify provenance bytes do not serialize the returned metadata object")
    if set(value) != {
        "schema",
        "project_id",
        "source_package",
        "asset_manifest_sha256",
        "iconify_tree_sha256",
        "collections",
    }:
        raise RuntimeError("Iconify provenance top-level schema differs from its fixed contract")
    if value.get("schema") != "P10_G06_ICONIFY_LICENSE_PROVENANCE_1" or value.get("project_id") != PROJECT_ID:
        raise RuntimeError("Iconify provenance is not bound to the fixed project contract")

    package_record = value.get("source_package")
    if not isinstance(package_record, dict) or set(package_record) != {
        "name",
        "version",
        "pnpm_integrity",
        "pnpm_lock_sha256",
    }:
        raise RuntimeError("Iconify provenance lacks the fixed source package identity")
    if package_record.get("name") != "@iconify/json" or package_record.get("version") != "2.2.472":
        raise RuntimeError("Iconify provenance package differs from the frozen frontend dependency")
    if not SHA_RE.fullmatch(str(package_record.get("pnpm_lock_sha256", ""))):
        raise RuntimeError("Iconify provenance lock digest is invalid")
    integrity = package_record.get("pnpm_integrity")
    if not isinstance(integrity, str) or not re.fullmatch(r"sha512-[A-Za-z0-9+/=]+", integrity):
        raise RuntimeError("Iconify provenance package integrity is malformed")
    lock_bytes = _read_regular(root / "web/pnpm-lock.yaml", maximum=8 * 1024 * 1024)
    if hashlib.sha256(lock_bytes).hexdigest() != package_record["pnpm_lock_sha256"]:
        raise RuntimeError("Iconify provenance is not bound to the archived frontend lockfile")
    found_integrity = re.findall(
        rb"(?m)^  '@iconify/json@2\.2\.472':\r?\n    resolution: \{integrity: (sha512-[A-Za-z0-9+/=]+)\}\s*$",
        lock_bytes,
    )
    if len(found_integrity) != 1 or integrity.encode("ascii") != found_integrity[0]:
        raise RuntimeError("Iconify provenance integrity differs from the exact frozen pnpm lock entry")
    build_inputs = manifest.get("build_inputs")
    if not isinstance(build_inputs, dict) or build_inputs.get("frontend_lock_sha256") != package_record["pnpm_lock_sha256"]:
        raise RuntimeError("prepared assets and Iconify provenance are not bound to the same frontend lock")

    manifest_bytes = _read_regular(assets.ASSETS / "manifest.json", maximum=2 * 1024 * 1024)
    if hashlib.sha256(manifest_bytes).hexdigest() != value.get("asset_manifest_sha256"):
        raise RuntimeError("Iconify provenance manifest digest differs from the prepared asset manifest")
    iconify_root = assets.ASSETS / "iconify"
    tree_sha = assets._output_tree_sha256(iconify_root)
    prefixes = tuple(assets.ICONS)
    if value.get("iconify_tree_sha256") != tree_sha or tree_sha != manifest.get("iconify_sha256"):
        raise RuntimeError("Iconify provenance tree digest differs from the prepared asset tree")
    collections = value.get("collections")
    if not isinstance(collections, list) or len(collections) != len(prefixes):
        raise RuntimeError("Iconify provenance does not cover every fixed collection")
    expected_collection_fields = {
        "prefix",
        "collection_sha256",
        "info_sha256",
        "license_record_sha256",
        "project_urls",
        "author",
        "license",
        "info",
    }
    url_source_fields = ("project_url", "projectUrl", "homepage", "website", "repository", "repo")
    for prefix, collection in zip(prefixes, collections, strict=True):
        if not isinstance(collection, dict) or set(collection) != expected_collection_fields or collection.get("prefix") != prefix:
            raise RuntimeError("Iconify provenance collection order or schema differs from the fixed prefix list")
        if any(not SHA_RE.fullmatch(str(collection.get(field, ""))) for field in ("collection_sha256", "info_sha256", "license_record_sha256")):
            raise RuntimeError("Iconify provenance collection digest is invalid")
        info = collection.get("info")
        author = collection.get("author")
        license_record = collection.get("license")
        if (
            not isinstance(info, dict)
            or not isinstance(author, dict)
            or not isinstance(license_record, dict)
            or info.get("author") != author
            or info.get("license") != license_record
            or _source_metadata_sha256(info) != collection["info_sha256"]
            or _source_metadata_sha256(license_record) != collection["license_record_sha256"]
        ):
            raise RuntimeError("Iconify provenance metadata does not match its source info record")
        icon_path = iconify_root / f"{prefix}.json"
        if assets._digest_file(icon_path) != collection["collection_sha256"]:
            raise RuntimeError("Iconify provenance collection digest differs from the packaged collection bytes")
        project_urls = collection.get("project_urls")
        if not isinstance(project_urls, list):
            raise RuntimeError("Iconify source project URL records are malformed")
        expected_project_urls = []
        for field in url_source_fields:
            declared = info.get(field)
            candidates = [(field, declared)] if isinstance(declared, str) else []
            if isinstance(declared, dict):
                candidates.extend((f"{field}.{nested}", declared[nested]) for nested in ("url", "html_url", "homepage") if isinstance(declared.get(nested), str))
            for source_field, url in candidates:
                if url.startswith(("https://", "http://")):
                    expected_project_urls.append({"field": f"info.{source_field}", "url": url})
        if project_urls != expected_project_urls:
            raise RuntimeError("Iconify project URL provenance differs from its explicit source metadata fields")
    return value, raw


def _archive_modes_verified(path: Path) -> bool:
    expected_executables = {"project/" + item for item in _G06_EXECUTABLE_PACKAGE_FILES}
    seen_executables: set[str] = set()
    seen_members: set[str] = set()
    with tarfile.open(path, mode="r:gz") as package:
        for member in package.getmembers():
            if member.name in seen_members or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                return False
            seen_members.add(member.name)
            if member.isdir():
                if stat.S_IMODE(member.mode) != 0o755:
                    return False
                continue
            is_executable = member.name in expected_executables or PurePosixPath(member.name).name.endswith(".sh")
            expected_mode = 0o755 if is_executable else 0o644
            if stat.S_IMODE(member.mode) != expected_mode:
                return False
            if member.name in expected_executables:
                seen_executables.add(member.name)
    return seen_executables == expected_executables


def _archive_asset_tree(tar: tarfile.TarFile, assets_module, tree: Path, archive_root: str) -> None:
    assets_module._output_tree_sha256(tree)
    for directory, folders, names in os.walk(tree, topdown=True, followlinks=False):
        base = Path(directory)
        folders.sort()
        for name in folders:
            child = base / name
            info = child.lstat()
            if child.is_symlink() or not stat.S_ISDIR(info.st_mode) or child.resolve(strict=True) != child:
                raise RuntimeError("prepared release asset contains a symlinked or noncanonical directory")
        for name in sorted(names):
            source = base / name
            info = source.lstat()
            if source.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RuntimeError("prepared release asset includes an unsafe file type")
            arcname = archive_root + "/" + source.relative_to(tree).as_posix()
            expected_sha = assets_module._digest_file(source)
            tar_info = tarfile.TarInfo(arcname)
            tar_info.size = info.st_size
            tar_info.mode = 0o644
            tar_info.uid = tar_info.gid = 0
            tar_info.uname = tar_info.gname = ""
            tar_info.mtime = 0
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
            try:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino, opened.st_size) != (info.st_dev, info.st_ino, info.st_size):
                    raise RuntimeError("prepared release asset changed before packaging")
                if info.st_size:
                    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:
                        _release_module("package_material")._scan_public_bytes(mapped, arcname)
                        if _has_private_material(mapped):
                            raise RuntimeError("prepared release asset contains private key, database, or actual bearer credential material")

                class HashingReader:
                    def __init__(self, source_file):
                        self.source_file = source_file
                        self.digest = hashlib.sha256()

                    def read(self, size=-1):
                        block = self.source_file.read(size)
                        self.digest.update(block)
                        return block

                with os.fdopen(os.dup(fd), "rb") as source_file:
                    reader = HashingReader(source_file)
                    tar.addfile(tar_info, reader)
                if reader.digest.hexdigest() != expected_sha or os.fstat(fd).st_size != info.st_size:
                    raise RuntimeError("prepared release asset changed while packaging")
            finally:
                os.close(fd)


def gate_g06():
    checks = _gate_checks_class()("P10-G06")
    root = _repo_root()
    package_artifact = None
    inventory_artifact = None
    try:
        assets = _release_module("assets")
        manifest = assets._read_manifest()  # verify only; never prepare/build from this gate
        checks.check(
            manifest.get("offline_from_scratch_compilation") == "NOT_VERIFIED" and manifest.get("runtime_platform") == "BOUND_UBUNTU_24_04_WSL",
            "offline manifest distinguishes prepared runtime from unverified offline-from-zero build",
        )
        checks.check(manifest.get("project_id") == PROJECT_ID and isinstance(manifest.get("build_inputs"), dict), "prepared frontend manifest binds the project and frozen source/tool inputs")
        sources_path = root / "deploy/phase1/source-files.json"
        runtime_path = root / "deploy/phase1/runtime-files.json"
        source_rows, source_paths = _load_file_allowlist(root, sources_path, "source")
        runtime_rows, runtime_paths = _load_file_allowlist(root, runtime_path, "runtime")
        required_release_sources = {
            "deploy/phase1/acceptance.py",
            "deploy/phase1/acceptance_actions.py",
            "deploy/phase1/assets.py",
            "deploy/phase1/Justfile",
            "deploy/phase1/__init__.py",
            "deploy/phase1/cli.py",
            "deploy/phase1/config.py",
            "deploy/phase1/entrypoint.py",
            "deploy/phase1/gates.py",
            "deploy/phase1/lifecycle.py",
            "deploy/phase1/manager.py",
            "deploy/phase1/namespace.py",
            "deploy/phase1/offline_demo.py",
            "deploy/phase1/package_material.py",
            "deploy/phase1/provision.py",
            "deploy/phase1/reset.py",
            "deploy/phase1/runtime.py",
            "deploy/phase1/run.sh",
            "deploy/phase1/web.conf.template",
            "deploy/phase1/worker.py",
            "deploy/pqfin-tls/bank_runtime.py",
            "deploy/pqfin-tls/nginx.conf.template",
        }
        expected_source_paths = _guard(
            checks,
            "fixed G06 source roots can be enumerated without following links or entering private/generated paths",
            lambda: _expected_g06_source_paths(root),
        )
        checks.check(
            expected_source_paths is not None and source_paths == expected_source_paths,
            "offline source allowlist exactly covers the package generator's fixed source roots, suffixes, explicit files, and licenses",
        )
        checks.check(required_release_sources <= source_paths, "offline source allowlist contains the complete fixed P10 runtime, entrypoint, and operation scripts")
        checks.check(
            all(row["path"].startswith("deploy/phase1/public-runtime/") for row in runtime_rows),
            "offline runtime material is copied into the fixed public-runtime package tree, outside private .runtime",
        )
        checks.check(any(row["kind"] == "native-binary" for row in runtime_rows), "offline public runtime includes its locked native binary material")
        runtime_by_path = {row["path"]: row for row in runtime_rows}
        checks.check(
            _G06_EXECUTABLE_PACKAGE_FILES <= runtime_paths and all(runtime_by_path[path]["kind"] == "native-binary" for path in _G06_EXECUTABLE_PACKAGE_FILES),
            "all fixed public runtime executables are allowlisted native binaries",
        )
        source_license_paths = {row["path"] for row in source_rows if row["kind"] == "license"}
        checks.check(bool(source_license_paths), "source bundle explicitly contains third-party license texts")
        for row in source_rows + runtime_rows:
            checks.check(row["license_path"] in source_license_paths or row["kind"] == "license", "each allowlisted source/runtime component resolves to an included license")
            _check_public_file(root, row["path"], row["sha256"])
        docs = [
            "docs/phase1/OPERATIONS.md",
            "docs/phase1/DEMO_SCRIPT.md",
            "docs/phase1/SUPPORT_MATRIX.md",
            "docs/phase1/OFFLINE_AND_PROVENANCE.md",
            "docs/phase1/FAQ.md",
            "docs/phase1/KNOWN_LIMITS.md",
            "docs/phase1/FIRST_STAGE_ACCEPTANCE.md",
        ]
        support = (root / "docs/phase1/SUPPORT_MATRIX.md").read_text(encoding="utf-8").lower()
        checks.check(all((root / name).is_file() and not (root / name).is_symlink() for name in docs), "fixed offline run, operation, support and limitation documents are present")
        checks.check(
            any(word in support for word in ("not verified", "not measured", "未验证", "未测")) and "avx2" in support, "support matrix names measured limits and does not claim unmeasured AVX2 support"
        )

        lock_path = root / ".plan/environment.lock.json"
        lock_bytes = _read_regular(lock_path, maximum=8 * 1024 * 1024)
        lock_value = _strict_json(lock_bytes, maximum=8 * 1024 * 1024)
        if not isinstance(lock_value, dict) or lock_value.get("project_id") != PROJECT_ID or lock_value.get("status") != "FROZEN" or lock_value.get("pack_version") != "1.0.0":
            raise RuntimeError("raw environment lock is not bound to the frozen project contract")
        native_hashes = lock_value.get("native_artifact_sha256")
        if not isinstance(native_hashes, dict) or not native_hashes or any(not SHA_RE.fullmatch(str(value)) for value in native_hashes.values()):
            raise RuntimeError("environment lock lacks its fixed native artifact hash inventory")
        sanitized_provenance = {
            "schema": "P10_G06_SANITIZED_PROVENANCE_1",
            "project_id": PROJECT_ID,
            "pack_version": "1.0.0",
            "status": "FROZEN",
            "runtime_platform": "BOUND_UBUNTU_24_04_WSL",
            "environment_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
            "native_artifact_inventory_sha256": _canonical_sha256(dict(sorted(native_hashes.items()))),
            "portable_to_new_machine": False,
            "offline_from_scratch_compilation": "NOT_VERIFIED",
        }
        provenance_bytes = (json.dumps(sanitized_provenance, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
        iconify_value, iconify_bytes = _iconify_provenance(root, assets, manifest)

        run_id = _run_id()
        private_dir = _private_evidence_dir(root)
        tar_name = "P10-G06-offline-package.tar.gz"
        inventory_name = "P10-G06-package-inventory.json"
        private_tar_path = private_dir / tar_name
        private_inventory_path = private_dir / inventory_name
        raw_tar_path = _published_raw_path(root, tar_name)
        raw_inventory_path = _published_raw_path(root, inventory_name)
        if any(path.exists() or path.is_symlink() for path in (private_tar_path, private_inventory_path, raw_tar_path, raw_inventory_path)):
            raise RuntimeError("G06 package output already exists; refusing replacement")
        fd = os.open(private_tar_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), _PRIVATE_MODE)
        try:
            os.fchmod(fd, _PRIVATE_MODE)
            created_info = os.fstat(fd)
            if not stat.S_ISREG(created_info.st_mode) or created_info.st_uid != os.getuid() or created_info.st_nlink != 1 or stat.S_IMODE(created_info.st_mode) != _PRIVATE_MODE:
                raise RuntimeError("G06 archive was not created as a strict private runtime file")
            with os.fdopen(os.dup(fd), "wb") as raw:
                with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as compressed:
                    with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                        project_dir = tarfile.TarInfo("project/")
                        project_dir.type = tarfile.DIRTYPE
                        project_dir.mode = 0o755
                        project_dir.uid = project_dir.gid = 0
                        project_dir.mtime = 0
                        archive.addfile(project_dir)
                        provenance_dir = tarfile.TarInfo("provenance/")
                        provenance_dir.type = tarfile.DIRTYPE
                        provenance_dir.mode = 0o755
                        provenance_dir.uid = provenance_dir.gid = 0
                        provenance_dir.mtime = 0
                        archive.addfile(provenance_dir)
                        for row in source_rows + runtime_rows:
                            _archive_file(archive, root, row["path"], row["sha256"])
                        for name in docs:
                            rel = name
                            expected = hashlib.sha256(_read_regular(root / rel)).hexdigest()
                            _archive_file(archive, root, rel, expected)
                        _archive_bytes(archive, "provenance/environment-lock-summary.json", provenance_bytes)
                        iconify_provenance_sha256 = _archive_bytes(
                            archive,
                            "provenance/iconify-license-provenance.json",
                            iconify_bytes,
                        )
                        _archive_asset_tree(archive, assets, assets.ASSETS / "dist", "runtime/p10-assets/dist")
                        _archive_asset_tree(archive, assets, assets.ASSETS / "iconify", "runtime/p10-assets/iconify")
                        _archive_file(archive, assets.ASSETS, "manifest.json", assets._digest_file(assets.ASSETS / "manifest.json", private=True), archive_root="runtime/p10-assets")
        finally:
            os.close(fd)
        package_info = _private_evidence_file_info(root, private_tar_path, maximum=4 * 1024 * 1024 * 1024)
        package_sha = _sha_regular(private_tar_path)
        checks.check(
            _archive_modes_verified(private_tar_path),
            "offline archive preserves executable modes for shell entrypoints and native programs while keeping data non-executable",
        )
        published_package = _publish_private_file(root, tar_name, maximum=4 * 1024 * 1024 * 1024)
        checks.check(
            published_package["sha256"] == package_sha and published_package["bytes"] == package_info.st_size,
            "repository raw package copy is byte-identical to the strict private Linux archive",
        )
        inventory = {
            "schema": "P10_G06_OFFLINE_PACKAGE_1",
            "project_id": PROJECT_ID,
            "package": {
                "path": published_package["path"],
                "sha256": published_package["sha256"],
                "bytes": package_info.st_size,
                "private_original": {
                    "root": "gateway.RUNTIME",
                    "path": f"p10-evidence/{run_id}/{tar_name}",
                    "sha256": package_sha,
                    "mode": "0600",
                    "platform": "BOUND_UBUNTU_24_04_WSL_RUNTIME",
                },
                "published_copy": {
                    "path": published_package["path"],
                    "sha256": published_package["sha256"],
                    "bytes": published_package["bytes"],
                    "filesystem_mode": "NOT_ENFORCED_ON_WINDOWS_DRVFS",
                    "platform": "REPOSITORY_RAW_EVIDENCE_MIRROR",
                },
            },
            "manifest": manifest,
            "source_file_count": len(source_rows),
            "runtime_file_count": len(runtime_rows),
            "license_paths": sorted(source_license_paths),
            "source_allowlist_sha256": hashlib.sha256(_read_regular(sources_path)).hexdigest(),
            "runtime_allowlist_sha256": hashlib.sha256(_read_regular(runtime_path)).hexdigest(),
            "environment_lock_sha256": sanitized_provenance["environment_lock_sha256"],
            "provenance": sanitized_provenance,
            "iconify_license_provenance": {
                "path": "provenance/iconify-license-provenance.json",
                "sha256": iconify_provenance_sha256,
                "schema": iconify_value["schema"],
                "collection_prefixes": [row["prefix"] for row in iconify_value["collections"]],
            },
            "offline_from_scratch_compilation": "NOT_VERIFIED",
            "runtime_platform": "BOUND_UBUNTU_24_04_WSL",
            "secret_classes_excluded": ["credentials", "tokens", "private_keys", "databases", "logs"],
            "formal_p10_pass": False,
        }
        _private_json(private_inventory_path, inventory)
        inventory_raw = _read_private_evidence(root, inventory_name)
        published_inventory = _publish_bytes(root, inventory_name, inventory_raw)
        inventory_artifact = published_inventory["path"]
        package_artifact = published_package["path"]
        checks.check(bool(source_rows) and bool(runtime_rows) and bool(source_license_paths), "offline archive contains only explicit source/runtime allowlists and complete license links")
        checks.check(package_info.st_size > 0 and SHA_RE.fullmatch(package_sha) is not None, "offline archive bytes are nonempty and content-hashed")
    except Exception:
        checks.check(False, "frozen offline assets, allowlists, licenses, secret exclusion and package bytes validate without a build")
    artifacts = [item for item in (package_artifact, inventory_artifact) if item is not None]
    return checks.report(artifacts=artifacts)


_GATES = {
    "P10-G01": gate_g01,
    "P10-G02": gate_g02,
    "P10-G03": gate_g03,
    "P10-G04": gate_g04,
    "P10-G05": gate_g05,
    "P10-G06": gate_g06,
}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Prepared P10 fixed six-gate runner")
    parser.add_argument("--gate", choices=tuple(_GATES), required=True)
    args = parser.parse_args(argv)
    try:
        env_gate = os.environ.get("PLAN_GATE_ID")
        if env_gate != args.gate:
            raise RuntimeError("P10 gate argument differs from the fixed Plan runner environment")
        report = _GATES[args.gate]()
        if report.get("gate_id") != args.gate:
            raise RuntimeError("P10 gate report identity is invalid")
        print(json.dumps(report, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        return 0 if report.get("status") == "PASS" else 1
    except Exception:
        checks = _gate_checks_class()(args.gate)
        checks.check(False, "fixed P10 gate implementation failed closed before its required observations")
        print(json.dumps(checks.report(), ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
