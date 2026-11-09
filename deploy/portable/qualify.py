"""Qualify fixed workloads with real TLS on this instance before admission."""

from __future__ import annotations

import subprocess
import sys

from benchmark.qualification import status
from benchmark.workloads import WORKLOAD_PROFILES
from profiles.tls.benchmark_gateway import registry


def ensure() -> None:
    for backend, mode in (("oqs-reference", "pure_pqc"), ("tongsuo", "pure_pqc"), ("openhitls", "pure_pqc"), ("oqs-reference", "hybrid")):
        pair = next(row for row in registry(backend) if row["key_establishment_id"] == "ke-nist-mlkem768" and row["tls_authentication_id"] == "auth-nist-mldsa65" and row["tls_mode"] == mode)
        if all(status(backend, pair["id"], workload)["available"] for workload in WORKLOAD_PROFILES):
            continue
        subprocess.run([sys.executable, "-m", "tests.benchmark.fixed_workload_live", "--backend", backend, "--mode", mode], check=True, timeout=600)
        if not all(status(backend, pair["id"], workload)["available"] for workload in WORKLOAD_PROFILES):
            raise RuntimeError(f"Fixed workload qualification did not complete for {backend}/{mode}")


if __name__ == "__main__":
    ensure()
