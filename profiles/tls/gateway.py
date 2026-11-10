"""Private P05 TLS profile and local Nginx gateway management.

Importing this module is read-only.  The private gateway is created only by
``init`` and started only by an explicit ``start`` call.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import ssl
import stat
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from native.platform_support import IS_MACOS, LOCAL, data_root, environment_lock
from tools.transport import host

ROOT = Path(__file__).resolve().parents[2]
_PROCESS: subprocess.Popen | None = None
_PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
_LOCK_PATH = environment_lock()
_BINDING_PATH = LOCAL / "repo_binding.local.json" if IS_MACOS else ROOT / ".plan/repo_binding.local.json"
_PROJECT_PATH = ROOT / ".plan/project.json"
_P01_EVIDENCE_PATH = ROOT / ".plan/evidence/P01.json"
_PROFILE_PATH = ROOT / "profiles/tls/profiles.json"
_TEMPLATE_PATH = ROOT / "deploy/pqfin-tls/nginx.conf.template"
_TLS_BASE = data_root() / "tls-base"
RUNTIME = data_root() / "tls-payments"
_EXPECTED_P01_TLS_EVIDENCE_SHA256 = "a12c04b221f07096a280b3f1111f44120bfee969c581c96f8950dfd7136b5d97"
_EXPECTED_CERTIFICATE_SHA256 = {
    "ca.pem": "cf3c8afaa5909397d8ecea62390944672ffadb5b75cb126e8183648f88602603",
    "server.pem": "62a5b306074e92ebeaa0aaf26346e243329f866648b02f07a027fcb4a9702adb",
}

_TLS_PORTS = {"tls-classical-v1": 20443, "tls-hybrid-v1": 21443}
_TLS_GROUPS = {"tls-classical-v1": "X25519", "tls-hybrid-v1": "X25519MLKEM768"}
_OPERATIONS = {
    "verify-packet": "/api/pqc/v1/bank/verify-packet",
    "packets": "/api/pqc/v1/bank/packets",
}
_CIPHER = "TLS_AES_128_GCM_SHA256"
_REQUEST_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{40,100}\Z")
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_LOG_FIELDS = (
    "nginx_request_id",
    "profile_id",
    "protocol",
    "group",
    "cipher",
    "connection_id",
    "connection_requests",
    "session_reused",
    "early_data",
    "status",
    "upstream_status",
    "run_id",
    "packet_id",
    "client_request_id",
)
_MAX_ACCESS_LOG_BYTES = 16 * 1024 * 1024


def _pairs_no_duplicates(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_pairs_no_duplicates)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _environment() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    if os.name != "posix":
        raise RuntimeError("P05 TLS gateway must run in its frozen Linux/WSL environment")
    lock = _read_json(_LOCK_PATH)
    binding = _read_json(_BINDING_PATH)
    project = _read_json(_PROJECT_PATH)
    if lock.get("status") != "FROZEN" or lock.get("runtime_kind") != ("macos-arm64" if IS_MACOS else "wsl"):
        raise RuntimeError("P01 environment lock is not frozen WSL")
    if project.get("project_id") != _PROJECT_ID or lock.get("project_id") != _PROJECT_ID:
        raise RuntimeError("P01 project identity mismatch")
    if binding.get("runtime_repo_root") != str(ROOT) or lock.get("runtime_repo_root") != str(ROOT):
        raise RuntimeError("P01 runtime repository binding mismatch")
    expected_data = data_root()
    if Path(binding.get("runtime_data_root", "")) != expected_data:
        raise RuntimeError("P01 private runtime binding mismatch")
    if Path(lock.get("runtime_data_root", "")) != expected_data:
        raise RuntimeError("P01 frozen runtime root mismatch")
    if _TLS_BASE != expected_data / "tls-base" or RUNTIME != expected_data / "tls-payments":
        raise RuntimeError("P05 runtime path differs from the frozen P01 binding")
    return lock, binding, project


def _private_file(path: Path, expected_mode: int = 0o600, *, boundary: Path | None = None) -> os.stat_result:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private file path is symlinked or escapes its declared path")
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError("private file type or owner is invalid")
    if stat.S_IMODE(info.st_mode) != expected_mode or info.st_nlink != 1:
        raise RuntimeError("private file permissions or link count is invalid")
    if boundary is not None:
        try:
            path.relative_to(boundary)
        except ValueError as exc:
            raise RuntimeError("private file is outside its declared boundary") from exc
    return info


def _private_dir(path: Path, *, boundary: Path) -> None:
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise RuntimeError("private directory is symlinked or resolves outside its declared path")
    try:
        path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("private directory is outside its declared boundary") from exc
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("private directory owner or permissions are invalid")


def _ensure_private_tree(path: Path, *, boundary: Path) -> None:
    try:
        relative = path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("runtime path is outside its frozen private root") from exc
    _private_dir(boundary, boundary=boundary.parent)
    current = boundary
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise RuntimeError("refusing symlink in the private runtime path")
        if not current.exists():
            current.mkdir(mode=0o700)
        _private_dir(current, boundary=boundary)


def _locked_binary(name: str, lock: dict[str, Any]) -> Path:
    if name == "nginx":
        record = lock.get("native_build", {}).get("nginx", {})
        binary = Path(record.get("path", ""))
    elif name == "openssl":
        prefix = Path(lock.get("native_build", {}).get("install_prefix", ""))
        binary = prefix / "bin/openssl"
    else:
        raise ValueError("unsupported frozen executable")
    expected_path = ROOT / ".runtime/crypto/install" / ("nginx/sbin/nginx" if name == "nginx" else "bin/openssl")
    expected_hash = lock.get("native_artifact_sha256", {}).get(str(binary))
    if binary != expected_path or not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError("locked project-local executable is unavailable")
    if not isinstance(expected_hash, str) or hashlib.sha256(binary.read_bytes()).hexdigest() != expected_hash:
        raise RuntimeError("locked project-local executable digest mismatch")
    return binary


def _frozen_artifact_hash(relative_path: str) -> str:
    if IS_MACOS:
        name = Path(relative_path).name
        value = _read_json(_LOCK_PATH).get("local_certificates", {}).get(name)
        if name not in {"ca.pem", "server.pem"} or not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise RuntimeError("Local macOS certificate provenance is unavailable")
        return value
    evidence = _read_json(_P01_EVIDENCE_PATH)
    if evidence.get("status") != "PASS" or evidence.get("project_id") != _PROJECT_ID:
        raise RuntimeError("P01 TLS artifact evidence is not a matching PASS record")
    artifacts = evidence.get("artifacts")
    if not isinstance(artifacts, list):
        raise RuntimeError("P01 TLS artifact index is missing")
    found = [item.get("sha256") for item in artifacts if isinstance(item, dict) and item.get("path") == relative_path]
    if len(found) != 1 or not isinstance(found[0], str) or not re.fullmatch(r"[0-9a-f]{64}", found[0]):
        raise RuntimeError("P01 TLS certificate digest is absent or ambiguous")
    certificate_name = Path(relative_path).name
    expected_certificate_hash = _EXPECTED_CERTIFICATE_SHA256.get(certificate_name)
    if expected_certificate_hash is None or found[0] != expected_certificate_hash:
        raise RuntimeError("P01 TLS certificate digest differs from the frozen P01 baseline")
    tls_evidence = [item.get("sha256") for item in artifacts if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].endswith("P01-G04-tls.json")]
    if tls_evidence != [_EXPECTED_P01_TLS_EVIDENCE_SHA256]:
        raise RuntimeError("P01 TLS baseline evidence digest differs from the frozen profile")
    return found[0]


def _tls_base_certificate(name: str) -> Path:
    lock, _, _ = _environment()
    data_root = Path(lock["runtime_data_root"])
    _private_dir(data_root, boundary=data_root.parent)
    _private_dir(_TLS_BASE, boundary=data_root)
    path = _TLS_BASE / name
    _private_file(path, 0o600, boundary=_TLS_BASE)
    relative = f".plan/evidence/raw/P01/certificates/{name}"
    if hashlib.sha256(path.read_bytes()).hexdigest() != _frozen_artifact_hash(relative):
        raise RuntimeError("private TLS certificate differs from the frozen P01 artifact")
    return path


def ca_certificate_file() -> Path:
    """Return the owned, read-only P01 CA copy after verifying its frozen hash."""
    return _tls_base_certificate("ca.pem")


def _load_profiles() -> dict[str, dict[str, Any]]:
    raw = _read_json(_PROFILE_PATH)
    profiles = raw.get("profiles")
    if raw.get("schema_version") != "1.0.0" or not isinstance(profiles, list):
        raise RuntimeError("P05 profile registry is malformed")
    if len(profiles) != len(_TLS_PORTS):
        raise RuntimeError("P05 profile registry does not contain exactly two profiles")
    lock = _read_json(_LOCK_PATH)
    dependencies = lock.get("dependencies")
    native_hashes = lock.get("native_artifact_sha256")
    if not isinstance(dependencies, list) or not isinstance(native_hashes, dict):
        raise RuntimeError("P01 build provenance is incomplete")
    dependency_commits = {item.get("id"): item.get("commit") for item in dependencies if isinstance(item, dict)}

    def locked_hash(suffix: str) -> str:
        matches = [digest for path, digest in native_hashes.items() if isinstance(path, str) and path.endswith(suffix)]
        if len(matches) != 1 or not isinstance(matches[0], str):
            raise RuntimeError("P01 native artifact provenance is absent or ambiguous")
        return matches[0]

    expected_build_evidence = {
        "source_commits": {
            "openssl": dependency_commits.get("openssl"),
            "liboqs": dependency_commits.get("liboqs"),
            "oqs_provider": dependency_commits.get("oqs-provider"),
            "curl": dependency_commits.get("curl"),
            "nginx": dependency_commits.get("nginx"),
        },
        "build_id": "p01-crypto-build-report",
        "artifact_sha256": {
            "openssl": locked_hash("/bin/openssl"),
            "curl": locked_hash("/bin/curl"),
            "nginx": locked_hash("/nginx/sbin/nginx"),
        },
        "evidence_ref": "p01-g04-tls",
        "evidence_sha256": _EXPECTED_P01_TLS_EVIDENCE_SHA256,
    }
    if any(not isinstance(value, str) or not value for value in expected_build_evidence["source_commits"].values()):
        raise RuntimeError("P01 dependency commit provenance is incomplete")
    from tools.contracts.validate import validate

    result: dict[str, dict[str, Any]] = {}
    for profile in profiles:
        if not isinstance(profile, dict):
            raise RuntimeError("P05 profile entry is not an object")
        validate("tls_profile", profile)
        profile_id = profile.get("id")
        if profile_id not in _TLS_PORTS or profile_id in result:
            raise RuntimeError("P05 profile registry has an unknown or duplicate ID")
        if (
            profile.get("expected_group") != _TLS_GROUPS[profile_id]
            or profile.get("tls_version") != "1.3"
            or profile.get("http_version") != "1.1"
            or profile.get("cipher_policy") != _CIPHER
            or profile.get("server_name") != "localhost"
            or profile.get("verify_peer") is not True
            or profile.get("verify_hostname") is not True
            or profile.get("early_data") is not False
            or profile.get("session_resumption") is not False
            or profile.get("connection_policy") != "fresh_per_packet"
            or profile.get("source_build_evidence") != expected_build_evidence
        ):
            raise RuntimeError("P05 profile contradicts the frozen TLS policy")
        result[profile_id] = profile
    if set(result) != set(_TLS_PORTS):
        raise RuntimeError("P05 profile registry is incomplete")
    return result


def resolve_profile(profile_id: str) -> dict[str, Any]:
    """Return the registered P02 TLS profile without exposing mutable registry state."""
    try:
        value = _load_profiles()[profile_id]
    except KeyError as exc:
        raise ValueError("unknown registered TLS profile") from exc
    return copy.deepcopy(value)


def endpoint_url(profile_id: str, operation: str = "verify-packet") -> str:
    """Resolve a fixed local URL; callers cannot choose host, port, or path."""
    if profile_id not in _TLS_PORTS:
        raise ValueError("unknown registered TLS profile")
    if operation not in _OPERATIONS:
        raise ValueError("unsupported bank operation")
    return f"https://localhost:{_TLS_PORTS[profile_id]}{_OPERATIONS[operation]}"


def _credential_paths() -> tuple[Path, Path]:
    return RUNTIME / "credentials/client.headers", RUNTIME / "credentials/internal.token"


def _read_credentials() -> tuple[Path, Path, str, str]:
    data_root = Path(_environment()[0]["runtime_data_root"])
    _private_dir(RUNTIME, boundary=data_root)
    directory = RUNTIME / "credentials"
    _private_dir(directory, boundary=RUNTIME)
    client_path, internal_path = _credential_paths()
    _private_file(client_path, 0o600, boundary=directory)
    _private_file(internal_path, 0o600, boundary=directory)
    client_text = client_path.read_text(encoding="ascii")
    internal_token = internal_path.read_text(encoding="ascii")
    match = re.fullmatch(r"Authorization: Bearer ([A-Za-z0-9_-]{40,100})\n", client_text)
    if not match or not _TOKEN_RE.fullmatch(internal_token):
        raise RuntimeError("private gateway credential files are malformed")
    return client_path, internal_path, match.group(1), internal_token


def credential_files() -> tuple[Path, Path]:
    """Return paths to private client Authorization and independent gateway-token files."""
    client_path, internal_path, _, _ = _read_credentials()
    return client_path, internal_path


def _guard_output(path: Path, *, boundary: Path) -> None:
    try:
        path.relative_to(boundary)
    except ValueError as exc:
        raise RuntimeError("refusing output outside the P05 private runtime") from exc
    current = path
    while current != boundary:
        if current.is_symlink():
            raise RuntimeError("refusing a symlinked P05 output path")
        current = current.parent
    if boundary.is_symlink() or boundary.resolve(strict=True) != boundary:
        raise RuntimeError("P05 runtime boundary is symlinked")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise RuntimeError("refusing unexpected P05 output file type, owner, or hardlink")


def _atomic_private_write(path: Path, content: bytes, *, boundary: Path, replace: bool) -> None:
    _guard_output(path, boundary=boundary)
    if path.exists() and not replace:
        raise FileExistsError("refusing to replace an existing private credential")
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    _guard_output(temporary, boundary=boundary)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        _private_file(temporary, 0o600, boundary=boundary)
        _guard_output(path, boundary=boundary)
        if not replace and path.exists():
            raise FileExistsError("refusing to replace an existing private credential")
        os.replace(temporary, path)
    finally:
        if temporary.exists() and not temporary.is_symlink():
            temporary.unlink()


def _ensure_private_file(path: Path, *, boundary: Path) -> None:
    _guard_output(path, boundary=boundary)
    if not path.exists():
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            pass
        else:
            os.fchmod(descriptor, 0o600)
            os.close(descriptor)
    _private_file(path, 0o600, boundary=boundary)


def _ensure_credentials() -> tuple[Path, Path, str, str]:
    data_root = Path(_environment()[0]["runtime_data_root"])
    _ensure_private_tree(RUNTIME, boundary=data_root)
    credential_dir = RUNTIME / "credentials"
    if credential_dir.is_symlink():
        raise RuntimeError("credentials directory must not be a symlink")
    if not credential_dir.exists():
        credential_dir.mkdir(mode=0o700)
    _private_dir(credential_dir, boundary=RUNTIME)
    client_path, internal_path = _credential_paths()
    if client_path.exists() or internal_path.exists():
        if not (client_path.exists() and internal_path.exists()):
            raise RuntimeError("partial gateway credential initialization; refusing to replace it")
        return _read_credentials()
    client_token = secrets.token_urlsafe(48)
    internal_token = secrets.token_urlsafe(48)
    _atomic_private_write(client_path, f"Authorization: Bearer {client_token}\n".encode("ascii"), boundary=credential_dir, replace=False)
    _atomic_private_write(internal_path, internal_token.encode("ascii"), boundary=credential_dir, replace=False)
    return _read_credentials()


def _prepare_private_logs() -> None:
    for name in ("access.jsonl", "error.txt", "startup.txt"):
        _ensure_private_file(RUNTIME / name, boundary=RUNTIME)


def _nginx_template(internal_token: str) -> str:
    if not isinstance(internal_token, str) or not _TOKEN_RE.fullmatch(internal_token):
        raise ValueError("invalid internal gateway token")
    _load_profiles()
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    replacements = {
        "@RUNTIME@": str(RUNTIME),
        "@TLS_BASE@": str(_TLS_BASE),
        "@INTERNAL_TOKEN@": internal_token,
    }
    for marker, value in replacements.items():
        if any(char in value for char in ('"', "\\", "$", "\n", "\r", ";", "{", "}")):
            raise RuntimeError("unsupported private Nginx configuration value")
        template = template.replace(marker, value)
    if "@" in template:
        raise RuntimeError("unresolved P05 Nginx template token")
    return template


def _safe_environment(lock: dict[str, Any]) -> dict[str, str]:
    env = dict(os.environ)
    for key in tuple(env):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"} or key == "SSLKEYLOGFILE":
            env.pop(key, None)
        elif key.startswith("LD_") or key in {"DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH"}:
            env.pop(key, None)
        elif key.startswith("OPENSSL_"):
            env.pop(key, None)
    prefix = Path(lock.get("native_build", {}).get("install_prefix", ""))
    expected_prefix = ROOT / ".runtime/crypto/install"
    if prefix != expected_prefix:
        raise RuntimeError("P01 OpenSSL install prefix differs from the frozen repository")
    config = prefix / "ssl/oqs-provider.cnf"
    expected_config_hash = lock.get("native_artifact_sha256", {}).get(str(config))
    if not config.is_file() or not isinstance(expected_config_hash, str) or hashlib.sha256(config.read_bytes()).hexdigest() != expected_config_hash:
        raise RuntimeError("P01 OpenSSL provider configuration digest mismatch")
    modules = prefix / "lib/ossl-modules"
    if not modules.is_dir():
        raise RuntimeError("P01 OpenSSL provider directory is unavailable")
    env["OPENSSL_CONF"] = str(config)
    env["OPENSSL_MODULES"] = str(modules)
    return env


def _nginx_test(lock: dict[str, Any]) -> None:
    binary = _locked_binary("nginx", lock)
    result = subprocess.run(
        [str(binary), "-t", "-p", str(RUNTIME) + "/", "-c", str(RUNTIME / "nginx.conf")],
        cwd=ROOT,
        env=_safe_environment(lock),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
        check=False,
        umask=0o077,
    )
    if result.returncode != 0:
        raise RuntimeError("locked Nginx rejected the private P05 configuration")


def init() -> dict[str, Any]:
    """Create private credentials and configuration; this never starts Nginx."""
    lock, _, _ = _environment()
    _locked_binary("nginx", lock)
    _tls_base_certificate("ca.pem")
    _tls_base_certificate("server.pem")
    _private_file(_TLS_BASE / "server.key.pem", 0o600, boundary=_TLS_BASE)
    client_path, internal_path, _, internal_token = _ensure_credentials()
    body_temp = RUNTIME / "client_body_temp"
    _ensure_private_tree(body_temp, boundary=Path(lock["runtime_data_root"]))
    _prepare_private_logs()
    config_path = RUNTIME / "nginx.conf"
    content = _nginx_template(internal_token).encode("utf-8")
    _guard_output(config_path, boundary=RUNTIME)
    if config_path.exists():
        _private_file(config_path, 0o600, boundary=RUNTIME)
        if config_path.read_bytes() != content:
            raise RuntimeError("existing P05 Nginx config differs; refusing silent replacement")
    else:
        _atomic_private_write(config_path, content, boundary=RUNTIME, replace=False)
    _nginx_test(lock)
    return {
        "status": "initialized",
        "started": False,
        "client_header_file": client_path,
        "gateway_token_file": internal_path,
        "profiles": list(_TLS_PORTS),
    }


def _process_info(pid: int) -> dict[str, Any]:
    if IS_MACOS:
        return host.gateway_info(pid)
    proc = Path("/proc") / str(pid)
    fields = (proc / "stat").read_text(encoding="ascii").rpartition(")")[2].split()
    return {
        "pid": pid,
        "starttime": fields[19],
        "pgid": int(fields[2]),
        "session": int(fields[3]),
        "exe": str((proc / "exe").resolve()),
        "command": (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8"),
    }


def _owned_process() -> dict[str, Any] | None:
    lock, _, _ = _environment()
    if not RUNTIME.exists():
        return None
    if RUNTIME.is_symlink():
        raise RuntimeError("P05 runtime root must not be a symlink")
    _private_dir(RUNTIME, boundary=Path(lock["runtime_data_root"]))
    owner_path = RUNTIME / "process.json"
    _guard_output(owner_path, boundary=RUNTIME)
    if not owner_path.exists():
        return None
    _private_file(owner_path, 0o600, boundary=RUNTIME)
    saved = _read_json(owner_path)
    try:
        current = _process_info(int(saved["pid"]))
    except (FileNotFoundError, ProcessLookupError, PermissionError) as exc:
        raise RuntimeError("P05 PID metadata is stale; refusing to signal or replace it") from exc
    binary = str(_locked_binary("nginx", lock).resolve())
    if any(saved.get(name) != current.get(name) for name in ("pid", "starttime", "pgid", "session", "exe")):
        raise RuntimeError("P05 process identity changed; refusing to signal it")
    if current["exe"] != binary or str(RUNTIME / "nginx.conf") not in current["command"]:
        raise RuntimeError("PID is not the owned P05 Nginx process")
    if current["pgid"] != current["pid"] or current["session"] != current["pid"]:
        raise RuntimeError("P05 Nginx is not the isolated session leader")
    return current


def start() -> dict[str, Any]:
    """Start only the private P05 Nginx instance after identity/config checks."""
    global _PROCESS
    lock, _, _ = _environment()
    existing = _owned_process()
    if existing is not None:
        return {"status": "running", "pid": existing["pid"], "ports": list(_TLS_PORTS.values())}
    init()
    for port in _TLS_PORTS.values():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", port))
    _nginx_test(lock)
    startup_path = RUNTIME / "startup.txt"
    _guard_output(startup_path, boundary=RUNTIME)
    descriptor = os.open(startup_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "ab") as startup_log:
        process = subprocess.Popen(
            [str(_locked_binary("nginx", lock)), "-p", str(RUNTIME) + "/", "-c", str(RUNTIME / "nginx.conf")],
            cwd=ROOT,
            env=_safe_environment(lock),
            stdin=subprocess.DEVNULL,
            stdout=startup_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            umask=0o077,
        )
        _PROCESS = process
    for _ in range(50):
        if process.poll() is not None:
            raise RuntimeError("P05 Nginx exited during startup; inspect the private startup log")
        try:
            current = _process_info(process.pid)
        except (FileNotFoundError, ProcessLookupError):
            time.sleep(0.1)
            continue
        if current["exe"] == str(_locked_binary("nginx", lock).resolve()) and str(RUNTIME / "nginx.conf") in current["command"]:
            if current["pgid"] != current["pid"] or current["session"] != current["pid"]:
                raise RuntimeError("P05 Nginx did not enter its isolated session")
            _atomic_private_write((RUNTIME / "process.json"), (json.dumps(current, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"), boundary=RUNTIME, replace=False)
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("could not establish P05 Nginx process identity")
    for port in _TLS_PORTS.values():
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            try:
                stop()
            except RuntimeError as exc:
                raise RuntimeError("P05 listener did not become ready and owned Nginx could not be stopped") from exc
            raise RuntimeError("P05 Nginx listener did not become ready")
    return {"status": "running", "pid": process.pid, "ports": list(_TLS_PORTS.values())}


def stop() -> dict[str, Any]:
    """Stop only the process group whose frozen P05 identity still matches."""
    process = _owned_process()
    if process is None:
        return {"status": "stopped"}
    os.killpg(process["pgid"], signal.SIGTERM)
    for _ in range(100):
        active = False
        for proc in (Path("/proc") / str(pid) for pid in host.pids()):
            if not proc.name.isdigit():
                continue
            try:
                fields = (proc / "stat").read_text(encoding="ascii").rpartition(")")[2].split()
                if int(fields[2]) == process["pgid"] and fields[0] != "Z":
                    active = True
                    break
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        if not active:
            owner_path = RUNTIME / "process.json"
            _private_file(owner_path, 0o600, boundary=RUNTIME)
            owner_path.unlink()
            return {"status": "stopped"}
        time.sleep(0.1)
    raise RuntimeError("P05 Nginx process group did not stop; refusing to escalate signal")


def status() -> dict[str, Any]:
    """Report P05 process identity without starting or stopping services."""
    process = _owned_process()
    if process is None:
        return {"status": "stopped", "ports": list(_TLS_PORTS.values())}
    return {"status": "running", "pid": process["pid"], "ports": list(_TLS_PORTS.values())}


def _normal_group(value: Any) -> str:
    if not isinstance(value, str) or not value or "," in value:
        raise ValueError("missing, non-string, or list-valued negotiated TLS group")
    normalized = {
        "x25519": "X25519",
        "0x001d": "X25519",
        "x25519mlkem768": "X25519MLKEM768",
        "0x11ec": "X25519MLKEM768",
    }.get(value.lower())
    if normalized is None:
        raise ValueError("unknown negotiated TLS group")
    return normalized


def _validate_access_event(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(_LOG_FIELDS):
        raise ValueError("TLS access event has an unexpected field set")
    if not _REQUEST_ID_RE.fullmatch(value["nginx_request_id"]):
        raise ValueError("TLS access event request ID is invalid")
    profile_id = value["profile_id"]
    if profile_id not in _TLS_PORTS:
        raise ValueError("TLS access event profile is unknown")
    if value["protocol"] != "TLSv1.3" or value["cipher"] != _CIPHER:
        raise ValueError("TLS access event protocol or cipher violates the frozen profile")
    group = _normal_group(value["group"])
    if group != _TLS_GROUPS[profile_id]:
        raise ValueError("actual TLS group does not match the selected profile")
    for field in ("connection_id", "connection_requests", "session_reused", "early_data", "status", "upstream_status"):
        if not isinstance(value[field], str):
            raise ValueError("TLS access event has a non-string field")
    if not re.fullmatch(r"[0-9]+", value["connection_id"]):
        raise ValueError("TLS connection ID is invalid")
    if value["connection_requests"] != "1":
        raise ValueError("TLS request did not use a fresh connection")
    if value["session_reused"] not in {".", ""} or value["early_data"] not in {"0", "", "."}:
        raise ValueError("TLS session resumption or early data was observed")
    if not re.fullmatch(r"[1-5][0-9]{2}", value["status"]):
        raise ValueError("TLS access event HTTP status is invalid")
    if value["upstream_status"] not in {"", "-"} and not re.fullmatch(r"[1-5][0-9]{2}", value["upstream_status"]):
        raise ValueError("TLS access event upstream status is invalid")
    is_success = 200 <= int(value["status"]) < 300 and value["upstream_status"] == value["status"]
    for field in ("run_id", "packet_id", "client_request_id"):
        identifier = value[field]
        if not isinstance(identifier, str):
            raise ValueError("TLS access event correlation field is not a string")
        if identifier in {"", "-"} and not is_success:
            continue
        if is_success:
            if not _UUID_RE.fullmatch(identifier) or str(uuid.UUID(identifier)) != identifier:
                raise ValueError("successful TLS event lacks valid upstream UUID correlation")
        elif identifier and (not _UUID_RE.fullmatch(identifier) or str(uuid.UUID(identifier)) != identifier):
            raise ValueError("TLS error event contains an invalid correlation UUID")
    normalized = dict(value)
    normalized["group"] = group
    return normalized


def read_access_event(nginx_request_id: str) -> dict[str, Any]:
    """Wait at most two seconds for exactly one parsed private Nginx access event."""
    if not isinstance(nginx_request_id, str) or not _REQUEST_ID_RE.fullmatch(nginx_request_id):
        raise ValueError("invalid Nginx request correlation ID")
    data_root = Path(_environment()[0]["runtime_data_root"])
    _private_dir(RUNTIME, boundary=data_root)
    path = RUNTIME / "access.jsonl"
    if path.is_symlink():
        raise RuntimeError("P05 access log must not be a symlink")
    deadline = time.monotonic() + 2.0
    last_signature: tuple[int, int] | None = None
    marker = b'"nginx_request_id":"' + nginx_request_id.encode("ascii") + b'"'
    while True:
        matches: list[tuple[bytes, dict[str, Any]]] = []
        if path.exists():
            info = _private_file(path, 0o600, boundary=RUNTIME)
            signature = (info.st_size, info.st_mtime_ns)
            if info.st_size > _MAX_ACCESS_LOG_BYTES:
                raise ValueError("private TLS access log exceeds the bounded parser size")
            if signature != last_signature:
                with path.open("rb") as stream:
                    for raw_line in stream:
                        if len(raw_line) > 8192:
                            if marker in raw_line:
                                raise ValueError("matching TLS access event exceeds the bounded line size")
                            continue
                        if not raw_line.endswith(b"\n"):
                            continue
                        try:
                            value = json.loads(raw_line.decode("utf-8"), object_pairs_hook=_pairs_no_duplicates)
                        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                            if marker in raw_line:
                                raise ValueError("matching TLS access event is malformed")
                            continue
                        if isinstance(value, dict) and value.get("nginx_request_id") == nginx_request_id:
                            matches.append((raw_line, value))
                last_signature = signature
        if len(matches) > 1:
            raise ValueError("Nginx request ID matched more than one trusted access event")
        if matches:
            raw_line, event = matches[0]
            validated = _validate_access_event(event)
            validated["raw_line"] = raw_line.decode("utf-8")
            validated["line_sha256"] = hashlib.sha256(raw_line).hexdigest()
            return validated
        if time.monotonic() >= deadline:
            raise TimeoutError("trusted Nginx access event was not flushed within two seconds")
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


def certificate_metadata() -> dict[str, Any]:
    """Return public P01 certificate facts; never reads or reports private keys."""
    lock, _, _ = _environment()
    ca_path = _tls_base_certificate("ca.pem")
    server_path = _tls_base_certificate("server.pem")
    _private_file(_TLS_BASE / "server.key.pem", 0o600, boundary=_TLS_BASE)
    binary = _locked_binary("openssl", lock)
    env = _safe_environment(lock)
    try:
        details = subprocess.run(
            [str(binary), "x509", "-in", str(server_path), "-noout", "-text"],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=True,
            text=True,
            encoding="utf-8",
        ).stdout
        ca_details = subprocess.run(
            [str(binary), "x509", "-in", str(ca_path), "-noout", "-text"],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=True,
            text=True,
            encoding="utf-8",
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("locked OpenSSL could not inspect the public P01 certificate chain") from exc
    if "id-ecPublicKey" not in details or "prime256v1" not in details or "ecdsa-with-SHA256" not in details:
        raise RuntimeError("P01 server certificate public algorithms differ from the frozen baseline")
    if "DNS:localhost" not in details or "CA:TRUE" not in ca_details:
        raise RuntimeError("P01 certificate names or CA constraints are invalid")
    server_pem = server_path.read_bytes()
    ca_pem = ca_path.read_bytes()
    server_der = ssl.PEM_cert_to_DER_cert(server_pem.decode("ascii"))
    ca_der = ssl.PEM_cert_to_DER_cert(ca_pem.decode("ascii"))
    return {
        "server_name": "localhost",
        "public_key_type": "ECDSA P-256",
        "issuer_signature_algorithm": "ecdsa-with-SHA256",
        "handshake_certificate_verify_algorithm": None,
        "handshake_certificate_verify_reason": "not measured",
        "server_certificate_der_sha256": hashlib.sha256(server_der).hexdigest(),
        "server_certificate_pem_sha256": hashlib.sha256(server_pem).hexdigest(),
        "ca_certificate_der_sha256": hashlib.sha256(ca_der).hexdigest(),
        "ca_certificate_pem_sha256": hashlib.sha256(ca_pem).hexdigest(),
        "same_chain_for_both_profiles": True,
    }


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "start", "stop", "status"))
    args = parser.parse_args()
    result = {"init": init, "start": start, "stop": stop, "status": status}[args.action]()
    print(json.dumps(result, ensure_ascii=False, default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
