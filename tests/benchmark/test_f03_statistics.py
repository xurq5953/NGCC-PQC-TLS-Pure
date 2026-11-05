"""Fixed F03 samples; no running service, data reads, or fault product API."""

from __future__ import annotations

import csv
import io
import unittest

from benchmark.export import export
from benchmark.results import distribution, relative_p50, summarize
from benchmark.transport import timing_observations


class StatisticsTests(unittest.TestCase):
    def test_csv_exports_started_rows_and_preserves_text_ns(self) -> None:
        sample = dict(
            group_id="g",
            case_id="c",
            repeat_index=1,
            request_id="r",
            signature={"algorithm_id": "test", "parameter_set_id": "p", "implementation_id": 'quoted,"value\n'},
            status="success",
            confirmed_count=100,
            online_elapsed_ms=1,
            sign_compute_ns="9007199254740993",
        )
        config = {"group_id": "g", "method": "fullchain-curl-v1", "planned_repeats": 5}
        value = export(config, [sample], "csv")
        rows = list(csv.DictReader(io.StringIO(value["content"])))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sign_compute_ns"], "9007199254740993")
        self.assertEqual(rows[0]["implementation_id"], sample["signature"]["implementation_id"])
        self.assertEqual(rows[0]["verify_compute_ns"], "")

    def test_nearest_rank_keeps_outliers_and_integer_ns(self) -> None:
        self.assertIsNone(distribution([])["p50"])
        self.assertEqual(distribution([3])["p95"], 3)
        self.assertEqual(distribution(list(range(1, 21)))["p95"], 19)
        self.assertEqual(distribution([1, 2, 3, 4, 999])["p50"], 3)
        value = str((1 << 53) + 1)
        self.assertEqual(distribution([value], unit="ns")["p95"], value)
        self.assertEqual(distribution([False, float("nan"), float("inf"), -1])["count"], 0)

    def test_failure_time_stays_in_throughput_denominator(self) -> None:
        rows = [
            dict(status="success", confirmed_count=100, online_elapsed_ms=100, sign_compute_ns="9007199254740993", curl={"tls_phase_observed_ms": 3}),
            dict(status="timeout", confirmed_count=0, online_elapsed_ms=300, curl={"tls_phase_observed_ms": 8}, error={"error_code": "NETWORK_TIMEOUT"}),
            dict(status="cancelled", confirmed_count=100, online_elapsed_ms=900),
        ]
        value = summarize({"group_id": "group", "method": "fullchain-curl-v1", "planned_repeats": 5}, rows)
        self.assertEqual(value["success_rate"], 0.5)
        self.assertEqual(value["confirmed_throughput"], 250)
        self.assertEqual(value["not_run"], 2)
        self.assertEqual(value["metrics"]["online_elapsed_ms"]["count"], 1)
        self.assertEqual(value["metrics"]["tls_phase_observed_ms"]["count"], 2)
        self.assertEqual(value["metrics"]["sign_compute_ns"]["p50"], "9007199254740993")
        self.assertTrue(value["metrics"]["tls_phase_observed_ms"]["small_sample"])

    def test_missing_time_and_zero_denominator_are_explicit(self) -> None:
        config = {"group_id": "group", "method": "fullchain-curl-v1", "planned_repeats": 2}
        empty = summarize(config, [])
        self.assertIsNone(empty["success_rate"])
        self.assertIsNone(empty["confirmed_throughput"])
        value = summarize(config, [{"status": "failed", "online_elapsed_ms": None}])
        self.assertEqual(value["success_rate"], 0)
        self.assertIsNone(value["confirmed_throughput"])
        self.assertEqual(value["throughput_reason"], "MISSING_EXECUTED_DURATION")

    def test_tls_performance_excludes_failed_partial_and_cancelled_attempts(self) -> None:
        rows = [
            dict(status="success", confirmed_count=100, online_elapsed_ms=100, curl={"tls_phase_observed_ms": 3, "raw": {"time_namelookup": 0.001}}),
            dict(status="failed", confirmed_count=99, online_elapsed_ms=300, curl={"tls_phase_observed_ms": 999, "raw": {"time_namelookup": 1}}, error={"error_code": "TLS_HANDSHAKE_FAILED"}),
            dict(status="cancelled", confirmed_count=100, online_elapsed_ms=900),
        ]
        value = summarize({"group_id": "g", "method": "tls-curl-v1", "planned_repeats": 1}, rows)
        self.assertEqual(value["confirmed_count"], 100)
        self.assertEqual(value["confirmed_throughput"], 1000)
        self.assertEqual(value["throughput_elapsed_ms"], 100)
        self.assertEqual(value["not_run"], 0)
        self.assertEqual(value["excluded_attempts"], 2)
        self.assertEqual(value["success_rate"], 0.5)
        self.assertEqual(value["metrics"]["tls_phase_observed_ms"]["count"], 1)
        self.assertEqual(value["metrics"]["tls_phase_observed_ms"]["p95"], 3)
        self.assertEqual(value["metrics"]["dns_observed_ms"]["p50"], 1)

    def test_nested_timings_are_not_added_to_total(self) -> None:
        raw = dict(time_namelookup=0.001, time_connect=0.004, time_appconnect=0.010, time_total=0.020, num_connects=1)
        phases = timing_observations(raw)
        self.assertAlmostEqual(phases["tcp_connect_observed_ms"], 3)
        self.assertAlmostEqual(phases["tls_phase_observed_ms"], 6)
        self.assertAlmostEqual(phases["post_tls_exchange_ms"], 10)
        self.assertEqual(phases["request_total_ms"], 20)
        failed = timing_observations({**raw, "time_appconnect": 0})
        self.assertIsNone(failed["tls_phase_observed_ms"])
        self.assertIsNone(failed["post_tls_exchange_ms"])
        self.assertEqual(failed["request_total_ms"], 20)

    def test_relative_elapsed_direction_and_compatibility(self) -> None:
        baseline = dict(dataset_digest="d", method="fullchain-curl-v1", topology="namespaces-v1", summary={"metrics": {"online_elapsed_ms": {"p50": 10}}})
        case = {**baseline, "summary": {"metrics": {"online_elapsed_ms": {"p50": 20}}}}
        self.assertEqual(relative_p50(case, baseline), (2, None))
        self.assertEqual(relative_p50(case, None)[1], "BASELINE_NOT_SELECTED")
        self.assertEqual(relative_p50({**case, "topology": "loopback-v1"}, baseline)[1], "INCOMPARABLE_METHOD_DATA_OR_TOPOLOGY")


if __name__ == "__main__":
    unittest.main()
