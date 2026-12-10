"""Synthetic trace attribution/statistics tests, without reading business data."""

from __future__ import annotations

import csv
import io
import unittest

from benchmark.crypto_cpu import FIELDS, connection_cpu, verified_value
from benchmark.export import export
from benchmark.results import summarize

PACKET = {"group_id": "g", "case_id": "c", "repeat_index": 1, "request_id": "r"}
PROFILE = {"tls_backend_id": "oqs-reference", "tls_mode": "pure_pqc"}
ID = b"a" * 64


def line(role: str, done: int = 1, identity: bytes = ID, error: int = 0) -> bytes:
    values = b"1 100 0 0 1 300 0 0 1 500 0 0" if role == "client" else b"0 0 1 200 0 0 1 400 0 0 0 0"
    return b"NGCC_CPU1 " + identity + f" {role} {done} {error} ".encode() + values + b"\n"


class CryptoCpuTests(unittest.TestCase):
    def sample(self, ns: str = "100") -> dict:
        trace = connection_cpu(line("client"), line("server"), PACKET, PROFILE)
        trace["client"]["kem_keygen_cpu_ns"] = ns
        return {**PACKET, "status": "success", "tls_crypto_cpu": trace}

    def test_role_separation_and_exact_connection_attribution(self) -> None:
        trace = connection_cpu(line("client"), line("server", identity=b"b" * 64) + line("server"), PACKET, PROFILE)
        self.assertEqual(trace["trace_status"], "verified")
        self.assertEqual(trace["client"]["tls_certverify_verify_cpu_ns"], "300")
        self.assertEqual(trace["server"]["tls_certverify_sign_cpu_ns"], "200")
        self.assertEqual(trace["client"]["kem_decaps_cpu_ns"], "500")
        self.assertEqual(trace["missing_reasons"], {})

    def test_failed_timeout_retried_or_ambiguous_connections_are_excluded(self) -> None:
        for client, server in [
            (line("client", 0), line("server")),
            (line("client"), b""),
            (line("client"), line("server") * 2),
            (line("client") + line("client", identity=b"b" * 64), line("server")),
            (line("client", error=1), line("server")),
            (line("client", error=2), line("server")),
        ]:
            trace = connection_cpu(client, server, PACKET, PROFILE)
            self.assertNotEqual(trace["trace_status"], "verified")
            self.assertTrue(all(value is None for role in ("client", "server") for value in trace[role].values()))
        sample = self.sample()
        for status in ("failed", "timeout", "cancelled"):
            self.assertIsNone(verified_value({**sample, "status": status}, "kem_keygen_cpu_ns"))
        self.assertIsNone(verified_value({**sample, "request_id": "retry"}, "kem_keygen_cpu_ns"))

    def test_hybrid_pqc_part_is_not_mislabeled(self) -> None:
        trace = connection_cpu(line("client"), line("server"), PACKET, {**PROFILE, "tls_mode": "hybrid"})
        self.assertIsNone(trace["client"]["kem_keygen_cpu_ns"])
        self.assertEqual(trace["missing_reasons"]["kem_encaps_cpu_ns"], "hybrid_pqc_component_not_isolated")
        self.assertEqual(trace["server"]["tls_certverify_sign_cpu_ns"], "200")
        self.assertEqual(trace["client"]["hybrid_keygen_cpu_ns"], "100")
        self.assertEqual(trace["server"]["hybrid_encaps_cpu_ns"], "400")
        self.assertEqual(trace["client"]["hybrid_decaps_cpu_ns"], "500")
        self.assertEqual(trace["kem_scope"], "hybrid_combined")

    def test_metrics_use_independent_nearest_rank_and_preserve_large_ns(self) -> None:
        rows = [self.sample(value) for value in ("9007199254740993", "200", "100")]
        rows.append({**self.sample("999999999999999999"), "status": "failed"})
        config = {"group_id": "g", "method": "tls-benchmark-v1", "planned_repeats": 3}
        summary = summarize(config, rows)
        keygen = summary["metrics"]["kem_keygen_cpu_ns"]
        self.assertEqual((keygen["count"], keygen["p50"], keygen["p95"]), (3, "200", "9007199254740993"))
        self.assertEqual(summary["metrics"]["tls_certverify_sign_cpu_ns"]["p95"], "200")
        table = list(csv.DictReader(io.StringIO(export(config, rows, "csv")["content"])))
        self.assertEqual(table[0]["kem_keygen_cpu_ns"], "9007199254740993")
        self.assertEqual(table[-1]["kem_keygen_cpu_ns"], "")

    def test_old_wall_traces_never_become_cpu(self) -> None:
        sample = {"status": "success", "curl": {"operations_ns": {"keygen": "100"}, "tls_phase_observed_ms": 2}}
        summary = summarize({"group_id": "g", "method": "tls-benchmark-v1", "planned_repeats": 1}, [sample])
        for name in FIELDS:
            self.assertEqual(summary["metrics"][name]["count"], 0)
            self.assertIsNone(summary["metrics"][name]["p50"])
        self.assertEqual(summary["metrics"]["tls_phase_observed_ms"]["p50"], 2)

    def test_openhitls_csv_preserves_cpu_and_http_client_aliases(self) -> None:
        sample = self.sample()
        sample["tls_crypto_cpu"]["scope"] = "eal_operation_boundary"
        sample["tls_crypto_cpu"]["backend"] = "openhitls"
        sample["curl"] = {"raw": {"num_connects": 1}, "exit_code": 0}
        config = {"group_id": "g", "method": "tls-benchmark-v1", "planned_repeats": 1, "draft": {"tls_backend_id": "openhitls"}}
        result = export(config, [sample], "csv")
        rows = list(csv.DictReader(io.StringIO(result["content"])))
        self.assertEqual(rows[0]["http_num_connects"], "1")
        self.assertEqual(rows[0]["http_exit_code"], "0")
        self.assertEqual(rows[0]["kem_keygen_cpu_ns"], "100")
        self.assertEqual(rows[0]["tls_cpu_scope"], "eal_operation_boundary")


if __name__ == "__main__":
    unittest.main()
