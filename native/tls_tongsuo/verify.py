"""Qualify exact NGCC signature/KEM pairs for Tongsuo and optionally both peers."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from itertools import product
from pathlib import Path

from native.ngcc import registry
from native.tls_reference.application import application_pair
from native.tls_reference.build import build_lock, digest
from native.tls_reference.handshake import LEGACY_OPENSSL, certificate, pair
from profiles.tls.backends import tongsuo
from profiles.tls.backends.provider import ProviderRuntime

from .build import RUNTIME

LEGACY_TONGSUO = ProviderRuntime(tongsuo.BACKEND_ID, RUNTIME / "install")

DEFAULT_PAIRS = tuple(product(("aigis-sig-plus-i-sha3", "bit-128-shake"), ("aigis-enc-plus-i-sha3", "nev-c1-sha3")))


def save(path: Path, document: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        json.dump(document, output, indent=2)
        output.write("\n")
    Path(output.name).replace(path)


def check_modules(selected: tuple[dict, dict], inventory: dict[str, dict]) -> None:
    for row in selected:
        built = inventory[row["id"]]
        module = (registry.PILOT / row["module"]).resolve(strict=True)
        if Path(built["module"]).resolve(strict=True) != module or digest(module) != row["module_sha256"]:
            raise ValueError(f"Different algorithm module for {row['id']}")
        for key in ("module_sha256", "tls_name", "code_point", "experimental_oid", "kind"):
            if built[key] != row[key]:
                raise ValueError(f"Provider {key} differs from registry for {row['id']}")


def verify(pairs: list[tuple[str, str]], interop: bool) -> dict:
    runtime = RUNTIME
    builds = {name: digest(runtime / name) for name in tongsuo.BUILD_REPORTS}
    tongsuo.build_artifacts(runtime)
    for name in ("provider-build-report.json", "transport-build-report.json"):
        component = json.loads((runtime / name).read_bytes())
        if component.get("backend_id") != tongsuo.BACKEND_ID or component.get("tls_build_report_sha256") != builds["build-report.json"]:
            raise RuntimeError(f"Rebuild {name} for the installed Tongsuo TLS library")
    backends = (LEGACY_TONGSUO, LEGACY_OPENSSL) if interop else (LEGACY_TONGSUO,)
    inventories = {}
    provider_hashes = {}
    versions = {}
    for backend in backends:
        source = backend.prefix().parent / "provider-build-report.json"
        provider_hashes[backend.BACKEND_ID] = digest(source)
        report = json.loads(source.read_bytes())
        if report["backend_id"] != backend.BACKEND_ID or report["bundled_pqc_algorithms"] or report["pqc_implementation_policy"] != "official-reference-c-only":
            raise RuntimeError("Expected a module-backed Reference provider for " + backend.BACKEND_ID)
        version = subprocess.check_output([str(backend.prefix() / "bin/openssl"), "version"], env=backend.environment(), text=True, timeout=15).strip()
        if not version.startswith("Tongsuo" if backend is LEGACY_TONGSUO else "OpenSSL"):
            raise RuntimeError("Unexpected TLS library for " + backend.BACKEND_ID)
        versions[backend.BACKEND_ID] = version
        inventories[backend.BACKEND_ID] = {row["id"]: row for row in report["algorithms"]}

    algorithms = {row["id"]: row for row in registry.algorithms()}
    handshakes, transfers, verified, failures = [], [], [], []
    for sig_id, kem_id in dict.fromkeys(map(tuple, pairs)):
        try:
            sig, kem = algorithms[sig_id], algorithms[kem_id]
            if sig["kind"] != "signature" or kem["kind"] != "kem":
                raise ValueError("Expected an NGCC signature followed by an NGCC KEM")
            for inventory in inventories.values():
                check_modules((sig, kem), inventory)
            with tempfile.TemporaryDirectory(prefix="ngcc-tongsuo-verify-") as directory:
                root = Path(directory)
                certs = certificate(sig, root, backend=LEGACY_TONGSUO)
                for server in backends:
                    for client in backends:
                        proof = pair(kem["tls_name"], sig, certs, client_backend=client, server_backend=server, trace_scheme=True)
                        handshakes.append({**proof, "kem_id": kem_id, "client": client.BACKEND_ID, "server": server.BACKEND_ID})
                response = application_pair(kem["tls_name"], kem["code_point"], sig, certs[1].parent, root / "https", backend=LEGACY_TONGSUO)
                transfers.append({**response, "kem_id": kem_id})
            verified.append({"key_establishment_id": "ke-ngcc-" + kem_id, "tls_authentication_id": "auth-ngcc-" + sig_id})
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            failures.append({"signature_id": sig_id, "kem_id": kem_id, "reason": str(error)})

    if any(digest(runtime / name) != expected for name, expected in builds.items()) or any(
        digest(backend.prefix().parent / "provider-build-report.json") != provider_hashes[backend.BACKEND_ID] for backend in backends
    ):
        raise RuntimeError("TLS build changed during validation; rerun the check")
    save(runtime / "handshake-report.json", {"backend_id": tongsuo.BACKEND_ID, "versions": versions, "providers": provider_hashes, "results": handshakes, "failures": failures})
    save(runtime / "application-report.json", {"backend_id": tongsuo.BACKEND_ID, "results": transfers})
    validation = {
        "backend_id": tongsuo.BACKEND_ID,
        "verified_pairs": verified,
        "tls_available_ids": sorted({row["kem_id"] for row in transfers} | {row["signature_id"] for row in transfers}),
        "reports": {name: digest(runtime / name) for name in tongsuo.PROOF_REPORTS},
        "failures": failures,
    }
    save(runtime / "validation-report.json", validation)
    return validation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, action="append", metavar=("SIGNATURE_ID", "KEM_ID"), help="also qualify this registered NGCC pair")
    parser.add_argument("--interop", action="store_true", help="also test OpenSSL + OQS as client and server")
    args = parser.parse_args()
    runtime = RUNTIME
    if not (runtime / "transport-build-report.json").is_file():
        parser.error("Build the Tongsuo TLS library, provider and transport first")
    with build_lock(runtime):
        extra = [tuple(pair) for pair in (args.pair or ())]
        result = verify([*DEFAULT_PAIRS, *extra], args.interop)
    print(json.dumps(result, indent=2))
    if not result["verified_pairs"] or result["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
