"""Fixed public runtime materialization and digest-bound source inventory.

Material preparation is explicit; formal G06 independently checks the copied
bytes, license closure and provenance before creating the offline archive.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any

PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
PACK_VERSION = "1.0.0"
ALLOWLIST_SCHEMA_VERSION = "1.0.0"
PROVENANCE_SCHEMA = "P10_G06_SANITIZED_PROVENANCE_1"
RUNTIME_PLATFORM = "BOUND_UBUNTU_24_04_WSL"
ICONIFY_PREFIXES = (
    "ant-design",
    "carbon",
    "heroicons",
    "ic",
    "line-md",
    "majesticons",
    "material-symbols",
    "mdi",
    "ph",
)
ICONIFY_PACKAGE_VERSION = "2.2.472"
ICONIFY_PROVENANCE_SCHEMA = "P10_G06_ICONIFY_LICENSE_PROVENANCE_1"
ICONIFY_PROVENANCE_MEMBER = "provenance/iconify-license-provenance.json"
ROOT = Path(__file__).resolve().parents[2]
PREP_DIR = Path(__file__).resolve().parent
PREVIEW_DIR = PREP_DIR / "preview"
LOCK_PATH = ".plan/environment.lock.json"

_SOURCE_SUFFIXES = frozenset({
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
_SOURCE_BASENAMES = frozenset({"CMakeLists.txt", "Justfile", "Makefile"})
_DENIED_PARTS = frozenset({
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
_DENIED_SUFFIXES = frozenset({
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
_PLACEHOLDER_VALUES = frozenset({
    "change-me",
    "changeme",
    "example",
    "example-token",
    "dummy",
    "not-a-secret",
    "placeholder",
    "password",
    "redacted",
    "replace-me",
    "replace_this",
    "todo",
    "your-password",
    "your-secret",
    "your-token",
})
_PEM_PRIVATE = re.compile(
    rb"-----BEGIN (?P<label>(?:(?:RSA|EC|DSA|OPENSSH) )?PRIVATE KEY)-----"
    rb"[ \t\r\n]+[A-Za-z0-9+/=\r\n]{32,262144}[ \t\r\n]+"
    rb"-----END (?P=label)-----"
)
_JWT = re.compile(rb"\b(eyJ[A-Za-z0-9_-]{4,16384}\.[A-Za-z0-9_-]{4,16384}\.[A-Za-z0-9_-]{16,16384})\b")
_BEARER = re.compile(
    rb"(?i)authorization\s*:\s*bearer\s+"
    rb"(?:eyJ[A-Za-z0-9_-]{4,16384}\.[A-Za-z0-9_-]{4,16384}\.[A-Za-z0-9_-]{16,16384}|[A-Za-z0-9._~-]{48,8192})"
)
_SECRET_ASSIGNMENT = re.compile(
    rb"(?i)\b(?:password|passwd|passphrase|secret|secret[_-]?key|client[_-]?secret|jwt[_-]?secret|"
    rb"api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|credential|credentials)"
    rb"(?:\s*:\s*[A-Za-z_][A-Za-z0-9_.\[\], |]{0,128}\s*=|\s*[:=])\s*[rRuUbBfF]{0,2}(['\"])([^'\"\r\n]{32,4096})\1"
)
# Public upstream source default only; this fingerprint is forbidden at runtime.
_PUBLIC_SOURCE_DEFAULT_SHA256 = {
    "app/core/config.py": "ecfb28f315153d64211eec9c95d1995b038aa195d6784b16ef99c48cd6a655ab",
}
_URL_CREDENTIAL = re.compile(rb"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]+:([^\s/@]{3,4096})@")
_REGEX_RULE_MARKERS = (b"\\s", b"\\b", b"(?:", b"[A-Za-z", b"[A-Z", b"[a-z", b"\\r", b"\\n")
_SCAN_OVERLAP = 512 * 1024
_READ_CHUNK = 1024 * 1024
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


# Fixed project source roots, not a repository-wide walk. Build outputs,
# unselected test harnesses, upstream checkouts, user records, and private roots
# are intentionally outside this list.
SOURCE_ROOTS: tuple[tuple[str, str], ...] = (
    ("app", "LICENSE"),
    ("contracts/v1", "LICENSE"),
    ("deploy/phase1", "LICENSE"),
    ("deploy/pqfin-tls", "LICENSE"),
    ("deploy/pqfin-base/crypto", "LICENSE"),
    ("deploy/pqfin-base/tls", "LICENSE"),
    ("migrations", "LICENSE"),
    ("native", "LICENSE"),
    ("profiles/tls", "LICENSE"),
    ("profiles/algorithms", "LICENSE"),
    ("scripts/bootstrap", "LICENSE"),
    ("tests/native", "LICENSE"),
    ("tests/experiments", "LICENSE"),
    ("tools", "LICENSE"),
    ("web/build", "web/LICENSE"),
    ("web/packages", "web/LICENSE"),
    ("web/public", "web/LICENSE"),
    ("web/src", "web/LICENSE"),
    ("worker", "LICENSE"),
)
SOURCE_FILES: tuple[tuple[str, str], ...] = (
    ("Plan/plan_index.json", "LICENSE"),
    ("Plan/tools/route_plan.py", "LICENSE"),
    ("README.md", "LICENSE"),
    ("README.en.md", "LICENSE"),
    ("justfile", "LICENSE"),
    ("pyproject.toml", "LICENSE"),
    ("run.py", "LICENSE"),
    ("uv.toml", "LICENSE"),
    ("uv.lock", "LICENSE"),
    ("tests/__init__.py", "LICENSE"),
    ("tests/phase1/__init__.py", "LICENSE"),
    ("tests/phase1/test_p10_startup.py", "LICENSE"),
    ("tests/phase1/p10_startup_probe.py", "LICENSE"),
    ("tests/ui/pqc/__init__.py", "LICENSE"),
    ("tests/ui/pqc/browser_fonts.py", "LICENSE"),
    ("tests/ui/pqc/runtime.py", "LICENSE"),
    ("web/index.html", "web/LICENSE"),
    ("web/README.md", "web/LICENSE"),
    ("web/README.en_US.md", "web/LICENSE"),
    ("web/.editorconfig", "web/LICENSE"),
    ("web/.oxfmtrc.json", "web/LICENSE"),
    ("web/.oxlintrc.json", "web/LICENSE"),
    ("web/eslint.config.js", "web/LICENSE"),
    ("web/package.json", "web/LICENSE"),
    ("web/pnpm-lock.yaml", "web/LICENSE"),
    ("web/pnpm-workspace.yaml", "web/LICENSE"),
    ("web/src/assets/imgs/soybean.jpg", "web/LICENSE"),
    ("web/tsconfig.json", "web/LICENSE"),
    ("web/uno.config.ts", "web/LICENSE"),
    ("web/vite.config.ts", "web/LICENSE"),
)
LICENSE_FILES: tuple[str, ...] = (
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

# Frozen lock key suffix, canonical private source relative to ROOT, public
# target, and license. liboqs.so is a lock-key symlink; its bytes are read only
# from the canonical, hash-matching liboqs.so.0.16.0 target.
NATIVE_RUNTIME_MAP: tuple[tuple[str, str, str, str], ...] = (
    (".runtime/crypto/install/bin/openssl", ".runtime/crypto/install/bin/openssl", "deploy/phase1/public-runtime/crypto/bin/openssl", "deploy/pqfin-base/licenses/openssl-LICENSE.txt"),
    (
        ".runtime/crypto/install/lib/libcrypto.so.3",
        ".runtime/crypto/install/lib/libcrypto.so.3",
        "deploy/phase1/public-runtime/crypto/lib/libcrypto.so.3",
        "deploy/pqfin-base/licenses/openssl-LICENSE.txt",
    ),
    (".runtime/crypto/install/lib/libssl.so.3", ".runtime/crypto/install/lib/libssl.so.3", "deploy/phase1/public-runtime/crypto/lib/libssl.so.3", "deploy/pqfin-base/licenses/openssl-LICENSE.txt"),
    (".runtime/crypto/install/lib/liboqs.so", ".runtime/crypto/install/lib/liboqs.so.0.16.0", "deploy/phase1/public-runtime/crypto/lib/liboqs.so", "deploy/pqfin-base/licenses/liboqs-LICENSE.txt"),
    (
        ".runtime/crypto/install/lib/ossl-modules/oqsprovider.so",
        ".runtime/crypto/install/lib/ossl-modules/oqsprovider.so",
        "deploy/phase1/public-runtime/crypto/lib/ossl-modules/oqsprovider.so",
        "deploy/pqfin-base/licenses/oqs-provider-LICENSE.txt",
    ),
    (".runtime/crypto/install/bin/curl", ".runtime/crypto/install/bin/curl", "deploy/phase1/public-runtime/crypto/bin/curl", "deploy/pqfin-base/licenses/curl-COPYING"),
    (".runtime/crypto/install/nginx/sbin/nginx", ".runtime/crypto/install/nginx/sbin/nginx", "deploy/phase1/public-runtime/crypto/sbin/nginx", "deploy/pqfin-base/licenses/nginx-LICENSE"),
)

# These executables are built by native/core/build.py, verified by
# NativeRunner against build-provenance.json, and fixed by native/core/launcher.py.
# Their actual SHA-256 values come from the private native build manifest and
# are checked against public targets; the private manifest is never archived.
PROJECT_NATIVE_RUNTIME_MAP: tuple[tuple[str, str, str], ...] = (
    ("pqfin-native", "deploy/phase1/public-runtime/native/bin/pqfin-native", "LICENSE"),
    ("pqfin-aigis-native", "deploy/phase1/public-runtime/native/bin/pqfin-aigis-native", "deploy/phase1/licenses/pqmagic-LICENSE.txt"),
    ("pqfin-kem-native", "deploy/phase1/public-runtime/native/bin/pqfin-kem-native", "LICENSE"),
)

FIXED_LICENSE_SHA256 = {
    "deploy/phase1/licenses/pqmagic-LICENSE.txt": "8e5ff532fec98583b82c0c6e720dc4c706795f338d4cefffb0c322cce998958c",
}

# Locked tools are provenance-only prerequisites unless a later, reviewed gate
# explicitly adds a public-runtime row. The full inventory and license map are
# documented in INTEGRATION.md; private source paths never enter the summary.
LOCKED_TOOL_LICENSES: tuple[tuple[str, str, str], ...] = (
    ("uv", ".runtime/tools/uv", "deploy/pqfin-base/licenses/uv-LICENSE-APACHE"),
    ("just", ".runtime/tools/just", "deploy/pqfin-base/licenses/just-LICENSE"),
    ("node", ".runtime/tools/node-v24.16.0-linux-x64/bin/node", "deploy/pqfin-base/licenses/node-LICENSE"),
    ("pnpm", ".runtime/tools/pnpm", "deploy/pqfin-base/licenses/pnpm-LICENSE"),
    ("python", "private-runtime/python-3.12.15", "deploy/pqfin-base/licenses/python-LICENSE.txt"),
    ("redis-server", "private-runtime/redis-7.2.16", "deploy/pqfin-base/licenses/redis-COPYING"),
)


def _relative(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        raise RuntimeError("package path must be a fixed repository-relative POSIX path")
    parsed = PurePosixPath(value)
    if parsed.is_absolute() or any(part in {"", ".", ".."} for part in parsed.parts):
        raise RuntimeError("package path escapes the repository")
    if any(part.lower() in _DENIED_PARTS for part in parsed.parts):
        raise RuntimeError("package path resolves to a private or generated material class")
    if parsed.suffix.lower() in _DENIED_SUFFIXES:
        raise RuntimeError("package path resolves to private trust, key, database, or font material")
    return parsed.as_posix()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _decode_jwt(token: bytes) -> bool:
    parts = token.split(b".")
    if len(parts) != 3:
        return False
    try:
        decoded: list[Any] = []
        for part in parts[:2]:
            decoded_part = base64.urlsafe_b64decode(part + b"=" * (-len(part) % 4))
            decoded.append(json.loads(decoded_part.decode("utf-8")))
        signature = base64.urlsafe_b64decode(parts[2] + b"=" * (-len(parts[2]) % 4))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error):
        return False
    return all(isinstance(item, dict) for item in decoded) and len(signature) >= 12


def _is_placeholder(value: bytes) -> bool:
    normalized = re.sub(rb"[^a-z0-9]+", b"-", value.strip().lower()).decode("ascii", "ignore").strip("-")
    return (
        normalized in _PLACEHOLDER_VALUES
        or normalized.startswith(("your-", "replace-", "example-", "dummy-", "redacted-"))
        or b"<" in value
        or b"${" in value
        or b"os.getenv" in value.lower()
        or b"getenv" in value.lower()
        or sum(marker in value for marker in _REGEX_RULE_MARKERS) >= 2
    )


def _looks_like_literal_credential(value: bytes) -> bool:
    if _is_placeholder(value):
        return False
    stripped = value.strip()
    if len(stripped) >= 64 and re.fullmatch(rb"[0-9a-fA-F]+", stripped):
        return len(set(stripped.lower())) >= 8
    if len(stripped) < 32 or not re.fullmatch(rb"[A-Za-z0-9._~-]+", stripped):
        return False
    return len(set(stripped)) >= 12


def _scan_public_bytes(data: bytes, relative: str) -> None:
    if _PEM_PRIVATE.search(data):
        raise RuntimeError(f"complete private-key PEM found in {relative}")
    if _BEARER.search(data):
        raise RuntimeError(f"actual bearer credential found in {relative}")
    for match in _JWT.finditer(data):
        if _decode_jwt(match.group(1)):
            raise RuntimeError(f"actual compact JWT value found in {relative}")
    for match in _SECRET_ASSIGNMENT.finditer(data):
        value = match.group(2)
        public_default = _PUBLIC_SOURCE_DEFAULT_SHA256.get(relative)
        if public_default is not None and hashlib.sha256(value).hexdigest() == public_default:
            continue
        if _looks_like_literal_credential(value):
            raise RuntimeError(f"literal credential assignment found in {relative}")
    for match in _URL_CREDENTIAL.finditer(data):
        value = match.group(1)
        if not _is_placeholder(value):
            raise RuntimeError(f"URL user credential found in {relative}")


def _hash_and_scan(path: Path, relative: str, *, expected_sha: str | None = None) -> str:
    relative = _relative(relative)
    current = ROOT
    for part in path.relative_to(ROOT).parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError(f"symlink in package path: {relative}")
    if path.resolve(strict=True) != path:
        raise RuntimeError(f"noncanonical package path: {relative}")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise RuntimeError(f"package input is not a single-link regular file: {relative}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    digest = hashlib.sha256()
    tail = b""
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError(f"package input changed while opening: {relative}")
        while block := os.read(fd, _READ_CHUNK):
            digest.update(block)
            window = tail + block
            _scan_public_bytes(window, relative)
            tail = window[-_SCAN_OVERLAP:]
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, before.st_size):
            raise RuntimeError(f"package input changed while reading: {relative}")
    finally:
        os.close(fd)
    result = digest.hexdigest()
    if expected_sha is not None and result != expected_sha:
        raise RuntimeError(f"package bytes differ from frozen SHA-256: {relative}")
    return result


def _hash_locked_private_artifact(path: Path, relative: str, expected_sha: str) -> str:
    """Hash one exact .runtime crypto input; do not scan, copy, or expose it."""
    expected_prefix = ROOT / ".runtime/crypto"
    if path != ROOT / Path(*PurePosixPath(relative).parts) or not path.is_relative_to(expected_prefix):
        raise RuntimeError("private hash input is outside the fixed locked crypto subtree")
    current = ROOT
    for part in PurePosixPath(relative).parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError("symlink in frozen private artifact path")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise RuntimeError("locked private artifact is not a single-link regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    digest = hashlib.sha256()
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("locked private artifact changed while opening")
        while block := os.read(fd, _READ_CHUNK):
            digest.update(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, before.st_size):
            raise RuntimeError("locked private artifact changed while hashing")
    finally:
        os.close(fd)
    result = digest.hexdigest()
    if not _SHA256.fullmatch(expected_sha) or result != expected_sha:
        raise RuntimeError("locked private artifact differs from its frozen SHA-256")
    return result


def _hash_private_under(path: Path, private_root: Path, expected_sha: str) -> str:
    """Hash a single canonical private build file without following links."""
    canonical_root = private_root.resolve(strict=True)
    if private_root != canonical_root or not path.is_absolute() or not path.is_relative_to(canonical_root):
        raise RuntimeError("private runtime input is outside its fixed canonical root")
    relative = path.relative_to(canonical_root)
    current = canonical_root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError("symlink in fixed private runtime input")
    if path.resolve(strict=True) != path:
        raise RuntimeError("private runtime input is not canonical")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise RuntimeError("private runtime input is not a single-link regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    digest = hashlib.sha256()
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("private runtime input changed while opening")
        while block := os.read(fd, _READ_CHUNK):
            digest.update(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, before.st_size):
            raise RuntimeError("private runtime input changed while hashing")
    finally:
        os.close(fd)
    result = digest.hexdigest()
    if not _SHA256.fullmatch(expected_sha) or result != expected_sha:
        raise RuntimeError("private runtime input differs from its fixed build manifest")
    return result


def _row(root: Path, relative: str, kind: str, license_path: str, *, expected_sha: str | None = None) -> dict[str, str]:
    name = _relative(relative)
    license_name = _relative(license_path)
    digest = _hash_and_scan(root / Path(*PurePosixPath(name).parts), name, expected_sha=expected_sha)
    return {"path": name, "sha256": digest, "kind": kind, "license_path": license_name}


def _metadata_row(relative: str, digest: str, kind: str, license_path: str) -> dict[str, str]:
    return {
        "path": _relative(relative),
        "sha256": digest,
        "kind": kind,
        "license_path": _relative(license_path),
    }


def _is_license_name(name: str) -> bool:
    lower = PurePosixPath(name).name.lower()
    return lower == "license" or lower.startswith("license.") or lower == "copying" or lower.startswith("copying.")


def _source_candidates(root: Path) -> dict[str, str]:
    candidates: dict[str, str] = {}
    for relative, license_path in SOURCE_FILES:
        name = _relative(relative)
        if name in candidates and candidates[name] != license_path:
            raise RuntimeError(f"source has conflicting license mappings: {name}")
        candidates[name] = license_path
    for root_name, license_path in SOURCE_ROOTS:
        root_rel = _relative(root_name)
        source_root = root / Path(*PurePosixPath(root_rel).parts)
        if source_root.is_symlink() or not source_root.is_dir() or source_root.resolve(strict=True) != source_root:
            raise RuntimeError(f"fixed source root is unavailable or unsafe: {root_rel}")
        for directory, folders, names in os.walk(source_root, topdown=True, followlinks=False):
            base = Path(directory)
            folders.sort()
            for folder in tuple(folders):
                path = base / folder
                child_rel = path.relative_to(root).as_posix()
                is_runtime_payload = child_rel == "deploy/phase1/public-runtime"
                if folder.lower() in _DENIED_PARTS or is_runtime_payload or path.is_symlink() or not path.is_dir():
                    folders.remove(folder)
                    if path.is_symlink():
                        raise RuntimeError(f"symlink in fixed source tree: {child_rel}")
            for filename in sorted(names):
                path = base / filename
                relative_path = path.relative_to(root).as_posix()
                _relative(relative_path)
                if relative_path.startswith("deploy/phase1/public-runtime/"):
                    continue
                if filename not in _SOURCE_BASENAMES and path.suffix.lower() not in _SOURCE_SUFFIXES:
                    continue
                if relative_path.startswith("deploy/phase1/") and PurePosixPath(relative_path).name in {"source-files.json", "runtime-files.json"}:
                    continue
                if relative_path == "deploy/phase1/provenance/environment-lock-summary.json":
                    continue  # G06 writes this fixed synthetic tar member directly.
                if relative_path.startswith("scripts/bootstrap/") and filename.lower().startswith("test_"):
                    continue
                if relative_path in candidates:
                    continue
                candidates[relative_path] = relative_path if _is_license_name(relative_path) else license_path
    for license_file in LICENSE_FILES:
        name = _relative(license_file)
        candidates[name] = name
    return candidates


def _source_allowlist(root: Path, *, project_id: str) -> dict[str, Any]:
    candidates = _source_candidates(root)
    rows: list[dict[str, str]] = []
    for relative, license_path in sorted(candidates.items()):
        is_license = relative == license_path
        rows.append(
            _row(
                root,
                relative,
                "license" if is_license else "source",
                license_path,
                expected_sha=FIXED_LICENSE_SHA256.get(relative),
            )
        )
    included = {row["path"] for row in rows}
    if not rows or any(row["license_path"] not in included for row in rows):
        raise RuntimeError("source allowlist is empty or lacks a referenced license file")
    required = {
        "deploy/phase1/acceptance.py",
        "deploy/phase1/acceptance_actions.py",
        "deploy/phase1/assets.py",
        "deploy/phase1/Justfile",
        "deploy/phase1/config.py",
        "deploy/phase1/entrypoint.py",
        "deploy/phase1/gates.py",
        "deploy/phase1/lifecycle.py",
        "deploy/phase1/manager.py",
        "deploy/phase1/namespace.py",
        "deploy/phase1/offline_demo.py",
        "deploy/phase1/provision.py",
        "deploy/phase1/reset.py",
        "deploy/phase1/runtime.py",
        "deploy/phase1/worker.py",
        "deploy/phase1/cli.py",
        "deploy/phase1/run.sh",
        "deploy/phase1/web.conf.template",
        "deploy/phase1/__init__.py",
        "deploy/pqfin-tls/bank_runtime.py",
        "deploy/pqfin-tls/nginx.conf.template",
        "Plan/plan_index.json",
        "Plan/tools/route_plan.py",
        "run.py",
        "uv.toml",
        "tests/__init__.py",
        "tests/ui/pqc/__init__.py",
        "tests/ui/pqc/browser_fonts.py",
        "tests/ui/pqc/runtime.py",
        "web/src/assets/imgs/soybean.jpg",
        "web/.editorconfig",
        "web/.oxfmtrc.json",
        "web/.oxlintrc.json",
        "web/eslint.config.js",
    }
    if not required.issubset(included):
        raise RuntimeError("source allowlist omits one or more fixed P10 release modules")
    return {"schema_version": ALLOWLIST_SCHEMA_VERSION, "project_id": project_id, "files": rows}


def _read_fixed_bytes(path: Path, *, maximum: int = 16 * 1024 * 1024) -> bytes:
    before = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > maximum:
        raise RuntimeError("fixed metadata input is not a bounded single-link regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("fixed metadata input changed while opening")
        chunks: list[bytes] = []
        size = 0
        while block := os.read(fd, min(_READ_CHUNK, maximum + 1 - size)):
            size += len(block)
            if size > maximum:
                raise RuntimeError("fixed metadata input exceeds its bound")
            chunks.append(block)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (opened.st_dev, opened.st_ino, before.st_size):
            raise RuntimeError("fixed metadata input changed while reading")
    finally:
        os.close(fd)
    return b"".join(chunks)


def _pairs_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise RuntimeError("fixed metadata contains a duplicate JSON key")
        value[key] = item
    return value


def _read_fixed_json(path: Path, *, maximum: int = 16 * 1024 * 1024) -> tuple[dict[str, Any], bytes]:
    raw = _read_fixed_bytes(path, maximum=maximum)
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
    if not isinstance(value, dict):
        raise RuntimeError("fixed metadata input is not a JSON object")
    return value, raw


def _require_pass_evidence(root: Path, plan_id: str) -> dict[str, Any]:
    evidence, _raw = _read_fixed_json(root / f".plan/evidence/{plan_id}.json")
    gates = evidence.get("gates")
    if (
        evidence.get("plan_id") != plan_id
        or evidence.get("project_id") != PROJECT_ID
        or evidence.get("pack_version") != PACK_VERSION
        or evidence.get("status") != "PASS"
        or not isinstance(gates, list)
        or not gates
        or any(not isinstance(gate, dict) or gate.get("status") != "PASS" or gate.get("exit_code") != 0 or type(gate.get("assertions")) is not int or gate["assertions"] <= 0 for gate in gates)
    ):
        raise RuntimeError(f"{plan_id} does not have complete positive PASS evidence")
    if plan_id in {"P03", "P04"}:
        expected_ids = {f"{plan_id}-G{number:02d}" for number in range(1, 7)}
        if {gate.get("id") for gate in gates} != expected_ids:
            raise RuntimeError(f"{plan_id} evidence does not contain its complete six-gate native proof")
    return evidence


def _require_predecessors(root: Path) -> None:
    for plan_id in ("P08", "P09"):
        try:
            _require_pass_evidence(root, plan_id)
        except RuntimeError as error:
            raise RuntimeError(f"P10 packaging preparation is blocked until {plan_id} is current PASS evidence") from error


def _load_lock(root: Path) -> tuple[dict[str, Any], bytes]:
    lock, raw = _read_fixed_json(root / LOCK_PATH)
    if not isinstance(lock, dict) or lock.get("project_id") != PROJECT_ID or lock.get("status") != "FROZEN":
        raise RuntimeError("frozen project lock is missing or belongs to a different project")
    if lock.get("runtime_kind") != "wsl" or (lock.get("runtime_platform") or "Ubuntu-24.04") != "Ubuntu-24.04":
        raise RuntimeError("P10 package provenance is not bound to the locked Ubuntu 24.04 WSL runtime")
    return lock, raw


def _runtime_allowlist(
    root: Path,
    lock: dict[str, Any],
    *,
    project_id: str,
    verify_public_targets: bool = True,
) -> dict[str, Any]:
    locked = lock.get("native_artifact_sha256")
    if not isinstance(locked, dict):
        raise RuntimeError("frozen lock has no native artifact SHA inventory")
    rows: list[dict[str, str]] = []
    seen_sources: set[str] = set()
    for lock_suffix, source_relative, package_path, license_path in NATIVE_RUNTIME_MAP:
        key_matches = [key for key in locked if isinstance(key, str) and key.replace("\\", "/").endswith(lock_suffix)]
        if len(key_matches) != 1:
            raise RuntimeError(f"frozen native artifact does not uniquely match its fixed lock suffix: {lock_suffix}")
        key = key_matches[0]
        expected = locked[key]
        if key in seen_sources or not isinstance(expected, str) or not _SHA256.fullmatch(expected):
            raise RuntimeError(f"frozen native artifact inventory is duplicated or malformed: {lock_suffix}")
        seen_sources.add(key)
        private_source = root / Path(*PurePosixPath(source_relative).parts)
        _hash_locked_private_artifact(private_source, source_relative, expected)
        public_target = _relative(package_path)
        if verify_public_targets:
            rows.append(_row(root, public_target, "native-binary", license_path, expected_sha=expected))
        else:
            rows.append(_metadata_row(public_target, expected, "native-binary", license_path))

    _require_pass_evidence(root, "P03")
    p04_evidence = _require_pass_evidence(root, "P04")
    build_root_value = lock.get("runtime_build_root")
    fixed_build_root = Path("/home/xurq/.cache/ngcc-pqfin") / PROJECT_ID
    if not isinstance(build_root_value, str) or Path(build_root_value) != fixed_build_root:
        raise RuntimeError("frozen native build root differs from native/core/build.py")
    native_build_root = fixed_build_root / "native"
    manifest_path = native_build_root / "build-provenance.json"
    manifest, _manifest_bytes = _read_fixed_json(manifest_path, maximum=8 * 1024 * 1024)
    manifest_info = manifest_path.stat()
    if manifest_info.st_uid != os.getuid() or stat.S_IMODE(manifest_info.st_mode) & 0o077:
        raise RuntimeError("private native build provenance has unsafe owner or permissions")
    if manifest.get("version") != 1 or manifest.get("sanitize") != "OFF":
        raise RuntimeError("native package can use only the frozen unsanitized release build")
    binaries = manifest.get("binaries")
    sources = manifest.get("sources")
    required_binaries = {name for name, _target, _license in PROJECT_NATIVE_RUNTIME_MAP}
    if (
        not isinstance(binaries, dict)
        or not required_binaries.issubset(binaries)
        or not isinstance(sources, dict)
        or not sources
        or any(not isinstance(name, str) or not _SHA256.fullmatch(str(digest)) for name, digest in sources.items())
    ):
        raise RuntimeError("native release provenance omits a required binary or compiled-source digest")

    p04_gates = {gate.get("id"): gate for gate in p04_evidence["gates"] if isinstance(gate, dict)}
    p04_g01 = p04_gates.get("P04-G01")
    if not isinstance(p04_g01, dict) or p04_g01.get("status") != "PASS":
        raise RuntimeError("P04-G01 Aigis executable evidence is missing")
    log_relative = p04_g01.get("log")
    if not isinstance(log_relative, str) or "\\" in log_relative or not log_relative.startswith(".plan/evidence/raw/P04/"):
        raise RuntimeError("P04-G01 evidence log is outside the fixed P04 raw-evidence subtree")
    log_parts = PurePosixPath(log_relative).parts
    if any(part in {"", ".", ".."} for part in log_parts):
        raise RuntimeError("P04-G01 evidence log has an unsafe relative path")
    log_path = root.joinpath(*log_parts)
    evidence_root = root / ".plan/evidence/raw/P04"
    if not log_path.resolve(strict=True).is_relative_to(evidence_root.resolve(strict=True)):
        raise RuntimeError("P04-G01 evidence log resolves outside the fixed P04 raw-evidence subtree")
    raw_gate, raw_gate_bytes = _read_fixed_json(log_path, maximum=4 * 1024 * 1024)
    artifact_hashes = {row.get("path"): row.get("sha256") for row in p04_evidence.get("artifacts", []) if isinstance(row, dict)}
    if artifact_hashes.get(log_relative) != hashlib.sha256(raw_gate_bytes).hexdigest():
        raise RuntimeError("P04-G01 raw evidence digest differs from the formal artifact index")
    details = raw_gate.get("report", {}).get("details", {}) if isinstance(raw_gate.get("report"), dict) else {}
    aigis_sha = details.get("aigis", {}).get("binary_sha256") if isinstance(details.get("aigis"), dict) else None
    if not isinstance(aigis_sha, str) or binaries.get("pqfin-aigis-native") != aigis_sha:
        raise RuntimeError("private Aigis native build does not match the formal P04-G01 binary SHA")

    for binary_name, package_path, license_path in PROJECT_NATIVE_RUNTIME_MAP:
        expected = binaries[binary_name]
        if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
            raise RuntimeError(f"private native build manifest contains an invalid digest for {binary_name}")
        private_binary = native_build_root / binary_name
        _hash_private_under(private_binary, native_build_root, expected)
        if verify_public_targets:
            rows.append(_row(root, package_path, "native-binary", license_path, expected_sha=expected))
        else:
            rows.append(_metadata_row(package_path, expected, "native-binary", license_path))
    license_paths = {candidate for candidate in LICENSE_FILES}
    if not rows or any(row["license_path"] not in license_paths for row in rows):
        raise RuntimeError("runtime inventory is empty or has no fixed upstream license mapping")
    return {"schema_version": ALLOWLIST_SCHEMA_VERSION, "project_id": project_id, "files": rows}


def _sanitized_provenance(lock: dict[str, Any], lock_bytes: bytes) -> dict[str, Any]:
    native_inventory = lock.get("native_artifact_sha256")
    if not isinstance(native_inventory, dict):
        raise RuntimeError("frozen lock has no native artifact inventory")
    return {
        "schema": PROVENANCE_SCHEMA,
        "project_id": PROJECT_ID,
        "pack_version": PACK_VERSION,
        "status": "FROZEN",
        "runtime_platform": RUNTIME_PLATFORM,
        "environment_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
        "native_artifact_inventory_sha256": _canonical_sha256(native_inventory),
        "portable_to_new_machine": False,
        "offline_from_scratch_compilation": "NOT_VERIFIED",
    }


def iconify_license_provenance(root: Path = ROOT) -> dict[str, Any]:
    """Return a fixed, digest-bound record for the nine bundled Iconify sets.

    The collection JSON itself carries the source ``info`` declaration. The
    record preserves that full object and hashes both it and the exact asset
    bytes; no license or project URL is inferred from a prefix name.
    """
    root = root.resolve(strict=True)
    if root != ROOT.resolve(strict=True):
        raise RuntimeError("Iconify provenance reader is bound to its fixed release repository")
    from deploy.phase1 import assets

    if assets.ROOT.resolve(strict=True) != root or tuple(assets.ICONS) != ICONIFY_PREFIXES:
        raise RuntimeError("Iconify metadata reader is not bound to the fixed release assets and prefix allowlist")
    manifest = assets._read_manifest()
    build_inputs = manifest.get("build_inputs")
    if not isinstance(build_inputs, dict) or build_inputs.get("iconify_prefixes") != list(ICONIFY_PREFIXES):
        raise RuntimeError("prepared asset manifest does not bind the fixed Iconify collection set")

    package, _package_bytes = _read_fixed_json(root / "web/package.json", maximum=2 * 1024 * 1024)
    package_dependencies: dict[str, Any] = {}
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        value = package.get(section, {})
        if isinstance(value, dict):
            package_dependencies.update(value)
    if package_dependencies.get("@iconify/json") != ICONIFY_PACKAGE_VERSION:
        raise RuntimeError("frontend manifest does not pin the expected Iconify package version")

    pnpm_lock = _read_fixed_bytes(root / "web/pnpm-lock.yaml", maximum=8 * 1024 * 1024)
    pnpm_lock_sha = hashlib.sha256(pnpm_lock).hexdigest()
    if build_inputs.get("frontend_lock_sha256") != pnpm_lock_sha:
        raise RuntimeError("prepared assets are not bound to the current frontend lockfile")
    integrity_matches = re.findall(
        rb"(?m)^  '@iconify/json@2\.2\.472':\r?\n    resolution: \{integrity: (sha512-[A-Za-z0-9+/=]+)\}\s*$",
        pnpm_lock,
    )
    if len(integrity_matches) != 1:
        raise RuntimeError("frontend lock does not contain one exact @iconify/json package integrity")

    icon_root = assets.ASSETS / "iconify"
    if assets._output_tree_sha256(icon_root) != manifest.get("iconify_sha256"):
        raise RuntimeError("Iconify tree differs from the prepared asset manifest")
    entries = list(icon_root.iterdir())
    expected_names = {f"{prefix}.json" for prefix in ICONIFY_PREFIXES}
    if {entry.name for entry in entries} != expected_names or any(entry.is_symlink() or not entry.is_file() for entry in entries):
        raise RuntimeError("Iconify asset tree contains a missing, extra, or non-regular collection file")

    collections: list[dict[str, Any]] = []
    for prefix in ICONIFY_PREFIXES:
        collection, raw = _read_fixed_json(icon_root / f"{prefix}.json", maximum=64 * 1024 * 1024)
        info = collection.get("info")
        license_record = info.get("license") if isinstance(info, dict) else None
        author = info.get("author") if isinstance(info, dict) else None
        if (
            collection.get("prefix") != prefix
            or not isinstance(collection.get("icons"), dict)
            or not collection["icons"]
            or not isinstance(info, dict)
            or not isinstance(license_record, dict)
            or any(not isinstance(license_record.get(field), str) or not license_record[field] for field in ("title", "spdx"))
            or ("url" in license_record and (not isinstance(license_record["url"], str) or not license_record["url"].startswith(("https://", "http://"))))
            or not isinstance(author, dict)
            or not isinstance(author.get("name"), str)
            or not isinstance(author.get("url"), str)
            or not author["url"]
        ):
            raise RuntimeError(f"Iconify collection lacks its source-declared license/author metadata: {prefix}")
        collection_sha = hashlib.sha256(raw).hexdigest()
        _scan_public_bytes(raw, f"P10 Iconify collection {prefix}")
        project_urls: list[dict[str, str]] = []
        for field in ("project_url", "projectUrl", "homepage", "website", "repository", "repo"):
            declared = info.get(field)
            candidates = [(field, declared)] if isinstance(declared, str) else []
            if isinstance(declared, dict):
                candidates.extend((f"{field}.{url_field}", declared[url_field]) for url_field in ("url", "html_url", "homepage") if isinstance(declared.get(url_field), str))
            for source_field, url in candidates:
                if url.startswith(("https://", "http://")):
                    project_urls.append({"field": f"info.{source_field}", "url": url})
        collections.append({
            "prefix": prefix,
            "collection_sha256": collection_sha,
            "info_sha256": _canonical_sha256(info),
            "license_record_sha256": _canonical_sha256(license_record),
            "project_urls": project_urls,
            "author": author,
            "license": license_record,
            "info": info,
        })
    return {
        "schema": ICONIFY_PROVENANCE_SCHEMA,
        "project_id": PROJECT_ID,
        "source_package": {
            "name": "@iconify/json",
            "version": ICONIFY_PACKAGE_VERSION,
            "pnpm_integrity": integrity_matches[0].decode("ascii"),
            "pnpm_lock_sha256": pnpm_lock_sha,
        },
        "asset_manifest_sha256": hashlib.sha256(_read_fixed_bytes(assets.ASSETS / "manifest.json", maximum=2 * 1024 * 1024)).hexdigest(),
        "iconify_tree_sha256": manifest.get("iconify_sha256"),
        "collections": collections,
    }


def iconify_license_provenance_bytes(root: Path = ROOT) -> bytes:
    """Canonical tar-ready serialization for the fixed Iconify provenance member."""
    value = iconify_license_provenance(root)
    serialized = (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    )
    return serialized.encode("ascii")


def _fixed_private_root(root: Path, relative: str) -> Path:
    """Resolve one fixed private source directory without traversing links."""
    parts = PurePosixPath(relative).parts
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError("symlink in fixed private source root")
    resolved = current.resolve(strict=True)
    if resolved != current or not current.is_dir():
        raise RuntimeError("fixed private source root is not a canonical directory")
    return current


def _ensure_target_parent(root: Path, relative: str, created_directories: list[tuple[Path, int, int]]) -> None:
    current = root
    for part in PurePosixPath(_relative(relative)).parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            current.mkdir(mode=0o755)
            info = current.lstat()
            created_directories.append((current, info.st_dev, info.st_ino))
        if current.is_symlink() or not stat.S_ISDIR(info.st_mode) or current.resolve(strict=True) != current:
            raise RuntimeError("fixed package destination parent is not a canonical directory")


def _write_exclusive_payload(
    root: Path,
    relative: str,
    payload: bytes,
    created_files: list[tuple[Path, int, int]],
    created_directories: list[tuple[Path, int, int]],
) -> bool:
    """Write one fixed public package file, reusing only byte-identical regular files."""
    name = _relative(relative)
    destination = root / Path(*PurePosixPath(name).parts)
    _ensure_target_parent(root, name, created_directories)
    try:
        before = destination.lstat()
    except FileNotFoundError:
        before = None
    if before is not None:
        if destination.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise RuntimeError(f"existing fixed package destination is not a single-link regular file: {name}")
        if _hash_and_scan(destination, name) != hashlib.sha256(payload).hexdigest():
            raise RuntimeError(f"existing fixed package destination differs from generated bytes: {name}")
        return False
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    created_files.append((destination, info.st_dev, info.st_ino))
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise RuntimeError("short write while materializing fixed package metadata")
            view = view[written:]
        os.fchmod(fd, 0o644)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def _copy_pinned_file(
    root: Path,
    source: Path,
    private_root: Path,
    destination_relative: str,
    expected_sha: str,
    created_files: list[tuple[Path, int, int]],
    created_directories: list[tuple[Path, int, int]],
) -> bool:
    """Copy one exact fixed source to a fixed public target without following links."""
    canonical_root = private_root.resolve(strict=True)
    if private_root != canonical_root or not source.is_absolute() or not source.is_relative_to(canonical_root):
        raise RuntimeError("copy source is outside its fixed canonical private root")
    current = canonical_root
    for part in source.relative_to(canonical_root).parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError("symlink in fixed private copy source")
    if source.resolve(strict=True) != source:
        raise RuntimeError("fixed private copy source is not canonical")
    source_before = source.lstat()
    if not stat.S_ISREG(source_before.st_mode) or source_before.st_nlink != 1:
        raise RuntimeError("fixed private copy source is not a single-link regular file")
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(source_fd)
        if (opened.st_dev, opened.st_ino) != (source_before.st_dev, source_before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("fixed private copy source changed while opening")
        _ensure_target_parent(root, destination_relative, created_directories)
        destination = root / Path(*PurePosixPath(_relative(destination_relative)).parts)
        try:
            existing = destination.lstat()
        except FileNotFoundError:
            existing = None
        if existing is not None:
            if destination.is_symlink() or not stat.S_ISREG(existing.st_mode) or existing.st_nlink != 1:
                raise RuntimeError("existing runtime target is not a single-link regular file")
            os.close(source_fd)
            source_fd = -1
            if _hash_and_scan(destination, destination_relative, expected_sha=expected_sha) != expected_sha:
                raise RuntimeError("existing runtime target differs from its pinned source digest")
            return False

        output_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        output_info = os.fstat(output_fd)
        created_files.append((destination, output_info.st_dev, output_info.st_ino))
        digest = hashlib.sha256()
        tail = b""
        try:
            while block := os.read(source_fd, _READ_CHUNK):
                digest.update(block)
                window = tail + block
                _scan_public_bytes(window, destination_relative)
                tail = window[-_SCAN_OVERLAP:]
                view = memoryview(block)
                while view:
                    written = os.write(output_fd, view)
                    if written <= 0:
                        raise RuntimeError("short write while copying pinned runtime file")
                    view = view[written:]
            source_after = os.fstat(source_fd)
            if (source_after.st_dev, source_after.st_ino, source_after.st_size) != (
                opened.st_dev,
                opened.st_ino,
                source_before.st_size,
            ):
                raise RuntimeError("fixed private source changed while copying")
            if digest.hexdigest() != expected_sha:
                raise RuntimeError("fixed private source differs from its pinned digest")
            os.fchmod(output_fd, 0o755 if stat.S_IMODE(source_before.st_mode) & 0o111 else 0o644)
            os.fsync(output_fd)
        finally:
            os.close(output_fd)
    finally:
        if source_fd >= 0:
            os.close(source_fd)
    return True


def _rollback_created(
    created_files: list[tuple[Path, int, int]],
    created_directories: list[tuple[Path, int, int]],
) -> None:
    for path, device, inode in reversed(created_files):
        try:
            info = path.lstat()
            if (info.st_dev, info.st_ino) == (device, inode) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                path.unlink()
        except FileNotFoundError:
            pass
    for path, device, inode in reversed(created_directories):
        try:
            info = path.lstat()
            if (info.st_dev, info.st_ino) == (device, inode) and stat.S_ISDIR(info.st_mode) and not path.is_symlink():
                path.rmdir()
        except (FileNotFoundError, OSError):
            pass


def materialize(root: Path = ROOT) -> dict[str, Any]:
    """Prepare fixed public runtime copies and inventory manifests; no archive or acceptance.

    This future production API is intentionally fixed to the repository, locked
    private artifacts, and reviewed P03/P04 plus current P08/P09 evidence. It
    never accepts caller-supplied paths, overwrites existing files, or emits
    private source paths. Newly created files are rolled back on any failure.
    """
    root = root.resolve(strict=True)
    if root != ROOT.resolve(strict=True):
        raise RuntimeError("package materializer is bound to its fixed release repository")
    _require_predecessors(root)
    lock, _lock_bytes = _load_lock(root)
    runtime = _runtime_allowlist(root, lock, project_id=PROJECT_ID, verify_public_targets=False)
    runtime_rows = {row["path"]: row for row in runtime["files"]}
    native_build_root = Path("/home/xurq/.cache/ngcc-pqfin") / PROJECT_ID / "native"
    copy_sources: dict[str, tuple[Path, Path]] = {}
    for _lock_suffix, source_relative, package_path, _license_path in NATIVE_RUNTIME_MAP:
        copy_sources[package_path] = (
            root / Path(*PurePosixPath(source_relative).parts),
            _fixed_private_root(root, ".runtime/crypto"),
        )
    for binary_name, package_path, _license_path in PROJECT_NATIVE_RUNTIME_MAP:
        copy_sources[package_path] = (native_build_root / binary_name, native_build_root)

    pqmagic_license_root = _fixed_private_root(root, ".runtime/upstream/pqmagic")
    pqmagic_license = pqmagic_license_root / "LICENSE"
    _hash_private_under(
        pqmagic_license,
        pqmagic_license_root,
        FIXED_LICENSE_SHA256["deploy/phase1/licenses/pqmagic-LICENSE.txt"],
    )

    created_files: list[tuple[Path, int, int]] = []
    created_directories: list[tuple[Path, int, int]] = []
    copied: list[str] = []
    reused: list[str] = []
    try:
        for target, (source, private_root) in sorted(copy_sources.items()):
            row = runtime_rows[target]
            was_copied = _copy_pinned_file(
                root,
                source,
                private_root,
                target,
                row["sha256"],
                created_files,
                created_directories,
            )
            (copied if was_copied else reused).append(target)
        was_copied = _copy_pinned_file(
            root,
            pqmagic_license,
            pqmagic_license_root,
            "deploy/phase1/licenses/pqmagic-LICENSE.txt",
            FIXED_LICENSE_SHA256["deploy/phase1/licenses/pqmagic-LICENSE.txt"],
            created_files,
            created_directories,
        )
        (copied if was_copied else reused).append("deploy/phase1/licenses/pqmagic-LICENSE.txt")

        preview = generate_preview(root)
        source_payload = (json.dumps(preview["source-files"], ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        runtime_payload = (json.dumps(preview["runtime-files"], ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        _write_exclusive_payload(root, "deploy/phase1/source-files.json", source_payload, created_files, created_directories)
        _write_exclusive_payload(root, "deploy/phase1/runtime-files.json", runtime_payload, created_files, created_directories)
        return {
            "preparation_status": "MATERIALIZED_UNACCEPTED",
            "source_manifest_sha256": hashlib.sha256(source_payload).hexdigest(),
            "runtime_manifest_sha256": hashlib.sha256(runtime_payload).hexdigest(),
            "environment_lock_summary_sha256": hashlib.sha256(
                json.dumps(preview["environment-lock-summary"], ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
            ).hexdigest(),
            "iconify_license_provenance_sha256": hashlib.sha256(iconify_license_provenance_bytes(root)).hexdigest(),
            "copied_public_paths": copied,
            "reused_identical_public_paths": reused,
        }
    except Exception:
        _rollback_created(created_files, created_directories)
        raise


def generate_preview(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    """Return fixed-schema preview data; never writes or copies files."""
    root = root.resolve(strict=True)
    if root != ROOT.resolve(strict=True):
        raise RuntimeError("this prep generator is bound to the repository containing its draft")
    _require_predecessors(root)
    lock, lock_bytes = _load_lock(root)
    source = _source_allowlist(root, project_id=PROJECT_ID)
    runtime = _runtime_allowlist(root, lock, project_id=PROJECT_ID)
    source_paths = {row["path"] for row in source["files"]}
    if any(row["license_path"] not in source_paths for row in runtime["files"]):
        raise RuntimeError("runtime allowlist references a license absent from the source bundle")
    provenance = _sanitized_provenance(lock, lock_bytes)
    iconify = iconify_license_provenance(root)
    return {
        "source-files": source,
        "runtime-files": runtime,
        "environment-lock-summary": provenance,
        "iconify-license-provenance": iconify,
    }


def write_preview(preview: dict[str, dict[str, Any]]) -> tuple[Path, ...]:
    """Write generated JSON only below this prep directory; never into deploy/."""
    if set(preview) != {
        "source-files",
        "runtime-files",
        "environment-lock-summary",
        "iconify-license-provenance",
    }:
        raise RuntimeError("preview has an unexpected document set")
    PREVIEW_DIR.mkdir(mode=0o700, parents=True, exist_ok=False)
    if PREVIEW_DIR.is_symlink() or PREVIEW_DIR.resolve(strict=True).parent != PREP_DIR.resolve(strict=True):
        raise RuntimeError("preview output escaped its assigned prep directory")
    outputs: list[Path] = []
    for name, value in sorted(preview.items()):
        destination = PREVIEW_DIR / f"{name}.json"
        payload = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        outputs.append(destination)
    return tuple(outputs)
