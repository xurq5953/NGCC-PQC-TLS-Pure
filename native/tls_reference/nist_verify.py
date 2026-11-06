"""Qualify a native-enabled install without changing the legacy runtime or reports."""

from __future__ import annotations

import concurrent.futures
import json
import re
import subprocess
import tempfile
from pathlib import Path

from native.nist.catalog import declarations
from native.tls_tongsuo.verify import DEFAULT_PAIRS, save
from profiles.tls.backends import reference
from profiles.tls.backends.provider import BUILD_REPORTS, PROOF_REPORTS, ProviderRuntime

from .application import application_pair
from .build import ROOT, build_lock, digest, oqs_versions
from .handshake import certificate, pair
from .nist_runtime import NATIVE_POLICY, RUNTIMES


def assert_provider_selection(backend: ProviderRuntime, algorithms: dict[str, dict]) -> None:
    """Native EVP algorithms must resolve uniquely to the default provider."""
    for kind, flag in (("signature", "-signature-algorithms"), ("kem", "-kem-algorithms")):
        listing = subprocess.check_output([str(backend.prefix() / "bin/openssl"), "list", flag], env=backend.environment(), text=True, timeout=30)
        for row in algorithms.values():
            if row["kind"] != kind or not row.get("canonical_id", "").startswith(("ke-nist-", "auth-nist-")):
                continue
            native = row["implementation_source"] == "native"
            name = row["openssl_name"] if native else row["tls_name"]
            pattern = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.I)
            owners = {line.rsplit("@", 1)[1].strip() for line in listing.splitlines() if "@" in line and pattern.search(line.rsplit("@", 1)[0])}
            if owners != {"default" if native else "oqsprovider"}:
                raise RuntimeError(f"{backend.BACKEND_ID} {name}: unexpected providers {sorted(owners)}")


def canonical(row: dict) -> str:
    return row.get("canonical_id") or ("auth-ngcc-" if row["kind"] == "signature" else "ke-ngcc-") + row["id"]


def verify(backend_id: str, extra: list[tuple[str, str]] | None = None) -> dict:
    runtime = RUNTIMES[backend_id]
    with build_lock(runtime):
        return _verify(runtime, backend_id, extra or [])


def _verify(runtime: Path, backend_id: str, extra: list[tuple[str, str]]) -> dict:
    install = ProviderRuntime(backend_id, runtime / "install")
    build_hashes = {name: digest(runtime / name) for name in BUILD_REPORTS}
    build = json.loads((runtime / "build-report.json").read_bytes())
    provider_path = runtime / "provider-build-report.json"
    provider = json.loads(provider_path.read_bytes())
    transport = json.loads((runtime / "transport-build-report.json").read_bytes())
    if any(row["backend_id"] != backend_id for row in (build, provider, transport)) or (
        any(row.get("pqc_implementation_policy") != NATIVE_POLICY for row in (build, provider))
        or any(row.get("tls_build_report_sha256") != build_hashes["build-report.json"] for row in (provider, transport))
    ):
        raise ValueError("Rebuild the provider and HTTP transport against the same native NIST runtime")
    for component in (build, provider, transport):
        for name, sha in component["artifacts"].items():
            path = ROOT / name
            if not path.resolve().is_relative_to(ROOT) or digest(path) != sha:
                raise RuntimeError(f"Build artifact changed: {name}")
    algorithms = {row["id"]: row for row in provider["algorithms"]}
    assert_provider_selection(install, algorithms)
    nist = declarations()
    cases = [(row["id"], "mlkem768") if row["kind"] == "signature" else ("mldsa65", row["id"]) for row in nist]
    cases.extend(DEFAULT_PAIRS)
    cases.append(("aigis-sig-aigis-sig-ii", "aigis-enc-ii-sha3"))
    required = {(sig, algorithms[kem]["tls_name"]) for sig, kem in cases}
    groups: dict[str, list[tuple[dict, str, int, bool]]] = {}
    for sig, kem in dict.fromkeys(cases + extra):
        if sig not in algorithms or kem not in algorithms or algorithms[sig]["kind"] != "signature" or algorithms[kem]["kind"] != "kem":
            raise ValueError(f"Unknown signature/KEM selection: {sig}, {kem}")
        row = algorithms[kem]
        groups.setdefault(sig, []).append((row, row["tls_name"], row["code_point"], False))
    for (kem_key, _classical), (group, code, _level, _bits) in reference.HYBRID_GROUPS.items():
        groups["mldsa65"].append((algorithms[kem_key.removeprefix("ke-nist-")], group, code, True))
        required.add(("mldsa65", group))
    classic_id = "ecdsa-p256"
    algorithms[classic_id] = {"id": classic_id, "tls_name": "ecdsa_secp256r1_sha256", "openssl_name": "EC", "curve": "prime256v1", "code_point": 0x0403}
    group, code, *_ = reference.HYBRID_GROUPS["ke-nist-mlkem768", "x25519"]
    groups[classic_id] = [(algorithms["mlkem768"], group, code, True)]
    required.add((classic_id, group))

    def check_signature(item: tuple[str, list]) -> tuple[list, list, list, list]:
        sig_id, combinations = item
        signature = algorithms[sig_id]
        hs, http, verified, failed = [], [], [], []
        with tempfile.TemporaryDirectory(prefix="ngcc-native-tls-check-") as folder:
            root = Path(folder)
            try:
                certs = certificate(signature, root, backend=install)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                return [], [], [], [{"signature_id": sig_id, "reason": str(error)}]
            for kem, group, code, hybrid in combinations:
                labels = {"signature_id": sig_id, "kem_id": kem["id"], "group": group, "hybrid": hybrid}
                try:
                    checked = pair(group, signature, certs, server_backend=install, client_backend=install, trace_scheme=True)
                    hs.append({**labels, **checked})
                    response = application_pair(group, code, signature, certs[1].parent, root / ("https-" + group), backend=install)
                    http.append({**labels, **response})
                    if not hybrid:
                        verified.append({"key_establishment_id": canonical(kem), "tls_authentication_id": canonical(signature)})
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                    failed.append({**labels, "reason": str(error)})
        return hs, http, verified, failed

    handshakes, responses, pairs, failures = [], [], [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        for hs, http, verified, failed in workers.map(check_signature, groups.items()):
            handshakes.extend(hs)
            responses.extend(http)
            pairs.extend(verified)
            failures.extend(failed)
    if any(digest(runtime / name) != expected for name, expected in build_hashes.items()):
        raise RuntimeError("Build changed during native NIST qualification")
    available = sorted({row[key] for row in responses for key in ("signature_id", "kem_id")} - {classic_id})
    provider.update(tls_available_ids=available, tls_failures=failures, **oqs_versions(install))
    save(provider_path, provider)
    save(runtime / "handshake-report.json", {"backend_id": backend_id, "version": build["version"], "results": handshakes, "failures": failures})
    save(runtime / "application-report.json", {"backend_id": backend_id, "results": responses, "failures": failures})
    proof = {
        "backend_id": backend_id,
        "pqc_implementation_policy": NATIVE_POLICY,
        "version": build["version"],
        "qualified": required <= {(row["signature_id"], row["group"]) for row in responses},
        "verified_pairs": pairs,
        "tls_available_ids": available,
        "reports": {name: digest(runtime / name) for name in PROOF_REPORTS},
        "failures": failures,
    }
    save(runtime / "validation-report.json", proof)
    return proof
