"""Benchmark-only bindings on the existing frozen TLS stack and private CA."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import resource
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from native.core.process_control import stop_group
from native.platform_support import IS_MACOS, WSL_TLS_PORT_OFFSET, is_pure_wsl, loader_environment
from tools.contracts.errors import ContractError
from tools.transport import host
from tools.transport.curl import _safe_environment

from . import gateway as base
from . import ngcc, reference_bindings, reference_materials
from .backends import openhitls, reference, registered
from .inspection import inspection, invalidate, once_per_inspection

if TYPE_CHECKING:
    from benchmark.network import NamespaceLease

ROOT = base.ROOT
RUNTIME = base.RUNTIME.parent / "benchmark/gateway"
REGISTRY = ROOT / "profiles/tls/benchmark_profiles.json"
RECEIVER_PATH = "/api/pqc/v1/bench-receiver/packets"
FIXED_BINDINGS = {
    "bench-ecdsa-x25519": ("ke-x25519", "auth-ecdsa-p256", 22443, "X25519"),
    "bench-ecdsa-x25519mlkem768": ("ke-x25519-mlkem768", "auth-ecdsa-p256", 23443, "X25519MLKEM768"),
    "bench-mldsa65-x25519": ("ke-x25519", "auth-mldsa65", 24443, "X25519"),
    "bench-mldsa65-x25519mlkem768": ("ke-x25519-mlkem768", "auth-mldsa65", 25443, "X25519MLKEM768"),
}
_SEAL = object()
_PROCESS: subprocess.Popen | None = None
# Loading all Reference certificates is slower than a small TLS registry,
# especially on WSL's mounted filesystem. Bound both parses by the same budget.
GATEWAY_START_TIMEOUT = 60


def reference_active() -> bool:
    return all((reference.prefix().parent / name).is_file() for name in ("provider-build-report.json", "transport-build-report.json"))


def runtime_binary(relative: str, backend_id: str | None = None) -> Path:
    if backend_id is not None:
        return registered()[backend_id].prefix() / relative
    return (reference.prefix() if reference_active() else ROOT / ".runtime/crypto/install") / relative


@once_per_inspection
def registry(backend_id: str | None = None) -> list[dict]:
    rows = _registry(backend_id)
    if is_pure_wsl():
        return [{**row, "port": row["port"] + WSL_TLS_PORT_OFFSET} for row in rows]
    return rows


def _registry(backend_id: str | None = None) -> list[dict]:
    if backend_id is not None:
        if backend_id not in registered() or (backend_id == reference.BACKEND_ID and not reference_active()):
            return []
        return reference_bindings.bindings(backend_id)
    extra = [row for key in registered() if key != reference.BACKEND_ID for row in reference_bindings.bindings(key)]
    if reference_active():
        return reference_bindings.bindings() + extra
    value = json.loads(REGISTRY.read_text())
    rows = value.get("profiles")
    if value.get("registry_version") != 1 or not isinstance(rows, list) or len(rows) != len(FIXED_BINDINGS):
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark TLS registry is invalid")
    seen = set()
    for row in rows:
        expected = FIXED_BINDINGS.get(row.get("id"))
        if (
            expected is None
            or row["id"] in seen
            or set(row) != {"id", "key_establishment_id", "tls_authentication_id", "port", "server_name", "expected_group"}
            or row["server_name"] != "localhost"
            or tuple(row[key] for key in ("key_establishment_id", "tls_authentication_id", "port", "expected_group")) != expected
        ):
            raise ContractError("PROFILE_UNVERIFIED", "TLS binding differs from its registered target")
        seen.add(row["id"])
    return rows + ngcc.bindings() + extra


def profile_row(profile_id: str) -> dict | None:
    if reference_bindings.TRIAL_PROFILE.fullmatch(profile_id):
        try:
            row = reference_bindings.trial_binding(profile_id)
        except ValueError:
            return None
        return {**row, "port": row["port"] + (WSL_TLS_PORT_OFFSET if is_pure_wsl() else 0)}
    # The backend is encoded in generated profile IDs; never use the request
    # value as a module name or path. Older IDs use the historical registry.
    for backend_id in registered():
        prefix = "bench-ref-" if backend_id == reference.BACKEND_ID else f"bench-{backend_id}-"
        if profile_id.startswith(prefix):
            return next((row for row in registry(backend_id) if row["id"] == profile_id), None)
    return next((row for row in registry() if row["id"] == profile_id), None)


@once_per_inspection
def listening_profiles() -> list[dict]:
    """Keep a failed experimental certificate from preventing every other listener from starting."""
    rows = []
    for row in registry():
        # The shared master uses the default TLS library. Other libraries run
        # in the worker's per-experiment gateway with their own libssl.
        if row.get("tls_backend_id", reference.BACKEND_ID) != reference.BACKEND_ID:
            continue
        if row.get("experimental_signature"):
            identity = row["tls_authentication_id"]
            if not reference_materials.experimental_ready(identity):
                continue
        rows.append(row)
    return rows


def process_environment(profile_id: str | None = None) -> dict[str, str]:
    if profile_id is not None:
        row = profile_row(profile_id)
        if row is None:
            raise ContractError("PROFILE_UNVERIFIED", "Unknown benchmark TLS binding")
        if row.get("tls_backend_id"):
            return registered()[row["tls_backend_id"]].environment(_safe_environment())
        return _safe_environment(ngcc=bool(row.get("ngcc")))
    if reference_active():
        return reference.environment(_safe_environment())
    return _safe_environment(ngcc=any(row.get("ngcc") for row in registry()))


def server_environment(backend_id: str | None) -> dict[str, str]:
    return registered()[backend_id].environment(_safe_environment()) if backend_id is not None else process_environment()


def _allowed_owned_ports() -> set[int]:
    # Stable reservation, independent of a pending registry or report revision.
    offset = WSL_TLS_PORT_OFFSET if is_pure_wsl() else 0
    ports = {row[2] for row in FIXED_BINDINGS.values()} | set(range(26001, 26121)) | set(range(28000, min(45000, 65536 - offset)))
    return {port + offset for port in ports}


def _shared_master_executables() -> set[str]:
    # Recognize an owned master even if a different generation was qualified
    # while it was running. Only the active generation can host new profiles.
    return {str((ROOT / ".runtime" / name / "install/nginx/sbin/nginx").resolve()) for name in ("crypto", "tls-reference", "tls-reference-native")}


def _store():
    from benchmark.store import Store

    return Store()


@once_per_inspection
def _runtime_facts(backend_id: str | None = None, *, exploratory: bool = False) -> dict:
    if backend_id is not None:
        runtime = registered()[backend_id]
        if exploratory:
            # The build report hashes already bind the checked artifacts. Avoid
            # copying hundreds of paths into each case of the same experiment.
            return {key: value for key, value in runtime.runtime_facts(require_validation=False).items() if key != "artifacts"}
        return runtime.runtime_facts()
    if reference_active():
        return reference.runtime_facts()
    lock, _, _ = base._environment()
    prefix = ROOT / ".runtime/crypto/install"
    artifacts = {name: prefix / relative for name, relative in {"curl": "bin/curl", "openssl": "bin/openssl", "nginx": "nginx/sbin/nginx", "provider_config": "ssl/oqs-provider.cnf"}.items()}
    checksums = {}
    for name, path in artifacts.items():
        expected = lock["native_artifact_sha256"].get(str(path))
        if path.is_symlink() or path.resolve(strict=True) != path or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ContractError("SOURCE_UNVERIFIED", "A locked TLS runtime artifact changed")
        checksums[name] = expected
    libraries = []
    for path_text, checksum in lock["native_artifact_sha256"].items():
        path = Path(path_text)
        if path.is_relative_to(prefix / "lib"):
            if not path.is_file() or not path.resolve().is_relative_to(prefix / "lib") or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
                raise ContractError("SOURCE_UNVERIFIED", "A locked TLS runtime library changed or is missing")
            libraries.append({"path": str(path), "sha256": checksum})
    return {
        "artifact_sha256": checksums,
        "library_artifacts": libraries,
        "declared_versions": {
            name.replace("-", "_"): next((row.get("version", row.get("tag")) for row in lock["dependencies"] if row.get("id") == name), None)
            for name in ("openssl", "curl", "nginx", "liboqs", "oqs-provider")
        },
        **_actual_runtime(tuple(sorted(checksums.items()))),
    }


@lru_cache(maxsize=4)
def _actual_runtime(artifacts: tuple) -> dict:
    """Query the exact verified binaries, and resolve their real shared libraries."""
    prefix = ROOT / ".runtime/crypto/install"

    def run(argv: list[str]) -> str:
        value = subprocess.run(argv, capture_output=True, env=_safe_environment(), timeout=15)
        if value.returncode or len(value.stdout) + len(value.stderr) > 1024 * 1024:
            raise ContractError("SOURCE_UNVERIFIED", "Cannot inspect the locked TLS runtime")
        return (value.stdout + value.stderr).decode(errors="strict")

    versions = {
        "openssl": run([str(prefix / "bin/openssl"), "version"]).strip(),
        "curl": run([str(prefix / "bin/curl"), "--version"]).splitlines()[0],
        "nginx": run([str(prefix / "nginx/sbin/nginx"), "-V"]).splitlines()[:3],
    }
    providers = run([str(prefix / "bin/openssl"), "list", "-providers", "-verbose"])
    schemes = run([str(prefix / "bin/openssl"), "list", "-tls-signature-algorithms", "-tls1_3"])
    if "mldsa65" not in schemes.lower() or "OpenSSL/3.5.9" not in versions["curl"] or "OpenSSL 3.5.9" not in versions["openssl"] or "default" not in providers:
        raise ContractError("SOURCE_UNVERIFIED", "Locked native ML-DSA TLS capability is absent")
    linkage = []
    for name, relative in (("curl", "bin/curl"), ("openssl", "bin/openssl"), ("nginx", "nginx/sbin/nginx")):
        text = run(["/usr/bin/ldd", str(prefix / relative)])
        rows = []
        for soname, target in re.findall(r"(lib(?:ssl|crypto|oqs)[^\s]*)\s*=>\s*(/[^\s]+)", text):
            if not Path(target).resolve(strict=True).is_relative_to(prefix / "lib"):
                raise ContractError("SOURCE_UNVERIFIED", "TLS binary loads a crypto library outside its locked prefix")
            rows.append({"soname": soname, "path": str(Path(target).resolve())})
        if name in {"curl", "openssl"} and not any(row["soname"].startswith("libssl.") for row in rows):
            raise ContractError("SOURCE_UNVERIFIED", "TLS shared-library linkage is missing")
        linkage.append({"binary": name, "crypto_libraries": rows, "linkage": "shared" if rows else "static_crypto_in_locked_binary"})
    return {"versions": versions, "providers": providers.strip(), "tls_signature_algorithms": schemes.strip(), "linkage": linkage}


def client_material(profile_id: str) -> tuple[Path, Path, Path]:
    row = profile_row(profile_id)
    if row is None:
        raise ContractError("PROFILE_UNVERIFIED", "Unknown Benchmark TLS binding")
    backend_id = row.get("tls_backend_id")
    _runtime_facts(backend_id, exploratory=bool(reference_bindings.TRIAL_PROFILE.fullmatch(profile_id)))
    headers, _ = base.credential_files()
    if backend_id:
        client = Path(sys.executable) if backend_id == openhitls.BACKEND_ID else runtime_binary("bin/curl", backend_id)
        return client, reference_materials.ca_file(row["tls_authentication_id"], backend_id), headers
    return ROOT / ".runtime/crypto/install/bin/curl", base.ca_certificate_file(), headers


def profile_facts(profile_id: str, *, group_id: str | None = None) -> dict:
    row = profile_row(profile_id)
    if row is None:
        raise ContractError("PROFILE_UNVERIFIED", "Unknown Benchmark TLS binding")
    runtime = _runtime_facts(row.get("tls_backend_id"), exploratory=bool(reference_bindings.TRIAL_PROFILE.fullmatch(profile_id)))
    if not row.get("reference") and any(item.get("ngcc") for item in registry()):
        runtime = {**runtime, "ngcc_gateway_extension": ngcc.runtime_facts(), "client_stack": "ngcc" if row.get("ngcc") else "baseline"}
    store = _store()
    root = RUNTIME if group_id is None else store.group_path(group_id) / "network"
    config = store.read(root / config_name(row.get("tls_backend_id")), 8 * 1024 * 1024)
    from .benchmark_materials import certificate_metadata

    certificate = reference_materials.certificate_metadata(row["tls_authentication_id"], row["tls_backend_id"]) if row.get("reference") else certificate_metadata(row["tls_authentication_id"])
    if row.get("reference") and not reference_bindings.TRIAL_PROFILE.fullmatch(profile_id):
        reference.require_pqc_chain(row["tls_mode"], certificate["pqc_leaf"], certificate["pqc_ca"])
    from benchmark.types import digest

    return {
        **row,
        "tls_version": "1.3",
        "http_version": "1.1",
        "cipher": row.get("cipher", "TLS_AES_128_GCM_SHA256"),
        "connection_policy": "fresh_per_packet",
        "verify_peer": True,
        "verify_hostname": True,
        "session_resumption": False,
        "early_data": False,
        "runtime": runtime,
        "runtime_id": digest(runtime),
        "gateway_config_sha256": hashlib.sha256(config).hexdigest(),
        "certificate": certificate,
        "configured_authentication_id": row["tls_authentication_id"],
        "observed_certificate_verify_scheme": None,
        "observed_certificate_verify_reason": "not_exposed_by_transport",
    }


def resolve_profile(profile_id: str, *, require_full_chain: bool = False, group_id: str | None = None) -> dict:
    value = profile_facts(profile_id, group_id=group_id) if group_id else profile_facts(profile_id)
    store = _store()
    root = RUNTIME if group_id is None else store.group_path(group_id) / "network"
    try:
        probe = store.read_json(root / "bindings" / (profile_id + ".json"), 65536)
    except FileNotFoundError as error:
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark binding has not passed a verified handshake") from error
    from benchmark.types import TLS_METHODS, digest

    if probe.get("profile_fingerprint") != digest(value) or probe.get("ca_hostname_verified") is not True or probe.get("actual_group") != value["expected_group"]:
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark binding diagnosis is missing or stale")
    if require_full_chain:
        try:
            chain = store.read_json(RUNTIME / "bindings" / (profile_id + "-fullchain.json"), 65536)
        except FileNotFoundError as error:
            raise ContractError("PROFILE_UNVERIFIED", "Binding awaits a real 100-message full-chain qualification") from error
        if (
            chain.get("profile_fingerprint") != digest(value)
            or chain.get("confirmed_count") != 100
            or (chain.get("method") not in TLS_METHODS and chain.get("verified_count") != 100)
            or chain.get("status") != "success"
        ):
            raise ContractError("PROFILE_UNVERIFIED", "Full-chain qualification is missing or stale")
    return {**value, "probe": probe}


def _template(token: str, network_root: Path | None = None, profile_ids: set[str] | None = None, *, namespaced: bool = True) -> str:
    template = (ROOT / "profiles/tls/benchmark-nginx.conf.template").read_text()
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", token):
        raise ContractError("UNAUTHORIZED", "Gateway credential is not valid")
    target_root = RUNTIME if network_root is None else network_root
    if network_root is not None:
        group_config = _store().read_json(network_root.parent / "config.json")
        if group_config.get("draft", {}).get("sampling_policy") == "planned_cycles":
            template = template.replace("keepalive_timeout 0;", "keepalive_timeout 30s;\n    keepalive_requests 2100;\n    keepalive_time 60s;")
    if network_root is not None and network_root != _store().group_path(network_root.parent.name) / "network":
        raise ContractError("KEY_REF_INVALID", "Namespace gateway configuration escaped its group")
    isolated = network_root is not None and namespaced
    listen_ip = "10.231.0.6" if isolated else "127.0.0.1"
    api_port = int(os.environ.get("NGCC_BENCH_API_PORT", 20999))
    proxy_target = f"http://unix:{RUNTIME / 'receiver.sock'}:{RECEIVER_PATH}" if isolated else f"http://127.0.0.1:{api_port}"
    servers = []
    from .benchmark_materials import paths

    groups = {}
    selected = listening_profiles() if profile_ids is None else _selected_profiles(profile_ids)
    for row in selected:
        key = (row["tls_authentication_id"], row.get("tls_mode"), row.get("cipher"), row.get("signature_scheme")) if row.get("reference") else (row["id"],)
        groups.setdefault(key, []).append(row)
    for profiles in groups.values():
        row = profiles[0]
        if row.get("reference"):
            certificate, private_key = reference_materials.paths(row["tls_authentication_id"], row.get("tls_backend_id", reference.BACKEND_ID))
        else:
            certificate, private_key = paths(row["tls_authentication_id"])
        from .benchmark_materials import algorithms

        scheme = row["signature_scheme"] if row.get("reference") else _signature_algorithms(algorithms()[row["tls_authentication_id"]][3])
        listeners = "\n            ".join(f"listen {listen_ip}:{port} ssl;" for port in dict.fromkeys(profile["port"] for profile in profiles))
        curves = ":".join(dict.fromkeys(profile["expected_group"] for profile in profiles))
        servers.append(f'''server {{
            {listeners}
            server_name localhost;
            ssl_ecdh_curve {curves};
            ssl_conf_command Ciphersuites {row.get("cipher", "TLS_AES_128_GCM_SHA256")};
            ssl_conf_command SignatureAlgorithms {scheme};
            ssl_certificate "{certificate}";
            ssl_certificate_key "{private_key}";
            add_header X-PQFIN-Request-ID $request_id always;
            location = {RECEIVER_PATH} {{
                limit_except POST {{ deny all; }}
                proxy_pass {proxy_target};
                proxy_http_version 1.1;
                proxy_pass_request_headers off;
                proxy_set_header Host localhost;
                proxy_set_header Connection close;
                proxy_set_header Content-Type application/json;
                proxy_set_header Content-Length $content_length;
                proxy_set_header Authorization $http_authorization;
                proxy_set_header X-PQFIN-Internal-Token "{token}";
                proxy_set_header X-PQFIN-Request-ID $request_id;
                proxy_set_header X-PQFIN-TLS-Profile $bench_profile;
                proxy_set_header X-PQFIN-TLS-Version $ssl_protocol;
                proxy_set_header X-PQFIN-TLS-Group $ssl_curve;
                proxy_set_header X-PQFIN-TLS-Cipher $ssl_cipher;
                proxy_set_header X-PQFIN-Connection-ID $connection;
                proxy_set_header X-PQFIN-Connection-Requests $connection_requests;
                proxy_set_header X-PQFIN-Session-Reused $ssl_session_reused;
                proxy_set_header X-PQFIN-Early-Data $bench_early_data;
                proxy_hide_header Authorization;
                proxy_hide_header X-PQFIN-Internal-Token;
                proxy_buffering off;
            }}
            location / {{ deny all; }}
        }}''')
    if network_root is None:
        forwarded = "\n".join(
            f"proxy_set_header X-PQFIN-{name} $http_x_pqfin_{name.lower().replace('-', '_')};"
            for name in ("Internal-Token", "Request-ID", "TLS-Profile", "TLS-Version", "TLS-Group", "TLS-Cipher", "Connection-ID", "Connection-Requests", "Session-Reused", "Early-Data")
        )
        servers.append(f"""server {{
            listen unix:{RUNTIME / "receiver.sock"};
            server_name localhost;
            access_log off;
            location = {RECEIVER_PATH} {{
                limit_except POST {{ deny all; }}
                proxy_pass http://127.0.0.1:{int(os.environ.get("NGCC_BENCH_API_PORT", 20999))};
                proxy_http_version 1.1;
                proxy_pass_request_headers off;
                proxy_set_header Host localhost;
                proxy_set_header Connection close;
                proxy_set_header Content-Type application/json;
                proxy_set_header Content-Length $content_length;
                proxy_set_header Authorization $http_authorization;
                {forwarded}
                proxy_buffering off;
            }}
            location / {{ deny all; }}
        }}""")
    mappings = "\n".join(
        "\n".join(f'"{row["port"]}:{alias}" {row["id"]};' for alias in row.get("group_aliases", [row["expected_group"]])) if row.get("reference") else f"~^{row['port']}: {row['id']};"
        for row in selected
    )
    return template.replace("@RUNTIME@", str(target_root)).replace("@TLS_BASE@", str(base.RUNTIME.parent / "tls-base")).replace("@PROFILE_MAP@", mappings).replace("@SERVERS@", "\n".join(servers))


def _selected_profiles(profile_ids: set[str], backend_id: str | None = None) -> list[dict]:
    trial_ids = {identity for identity in profile_ids if reference_bindings.TRIAL_PROFILE.fullmatch(identity)}
    if not trial_ids:
        return [row for row in registry(backend_id) if row["id"] in profile_ids] if profile_ids else []
    if len(profile_ids) != 1:
        raise ContractError("PROFILE_MISMATCH", "A trial gateway serves one selected TLS binding at a time")
    row = profile_row(next(iter(trial_ids)))
    return [row] if row is not None else []


def namespace_configuration(group_id: str, *, namespaced: bool = True, profile_id: str | None = None) -> bytes:
    _, internal = base.credential_files()
    store = _store()
    group = store.group_path(group_id)
    config = store.read_json(group / "config.json")
    selected = {case["tls_profile_id"] for case in config["cases"]}
    if profile_id is not None:
        if profile_id not in selected:
            raise ContractError("PROFILE_MISMATCH", "Selected TLS binding is outside this group")
        selected = {profile_id}
    rows = _selected_profiles(selected, config.get("draft", {}).get("tls_backend_id"))
    ids = {row.get("tls_backend_id") for row in rows}
    if {row["id"] for row in rows} != selected or len(ids) != 1:
        raise ContractError("PROFILE_MISMATCH", "One registered TLS library is required per experiment gateway")
    backend_id = ids.pop()
    configured = config.get("draft", {}).get("tls_backend_id")
    if configured != backend_id and (configured is not None or backend_id != reference.BACKEND_ID):
        raise ContractError("PROFILE_MISMATCH", "Selected gateway differs from the experiment TLS backend or topology")
    if namespaced and backend_id not in (None, reference.BACKEND_ID):
        raise ContractError("PROFILE_MISMATCH", "Selected backend requires a loopback experiment")
    _runtime_facts(backend_id, exploratory=bool(profile_id and reference_bindings.TRIAL_PROFILE.fullmatch(profile_id)))
    if backend_id == openhitls.BACKEND_ID:
        profiles = []
        for row in rows:
            certificate, private_key = reference_materials.paths(row["tls_authentication_id"], backend_id)
            profiles.append({**row, "certificate": str(certificate), "private_key": str(private_key)})
        document = {"profiles": profiles, "access_log": str(group / "network/access.jsonl"), "internal_token_file": str(internal), "upstream_port": int(os.environ.get("NGCC_BENCH_API_PORT", 20999))}
        return json.dumps(document, sort_keys=True).encode()
    return _template(internal.read_text().strip(), group / "network", selected, namespaced=namespaced).encode()


def config_name(backend_id: str | None) -> str:
    return "openhitls.json" if backend_id == openhitls.BACKEND_ID else "nginx.conf"


def prepare_selected_authentication(identity: str, backend_id: str = reference.BACKEND_ID) -> None:
    """Prepare an experimental certificate when its first experiment starts."""
    if backend_id == reference.BACKEND_ID and not reference_active():
        return
    cert, key = reference_materials.paths(identity, backend_id)
    complete = all(path.is_file() for path in (cert, key, reference_materials.ca_file(identity, backend_id)))
    row = reference_materials.authentication(identity, backend_id)
    if complete and (row.get("validation_status") != "experimental" or reference_materials.experimental_ready(identity, backend_id)):
        return
    reference_materials.prepare([identity], backend_id=backend_id)
    invalidate()


@inspection()
def activate_selected_profiles(profile_ids: set[str]) -> None:
    """Reload the owned master only if newly prepared certificates need listeners."""
    if any(row["id"] in profile_ids and row.get("tls_backend_id", reference.BACKEND_ID) != reference.BACKEND_ID for row in registry()):
        raise ContractError("PROFILE_UNVERIFIED", "所选 TLS 后端需要实验专用网关")
    if not reference_active():
        return
    store = _store()
    with store.lock("tls-listener-preparation"):
        state = status()
        if state["status"] != "running":
            raise ContractError("PROFILE_UNVERIFIED", "TLS 网关未运行")
        owner_path = RUNTIME / "owner.json"
        record = store.read_json(owner_path)
        if record.get("relay_only") is True:
            raise ContractError("PROFILE_UNVERIFIED", "Use the experiment worker to activate TLS profiles")
        if record["identity"]["exe"] != str(runtime_binary("nginx/sbin/nginx").resolve()):
            raise ContractError("PROFILE_UNVERIFIED", "共享网关使用较早的 TLS 构建，请使用实验工作进程")
        selected = [row for row in registry() if row["id"] in profile_ids]
        missing = [row for row in selected if row["port"] not in record["ports"]]
        if not missing:
            return
        _, internal = base.credential_files()
        configuration = _template(internal.read_text().strip()).encode()
        pending = RUNTIME / "nginx.pending.conf"
        store.write(pending, configuration)
        try:
            checked = subprocess.run(
                [str(runtime_binary("nginx/sbin/nginx")), "-t", "-p", str(RUNTIME) + "/", "-c", str(pending)], env=process_environment(), capture_output=True, timeout=GATEWAY_START_TIMEOUT
            )
            if checked.returncode:
                raise ContractError("PROFILE_UNVERIFIED", "所选签名的 TLS 网关配置检查失败")
            status()
            ports = [int(port) for port in re.findall(rb"listen 127\.0\.0\.1:(\d+) ssl;", configuration)]
            if IS_MACOS:
                if len(ports) + 256 > record.get("nofile_limit", 0):
                    raise ContractError("PROFILE_UNVERIFIED", "共享网关的文件句柄额度不足，请使用独立实验网关")
            else:
                soft, hard = resource.prlimit(state["pid"], resource.RLIMIT_NOFILE)
                required = max(soft, len(ports) + 256)
                if required > hard:
                    raise ContractError("PROFILE_UNVERIFIED", "当前文件句柄上限不足以启用所选 TLS 组合")
                resource.prlimit(state["pid"], resource.RLIMIT_NOFILE, (required, hard))
            store.write(RUNTIME / "nginx.conf", configuration)
            store.write_json(owner_path, {**record, "configuration_sha256": hashlib.sha256(configuration).hexdigest(), "ports": ports})
            os.kill(state["pid"], signal.SIGHUP)
            deadline = time.monotonic() + GATEWAY_START_TIMEOUT
            while time.monotonic() < deadline:
                try:
                    for row in missing:
                        with socket.create_connection(("127.0.0.1", row["port"]), timeout=0.2):
                            pass
                    return
                except OSError:
                    time.sleep(0.1)
            raise ContractError("PROFILE_UNVERIFIED", "所选签名的 TLS 监听器准备超时")
        finally:
            pending.unlink(missing_ok=True)


def _socket_facts() -> dict:
    path = RUNTIME / "receiver.sock"
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise ContractError("RECOVERY_REQUIRED", "Receiver Unix socket ownership changed")
    return {"device": info.st_dev, "inode": info.st_ino, "uid": info.st_uid, "mode": stat.S_IMODE(info.st_mode)}


def _require_dead_gateway(identity: dict, ports: list[int]) -> None:
    pid = identity["pid"]
    if IS_MACOS:
        if host.exists(pid):
            raise ContractError("RECOVERY_REQUIRED", "Gateway PID, group or session remains live")
        for candidate in host.pids():
            try:
                if os.getpgid(candidate) == pid or os.getsid(candidate) == pid:
                    raise ContractError("RECOVERY_REQUIRED", "Gateway process group or session remains live")
            except ProcessLookupError:
                continue
        host.require_no_listeners(RUNTIME / "receiver.sock", ports)
        return
    if host.exists(pid):
        raise ContractError("RECOVERY_REQUIRED", "Recorded gateway PID is present or reused; preserving its records")
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            fields = (entry / "stat").read_text().rpartition(")")[2].split()
            if int(fields[2]) == pid or int(fields[3]) == pid:
                raise ContractError("RECOVERY_REQUIRED", "A gateway process group or session remains live")
        except (FileNotFoundError, ProcessLookupError):
            continue
    for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 8 and fields[-1] == str(RUNTIME / "receiver.sock"):
            raise ContractError("RECOVERY_REQUIRED", "Receiver socket still has a live kernel endpoint")
    for table in ("tcp", "tcp6"):
        for line in Path("/proc/net", table).read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) in ports:
                raise ContractError("RECOVERY_REQUIRED", "A benchmark TLS listener remains live")


def recover_dead_owner() -> dict:
    """Retain only proven-dead gateway sidecars, including post-WSL sockets."""
    store = _store()
    owner_path, socket_path = RUNTIME / "owner.json", RUNTIME / "receiver.sock"
    with store.lock("gateway-owner-recovery"):
        if not owner_path.exists() and not owner_path.is_symlink():
            return {"status": "unchanged"}
        raw = store.read(owner_path, 65536)
        record = json.loads(raw)
        identity = record.get("identity", {})
        pid = identity.get("pid")
        if type(pid) is not int or pid <= 1 or identity.get("pgid") != pid or identity.get("session") != pid or not str(identity.get("starttime", "")).isdecimal():
            raise ContractError("RECOVERY_REQUIRED", "Gateway owner identity is invalid")
        if host.exists(pid):
            return {"status": "unchanged"}  # status() must validate live/reused identities.
        if identity.get("exe") not in _shared_master_executables() or not identity.get("command", "").startswith("nginx: master process") or str(RUNTIME / "nginx.conf") not in identity["command"]:
            raise ContractError("RECOVERY_REQUIRED", "Dead gateway executable or configuration identity differs")
        configuration = store.read(RUNTIME / "nginx.conf", 8 * 1024 * 1024)
        ports = [int(port) for port in re.findall(rb"listen 127\.0\.0\.1:(\d+) ssl;", configuration)]
        if (
            hashlib.sha256(configuration).hexdigest() != record.get("configuration_sha256")
            or (not ports and record.get("relay_only") is not True)
            or len(set(ports)) != len(ports)
            or not set(ports) <= _allowed_owned_ports()
            or record.get("ports", ports) != ports
        ):
            raise ContractError("RECOVERY_REQUIRED", "Dead gateway configuration or listener inventory changed")
        socket_exists = socket_path.exists() or socket_path.is_symlink()
        if socket_exists and (_socket_facts() != record.get("receiver_socket") or record["receiver_socket"].get("mode") != 0o600):
            raise ContractError("RECOVERY_REQUIRED", "Dead gateway socket identity changed")
        _require_dead_gateway(identity, ports)
        from uuid import uuid4

        parent = RUNTIME / "recovery"
        store.directory(parent)
        archive = parent / uuid4().hex
        archive.mkdir(mode=0o700)
        receipt = {
            "status": "IN_PROGRESS",
            "identity": identity,
            "configuration_sha256": record["configuration_sha256"],
            "receiver_socket": record.get("receiver_socket"),
            "retained": [],
            "processes_signalled": False,
            "business_data_keys_or_results_modified": False,
        }
        store.write_json(archive / "journal.json", receipt)
        for path in ([socket_path] if socket_exists else []) + [owner_path]:
            _require_dead_gateway(identity, ports)
            if store.read(owner_path, 65536) != raw or (path == socket_path and _socket_facts() != record["receiver_socket"]):
                raise ContractError("RECOVERY_REQUIRED", "Gateway sidecars changed during recovery")
            path.rename(archive / path.name)
            receipt["retained"].append(path.name)
            store.write_json(archive / "journal.json", receipt)
        for path in (RUNTIME, archive):
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        receipt["status"] = "EXACT_DEAD_GATEWAY_RECORDS_RETAINED"
        store.write_json(archive / "journal.json", receipt)
        return {
            "status": receipt["status"],
            "retained": receipt["retained"],
            "archive_relative_to_benchmark": archive.relative_to(store.root).as_posix(),
            "processes_signalled": False,
            "business_data_keys_or_results_modified": False,
        }


@inspection()
def prepare() -> dict:
    _runtime_facts()
    if reference_active():
        reference_materials.prepare(validate_existing=False, include_experimental=False)
    base.ca_certificate_file()
    _, internal = base.credential_files()
    base._private_file(internal, boundary=base.RUNTIME)
    token = internal.read_text().strip()
    store = _store()
    store.directory(RUNTIME)
    store.directory(RUNTIME / "client-body")
    store.write(RUNTIME / "nginx.conf", _template(token).encode())
    for name in ("error.log", "access.jsonl"):
        path = RUNTIME / name
        if not path.exists():
            store.write(path, b"")
    binary = runtime_binary("nginx/sbin/nginx")
    try:
        test = subprocess.run(
            [str(binary), "-t", "-p", str(RUNTIME) + "/", "-c", str(RUNTIME / "nginx.conf")],
            env=process_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=GATEWAY_START_TIMEOUT,
        )
    except subprocess.TimeoutExpired as error:
        raise ContractError("PROFILE_UNVERIFIED", f"TLS 网关配置检查超过 {GATEWAY_START_TIMEOUT} 秒；请检查 benchmark/gateway/error.log") from error
    if test.returncode:
        raise ContractError("PROFILE_UNVERIFIED", "Benchmark Nginx configuration failed its check")
    return {"status": "prepared", "profiles": [row["id"] for row in listening_profiles()]}


@inspection()
def start(*, relay_only: bool = False) -> dict:
    global _PROCESS
    store = _store()
    owner_path = RUNTIME / "owner.json"
    if owner_path.exists():
        recover_dead_owner()
        if owner_path.exists():
            return status()
    if relay_only:
        _, internal = base.credential_files()
        base._private_file(internal, boundary=base.RUNTIME)
        store.directory(RUNTIME)
        store.directory(RUNTIME / "client-body")
        store.write(RUNTIME / "nginx.conf", _template(internal.read_text().strip(), profile_ids=set()).encode())
    else:
        prepare()
    listeners = [] if relay_only else listening_profiles()
    for row in listeners:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", row["port"]))
    binary = ROOT / ".runtime/crypto/install/nginx/sbin/nginx" if relay_only else runtime_binary("nginx/sbin/nginx")
    soft_limit, hard_limit = resource.getrlimit(resource.RLIMIT_NOFILE)
    listener_limit = max(soft_limit, len(listeners) + 256)
    if hard_limit != resource.RLIM_INFINITY and listener_limit > hard_limit:
        raise ContractError("PROFILE_UNVERIFIED", "当前文件句柄上限不足以启动已适配 TLS 组合")

    def configure_limits() -> None:
        resource.setrlimit(resource.RLIMIT_NOFILE, (listener_limit, hard_limit))

    with (RUNTIME / "error.log").open("ab") as output:
        process = subprocess.Popen(
            [str(binary), "-p", str(RUNTIME) + "/", "-c", str(RUNTIME / "nginx.conf")],
            env=loader_environment(_safe_environment(), binary.parents[2] / "lib") if relay_only else process_environment(),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
            umask=0o077,
            preexec_fn=configure_limits,
        )
    try:
        deadline = time.monotonic() + GATEWAY_START_TIMEOUT
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise ContractError("PROFILE_UNVERIFIED", "Benchmark gateway exited before readiness")
            try:
                for row in listeners:
                    with socket.create_connection(("127.0.0.1", row["port"]), timeout=0.2):
                        pass
                _socket_facts()
                if relay_only:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as receiver:
                        receiver.settimeout(0.2)
                        receiver.connect(str(RUNTIME / "receiver.sock"))
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise ContractError("PROFILE_UNVERIFIED", "Benchmark gateway readiness timed out")
        owner = base._process_info(process.pid)
        _socket_facts()
        (RUNTIME / "receiver.sock").chmod(0o600)
        configured_ports = [int(port) for port in re.findall(rb"listen 127\.0\.0\.1:(\d+) ssl;", store.read(RUNTIME / "nginx.conf"))]
        store.write_json(
            owner_path,
            {
                "identity": owner,
                "configuration_sha256": hashlib.sha256(store.read(RUNTIME / "nginx.conf")).hexdigest(),
                "receiver_socket": _socket_facts(),
                "ports": configured_ports,
                "relay_only": relay_only,
                "nofile_limit": listener_limit,
            },
        )
        _PROCESS = process
        return {"status": "running", "pid": process.pid, "ports": configured_ports}
    except BaseException:
        stop_group(process, kind="benchmark-nginx")
        raise


def status() -> dict:
    path = RUNTIME / "owner.json"
    if not path.exists():
        return {"status": "stopped"}
    record = _store().read_json(path)
    owner = record["identity"]
    try:
        current = base._process_info(owner["pid"])
    except (OSError, ValueError) as error:
        raise ContractError("RECOVERY_REQUIRED", "Benchmark gateway owner is no longer available") from error
    if (
        current != owner
        or current["exe"] not in _shared_master_executables()
        or str(RUNTIME / "nginx.conf") not in current["command"]
        or current["pgid"] != current["pid"]
        or current["session"] != current["pid"]
        or host.info(owner["pid"])["uid"] != os.getuid()
        or hashlib.sha256(_store().read(RUNTIME / "nginx.conf")).hexdigest() != record["configuration_sha256"]
        or _socket_facts() != record.get("receiver_socket")
        or record.get("receiver_socket", {}).get("mode") != 0o600
    ):
        raise ContractError("RECOVERY_REQUIRED", "Benchmark gateway process ownership changed")
    # Inspect the immutable owned configuration, even when a future registry
    # revision is being prepared in the working tree before controlled stop.
    ports = [int(port) for port in re.findall(rb"listen 127\.0\.0\.1:(\d+) ssl;", _store().read(RUNTIME / "nginx.conf"))]
    if (not ports and record.get("relay_only") is not True) or len(set(ports)) != len(ports) or not set(ports) <= _allowed_owned_ports() or ("ports" in record and record["ports"] != ports):
        raise ContractError("RECOVERY_REQUIRED", "Owned gateway listener inventory changed")
    return {"status": "running", "pid": owner["pid"], "ports": ports}


def stop() -> dict:
    global _PROCESS
    state = status()
    if state["status"] == "stopped":
        return state
    if _PROCESS is None or _PROCESS.pid != state["pid"]:
        raise ContractError("RECOVERY_REQUIRED", "Only the managed direct parent may stop this gateway")
    stop_group(_PROCESS, kind="benchmark-nginx")
    _PROCESS = None
    (RUNTIME / "owner.json").unlink()
    return {"status": "stopped"}


def _signature_algorithms(leaf_scheme: str) -> str:
    return ":".join(dict.fromkeys((leaf_scheme, "ecdsa_secp256r1_sha256")))


def _certificate_verify_matches(observed: str, expected_scheme: str, private_code_point: int | None = None) -> bool:
    """OpenSSL trace prints private schemes as UNKNOWN (0xfe82)."""
    match = re.fullmatch(r"([A-Za-z0-9_-]+)(?:\s+\((0x[0-9a-fA-F]+|[0-9]+)\))?", observed.strip())
    if match is None:
        return False
    if private_code_point is not None:
        return match[2] is not None and int(match[2], 16 if match[2].lower().startswith("0x") else 10) == private_code_point
    return match[1] == expected_scheme


def _negotiated_group(value: str | None, profile: dict) -> str | None:
    if profile.get("reference"):
        if value and any(value.casefold() == alias.casefold() for alias in profile["group_aliases"]):
            return profile["expected_group"]
        return value
    return ngcc.normalize_group(value)


def _probe_openhitls(facts: dict, experiment_gateway: NamespaceLease) -> dict:
    from benchmark.store import now
    from benchmark.types import digest
    from native.tls_hitls.transport import probe_command

    profile_id = facts["id"]
    ca = reference_materials.ca_file(facts["tls_authentication_id"], openhitls.BACKEND_ID)
    argv = probe_command(experiment_gateway.root / config_name(openhitls.BACKEND_ID), profile_id, ca)
    result = experiment_gateway.probe(profile_id, argv)
    if result.returncode:
        diagnostic = result.stderr.decode(errors="replace").strip().splitlines()
        detail = f"：{diagnostic[-1][:400]}" if diagnostic else ""
        raise ContractError("TLS_HANDSHAKE_FAILED", "openHiTLS 握手或证书验证失败" + detail)
    try:
        observed = json.loads(result.stdout)
    except ValueError as error:
        raise ContractError("PROFILE_UNVERIFIED", "openHiTLS 握手结果无效") from error
    expected = {
        "group": facts["group_code_point"],
        "signature": facts["signature_code_point"],
        "cipher": 0x1302,
        "leaf_der_sha256": facts["certificate"]["server_certificate_der_sha256"],
        "protocol": "TLSv1.3",
        "verified": True,
        "session_reused": False,
    }
    if not isinstance(observed, dict) or any(observed.get(key) != value for key, value in expected.items()):
        raise ContractError("PROFILE_MISMATCH", "openHiTLS 实际协商结果与已登记配置不同")
    proof = {
        "profile_id": profile_id,
        "profile_fingerprint": digest(facts),
        "actual_group": facts["expected_group"],
        "ca_hostname_verified": True,
        "verified_at": now(),
        "probe_certificate_verify_scheme": facts["signature_scheme"],
        "probe_certificate_verify_reason": None,
        "probe_certificate_verify_code_point": observed["signature"],
        "peer_certificate_der_sha256": observed["leaf_der_sha256"],
    }
    _store().write_json(experiment_gateway.root / "bindings" / (profile_id + ".json"), proof)
    return proof


def probe(profile_id: str, *, force: bool = False, group_id: str | None = None, experiment_gateway: NamespaceLease | None = None) -> dict:
    """Explicit registration diagnosis, never a discarded formal repeat."""
    if group_id is None and reference_active() and not force:
        return {"profile_id": profile_id, "status": "deferred_until_experiment"}
    if group_id is None:
        status()
    facts = profile_facts(profile_id, group_id=group_id) if group_id else profile_facts(profile_id)
    if facts.get("tls_backend_id") == openhitls.BACKEND_ID:
        if experiment_gateway is None or experiment_gateway.namespaced:
            raise ContractError("PROFILE_UNVERIFIED", "openHiTLS 需要本机实验网关")
        return _probe_openhitls(facts, experiment_gateway)
    from .benchmark_materials import algorithms

    expected_scheme = facts["signature_scheme"] if facts.get("reference") else algorithms()[facts["tls_authentication_id"]][3]
    binary = runtime_binary("bin/openssl", facts.get("tls_backend_id"))
    ca = reference_materials.ca_file(facts["tls_authentication_id"], facts["tls_backend_id"]) if facts.get("reference") else base.ca_certificate_file()
    argv = [
        str(binary),
        "s_client",
        "-connect",
        f"{'10.231.0.6' if experiment_gateway is not None and experiment_gateway.namespaced else '127.0.0.1'}:{facts['port']}",
        "-servername",
        "localhost",
        "-CAfile",
        str(ca),
        "-verify_hostname",
        "localhost",
        "-verify_return_error",
        "-tls1_3",
        "-groups",
        facts["expected_group"],
        "-sigalgs",
        expected_scheme if facts.get("reference") else _signature_algorithms(expected_scheme),
        "-no_ticket",
        "-showcerts",
        "-trace",
    ]
    result = (
        experiment_gateway.probe(profile_id, argv)
        if experiment_gateway is not None
        else subprocess.run(
            argv,
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=process_environment(profile_id),
            timeout=120,
        )
    )
    text = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    match = re.search(r"(?:Negotiated TLS1.3 group|(?:Server|Peer) Temp Key):\s*([A-Za-z0-9_-]+)", text)
    actual_group = _negotiated_group(match[1], facts) if match else None
    if result.returncode != 0 or not ("Verification: OK" in text or "Verify return code: 0 (ok)" in text) or "TLSv1.3" not in text or actual_group != facts["expected_group"]:
        diagnostic = result.stderr.decode(errors="replace").strip().splitlines()
        detail = f"：{diagnostic[-1][:400]}" if diagnostic else ""
        raise ContractError("TLS_HANDSHAKE_FAILED", "TLS 握手、证书或协商组检查失败" + detail)
    from benchmark.store import now
    from benchmark.types import digest

    scheme = re.search(r"CertificateVerify,\s*Length=\d+\s+Signature Algorithm:\s*([^\n]+)", text)
    certificates = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", text, re.S)
    fingerprints = {hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() for pem in certificates}
    extra_auth = ngcc.authentication(facts["tls_authentication_id"])
    expected_code = facts.get("signature_code_point") if facts.get("reference") else extra_auth["code_point"] if extra_auth else None
    observed = scheme[1].strip() if scheme else ""
    scheme_matches = _certificate_verify_matches(observed, expected_scheme, expected_code)
    if not scheme_matches or fingerprints != {facts["certificate"]["server_certificate_der_sha256"]}:
        raise ContractError("PROFILE_UNVERIFIED", "Diagnostic CertificateVerify scheme or actual leaf differs from the binding")
    proof = {
        "profile_id": profile_id,
        "profile_fingerprint": digest(facts),
        "actual_group": actual_group,
        "ca_hostname_verified": True,
        "verified_at": now(),
        "probe_certificate_verify_scheme": observed if extra_auth else expected_scheme,
        "probe_certificate_verify_reason": None if scheme else "not_exposed_by_diagnostic",
        "probe_certificate_verify_code_point": expected_code,
        "peer_certificate_der_sha256": facts["certificate"]["server_certificate_der_sha256"],
    }
    store = _store()
    root = RUNTIME if group_id is None else store.group_path(group_id) / "network"
    store.write_json(root / "bindings" / (profile_id + ".json"), proof)
    return proof


def read_access_event(request_id: str, packet: dict, profile: dict, *, group_id: str | None = None, connection_requests: int = 1, event_cursor: dict | None = None) -> dict:
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise ContractError("PROFILE_MISMATCH", "Gateway request identity is invalid")
    log_path = RUNTIME / "access.jsonl" if group_id is None else _store().group_path(group_id) / "network/access.jsonl"
    # The response may reach curl before nginx commits its access-log line.
    # Read only newline-committed events and wait briefly for this exact ID.
    deadline = time.monotonic() + 1
    while True:
        raw = _store().read(log_path, 32 * 1024 * 1024)
        end = raw.rfind(b"\n") + 1
        if event_cursor is None:
            lines = raw[:end].splitlines()
            matches = [row for line in lines if line and (row := json.loads(line)).get("nginx_request_id") == request_id]
        else:
            offset = event_cursor.get("offset", 0)
            if offset > end:
                raise ContractError("CONTENT_CONFLICT", "Trusted gateway log was truncated during a cycle")
            rows = event_cursor.setdefault("rows", {})
            for line in raw[offset:end].splitlines():
                if line:
                    row = json.loads(line)
                    rows.setdefault(row.get("nginx_request_id"), []).append(row)
            event_cursor["offset"] = end
            matches = rows.get(request_id, [])
        if matches or time.monotonic() >= deadline:
            break
        time.sleep(0.005)
    if len(matches) != 1:
        raise ContractError("PROFILE_UNVERIFIED", "One trusted same-connection gateway event is required")
    row = matches[0]
    group = _negotiated_group(row.get("group"), profile)
    expected = {
        "profile_id": profile["id"],
        "protocol": "TLSv1.3",
        "cipher": profile.get("cipher", "TLS_AES_128_GCM_SHA256"),
        "connection_requests": str(connection_requests),
        "session_reused": ".",
        "group_id": packet["group_id"],
        "case_id": packet["case_id"],
        "client_request_id": packet["request_id"],
        "repeat_index": str(packet["repeat_index"]),
    }
    if any(row.get(key) != value for key, value in expected.items()) or group != profile["expected_group"] or row.get("early_data") not in {"", "0"}:
        raise ContractError("PROFILE_MISMATCH", "Trusted same-connection TLS facts differ from the registered request")
    return {
        **row,
        "actual_group": group,
        "client_peer_verified": True,
        "client_hostname_verified": True,
        "configured_authentication_id": profile["configured_authentication_id"],
        "certificate": profile["certificate"],
        "probe_certificate_verify_scheme": profile["probe"]["probe_certificate_verify_scheme"],
        "observed_certificate_verify_scheme": None,
        "observed_certificate_verify_reason": "not_exposed_by_transport",
    }


@dataclass(frozen=True, init=False)
class TrustedGateway:
    profile_id: str
    request_id: str
    connection_requests: int

    def __init__(self, profile_id: str, request_id: str, *, seal: object = None, connection_requests: int = 1) -> None:
        if seal is not _SEAL:
            raise ContractError("UNAUTHORIZED", "Gateway context requires source and credential validation")
        object.__setattr__(self, "profile_id", profile_id)
        object.__setattr__(self, "request_id", request_id)
        object.__setattr__(self, "connection_requests", connection_requests)


@lru_cache(maxsize=1)
def _receiver_catalog(epoch: tuple) -> dict:
    """Public binding metadata only; credentials and TLS facts stay per request."""
    with inspection():
        return {row["id"]: row for row in registry()}


@lru_cache(maxsize=32)
def _receiver_trial_profile(profile_id: str, epoch: tuple) -> dict | None:
    with inspection():
        return profile_row(profile_id)


def prepare_receiver() -> tuple[Path, Path]:
    """Parse public bindings and validate credential locations before timed business IO."""
    _receiver_catalog(_receiver_epoch())
    return base.credential_files()


def _receiver_epoch() -> tuple:
    # A changed validation report invalidates cached public binding metadata.
    # Never cache credentials, ownership checks, or observed TLS connection facts.
    values = []
    for name in ("tls-reference", "tls-reference-native", "tls-tongsuo", "tls-tongsuo-native", "tls-hitls"):
        for report in ("validation-report.json", "provider-build-report.json"):
            path = ROOT / ".runtime" / name / report
            try:
                info = path.stat()
            except FileNotFoundError:
                values.append(None)
            else:
                values.append((info.st_mtime_ns, info.st_size))
    return tuple(values)


def authenticate_scope(scope: dict, *, credential_paths: tuple[Path, Path] | None = None) -> TrustedGateway:
    if scope.get("client", ("",))[0] != "127.0.0.1":
        raise ContractError("UNAUTHORIZED", "Receiver requires the private gateway source")
    headers = {}
    for key, value in scope.get("headers", ()):
        key = key.lower()
        if key in headers:
            raise ContractError("UNAUTHORIZED", "Duplicate receiver headers are forbidden")
        headers[key] = value
    client_file, internal_file = base.credential_files() if credential_paths is None else credential_paths
    base._private_file(client_file, boundary=base.RUNTIME)
    base._private_file(internal_file, boundary=base.RUNTIME)
    expected_auth = client_file.read_bytes().strip().split(b": ", 1)[1]
    if not hmac.compare_digest(headers.get(b"authorization", b""), expected_auth) or not hmac.compare_digest(headers.get(b"x-pqfin-internal-token", b""), internal_file.read_bytes().strip()):
        raise ContractError("UNAUTHORIZED", "Receiver gateway credentials are invalid")
    try:

        def text(name: str) -> str:
            return headers[("x-pqfin-" + name).encode()].decode("ascii")

        profile_id = text("tls-profile")
        epoch = _receiver_epoch()
        profile = _receiver_trial_profile(profile_id, epoch) if reference_bindings.TRIAL_PROFILE.fullmatch(profile_id) else _receiver_catalog(epoch).get(profile_id)
        if profile is None:
            raise ContractError("PROFILE_UNVERIFIED", "Unknown receiver TLS binding")
        group = _negotiated_group(text("tls-group"), profile)
        if (
            group != profile["expected_group"]
            or text("tls-version") != "TLSv1.3"
            or text("tls-cipher") != profile.get("cipher", "TLS_AES_128_GCM_SHA256")
            or text("session-reused") != "."
            or text("early-data") not in {"", "0"}
            or not re.fullmatch(r"[1-9][0-9]{0,3}", text("connection-requests"))
            or int(text("connection-requests")) > 2100
            or not re.fullmatch(r"[0-9a-f]{32}", text("request-id"))
        ):
            raise ContractError("PROFILE_MISMATCH", "Receiver gateway metadata differs from its binding")
        return TrustedGateway(profile_id, text("request-id"), seal=_SEAL, connection_requests=int(text("connection-requests")))
    except (KeyError, UnicodeError) as error:
        raise ContractError("UNAUTHORIZED", "Receiver gateway metadata is incomplete") from error
