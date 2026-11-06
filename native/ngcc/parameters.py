"""Enumerate official Reference parameter sets and retain per-parameter native evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

from .registry import PILOT, ROOT, digest

CATALOGUE = PILOT / "parameters.json"


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def reference_roots(names: list[str], selected: str) -> list[str]:
    roots = set()
    for name in names:
        if not re.search(r"(?:^|/)(?:api\.h|(?:SIG|KEM)_AlgorithmInstance\.h)$", name, re.I):
            continue
        if not re.search(r"(?:reference[_ ]implementation|/reference/|/ref/)", name, re.I):
            continue
        if any(part.lower() in {"_shared", "test", "tests", "common"} for part in Path(name).parts):
            continue
        root = str(Path(name).parent)
        if Path(root).name.lower() in {"include", "api_pkc"}:
            root = str(Path(root).parent)
        roots.add(root)
    exact = selected.split(" (")[0].rstrip("/")
    if exact and any(name.startswith(exact + "/") for name in names) and not any(exact.startswith(root + "/") for root in roots):
        roots.add(exact)
    return sorted(root for root in roots if not any(other.startswith(root + "/") for other in roots))


def inventory() -> dict:
    baseline = json.loads((PILOT / "registry.json").read_text())["algorithms"]
    rows = []
    for base in baseline:
        archive_path = PILOT / base["archive"]
        if digest(archive_path) != base["archive_sha256"]:
            raise RuntimeError("Official archive hash differs: " + base["family"])
        with zipfile.ZipFile(archive_path) as archive:
            roots = reference_roots(archive.namelist(), base.get("reference_path", ""))
            records = []
            for root in roots:
                parameter = Path(root).name
                same = root == base.get("reference_path", "").split(" (")[0]
                record = {
                    "id": base["id"] if same else slug(base["family"] + "-" + parameter),
                    "base_id": base["id"],
                    "family": base["family"],
                    "kind": base["kind"],
                    "official_rank": base["official_rank"],
                    "archive": base["archive"],
                    "archive_sha256": base["archive_sha256"],
                    "source_url": base["source_url"],
                    "reference_path": root,
                    "parameter_set": base.get("parameter_set", parameter) if same else parameter,
                    "implementation": base.get("implementation", "Reference C"),
                    "source_files": [name for name in archive.namelist() if name.startswith(root + "/") and name.endswith((".c", ".h", "/Makefile", "/CMakeLists.txt"))],
                    "build_status": "not_run",
                    "primitive_status": "not_run",
                    "evp_status": "not_run",
                    "tls_status": "not_run",
                }
                if same:
                    record["current_parameter"] = True
                    record["security_bits"] = base.get("claimed_security_bits")
                    record["quantum_security_bits"] = base.get("claimed_quantum_security_bits")
                records.append(record)
            if not records:
                records.append({
                    "id": base["id"],
                    "base_id": base["id"],
                    "family": base["family"],
                    "kind": base["kind"],
                    "reference_path": base.get("reference_path"),
                    "current_parameter": True,
                    "parameter_set": base.get("parameter_set"),
                    "archive": base["archive"],
                    "archive_sha256": base["archive_sha256"],
                    "build_status": "not_run",
                    "primitive_status": "not_run",
                    "evp_status": "not_run",
                    "tls_status": "not_run",
                })
            rows.extend(records)
    # Different folders may intentionally share a parameter name (hash backends, etc.).
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["id"]] = counts.get(row["id"], 0) + 1
    for row in rows:
        if counts[row["id"]] > 1 and not row.get("current_parameter"):
            row["id"] += "-" + hashlib.sha256(row["reference_path"].encode()).hexdigest()[:8]
    value = {"schema_version": 1, "baseline_registry_sha256": digest(PILOT / "registry.json"), "parameters": rows}
    CATALOGUE.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    return value


def main() -> None:
    import os
    import subprocess

    from .parameter_registry import merge

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inventory", "build", "merge", "provider"])
    args = parser.parse_args()
    if args.action == "inventory":
        value = inventory()
        print(
            json.dumps({
                "candidate_directories": len(value["parameters"]),
                "families": len({row["family"] for row in value["parameters"]}),
                "scope": "Source census only; reviewed parameter identities are in parameter-registry.json",
            })
        )
        return
    if args.action == "provider":
        from native.tls_reference.provider import build

        report = build()
        print(json.dumps({"registered_parameters": len(report["algorithms"]), "report": ".runtime/tls-reference/provider-build-report.json"}))
        return
    if args.action == "build":
        for owner in ("signatures", "kems", "iccs"):
            subprocess.run([sys.executable, "-m", "native.ngcc.parameter_" + owner], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "native.ngcc.parameter_iccs"], cwd=ROOT, env={**os.environ, "NGCC_ICCS_ACTION": "export"}, check=True)
    report = merge()
    print(
        json.dumps({
            "parameters": len(report["algorithms"]),
            "families": len({row["family"] for row in report["algorithms"]}),
            "native_available": sum(row["native_available"] for row in report["algorithms"]),
            "tls_candidates": sum(row["tls_eligible"] for row in report["algorithms"]),
        })
    )


if __name__ == "__main__":
    main()
