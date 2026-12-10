"""Regressions for NGCC HTTP representation and per-request inspection lifetime."""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.business.pqc.benchmark_api.service import public_view
from benchmark import menu
from benchmark.engine import execute_group
from benchmark.store import Store
from benchmark.types import Draft, parse_draft
from profiles.tls.inspection import inspection, once_per_inspection
from tests.benchmark.test_f02_core import draft
from tools.contracts.boundary import normalize_control
from tools.contracts.errors import ContractError


def registered_plan(selection: Draft) -> list[dict]:
    binding = {
        "id": "bench-ref-s0-k0-v1",
        "key_establishment_id": selection.key_establishment_ids[0],
        "tls_authentication_id": selection.tls_authentication_ids[0],
        "tls_mode": selection.tls_mode,
        "classical_group": selection.classical_group,
    }
    with patch("profiles.tls.reference_bindings.bindings", return_value=[binding]):
        return menu.plan(selection, trial=False)


class NgccApiTests(unittest.TestCase):
    def test_menu_and_submission_do_not_run_runtime_checks(self) -> None:
        from app.business.pqc.benchmark_api.service import create

        with tempfile.TemporaryDirectory() as temporary, patch("benchmark.catalog.options", side_effect=AssertionError("runtime check during HTTP")):
            root = Path(temporary)
            root.chmod(0o700)
            store = Store(root)
            choices = menu.options()
            self.assertEqual(choices["validation"], "on_start")
            self.assertTrue({"BiT", "COMPASS-SIG", "DARTS"} <= {row["family"] for row in choices["signatures"] if row["collection"] == "NGCC"})
            self.assertTrue(any(not row["available"] for row in choices["signatures"]))
            self.assertNotIn("bindings", choices)
            with patch("app.business.pqc.benchmark_api.service.Store", return_value=store):
                accepted = create("owner1", str(uuid4()), draft())
            config = store.group_config("owner1", accepted["group_id"])
            self.assertEqual(config["environment"]["validation"], "pending")
            self.assertEqual(config["cases"][0]["network_profile"]["topology"], "pending")

    def test_preparation_failure_is_visible_without_running_messages(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o700)
            store = Store(root)
            selection = parse_draft(draft())
            accepted = store.submit("owner1", str(uuid4()), selection, registered_plan(selection), {"validation": "pending"})

            def unavailable(*, progress: Callable[[str], None], draft: Draft, profile_ids: set[str]) -> dict:
                self.assertEqual(draft, selection)
                self.assertEqual(profile_ids, {"bench-ref-s0-k0-v1"})
                progress("algorithms")
                raise ContractError("NATIVE_UNAVAILABLE", "selected algorithm unavailable")

            with patch("benchmark.catalog.options", side_effect=unavailable), patch("benchmark.transport.send_packet") as send:
                summary = execute_group(accepted["group_id"], lambda: False, store=store)
            status = store.read_json(store.group_path(accepted["group_id"]) / "status.json")
            self.assertEqual(status["status"], "failed")
            self.assertEqual(status["progress"]["percent"], 3)
            self.assertEqual(status["progress"]["phase"], "failed")
            self.assertEqual(summary["started_repeats"], 0)
            send.assert_not_called()

    def test_managed_group_passes_its_selected_gateway_to_transport_and_closes_it(self) -> None:
        from benchmark.cycle_protocol import receive

        with tempfile.TemporaryDirectory() as temporary:
            store = Store(Path(temporary))
            selection = parse_draft({**draft(), "repetitions": 1})
            planned = registered_plan(selection)
            group_id = store.submit("owner1", str(uuid4()), selection, planned, {"validation": "pending"})["group_id"]
            profile = {"id": planned[0]["tls_profile_id"], "runtime_id": "test"}
            ready = [{**planned[0], "tls_profile": profile, "network_profile": {"id": "local", "topology": "loopback-v1"}}]

            def send(packet: dict, registered: dict, **kwargs: object) -> dict:
                self.assertEqual(registered, profile)
                self.assertIs(kwargs["experiment_gateway"], gateway_class.return_value)
                self.assertIsNone(kwargs["network_lease"])
                return {"response": receive(store, packet, profile["id"]), "error": None, "curl": {}, "tls_evidence": {}}

            with (
                patch("benchmark.network.capability", return_value={"available": False}) as capability,
                patch("benchmark.network.create_lease") as gateway_class,
                patch("benchmark.catalog.options", return_value={}) as options,
                patch("benchmark.catalog.expand", return_value=ready),
                patch("profiles.tls.benchmark_gateway.registry", return_value=[profile]),
                patch("profiles.tls.benchmark_gateway.resolve_profile", return_value=profile) as resolve,
                patch("benchmark.transport.send_packet", side_effect=send),
            ):
                gateway_class.return_value.namespaced = False
                gateway_class.return_value.shaped = False
                gateway_class.return_value.topology = "loopback-v1"
                summary = execute_group(group_id, lambda: False, store=store, managed_gateway=True)

            self.assertEqual(summary["confirmed_count"], 100)
            capability.assert_called_once_with(restore_runtime=True)
            self.assertEqual(options.call_args.kwargs["profile_ids"], {profile["id"]})
            resolve.assert_called_once_with(profile["id"], group_id=group_id)
            gateway_class.return_value.start.assert_called_once()
            gateway_class.return_value.close.assert_called_once()

    def test_tls_engine_sends_unsigned_messages_and_has_no_message_crypto_metrics(self) -> None:
        from benchmark.cycle_protocol import receive
        from benchmark.export import export

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o700)
            store = Store(root)
            selection = parse_draft({**draft(), "repetitions": 1})
            cases = registered_plan(selection)
            profile = {"id": cases[0]["tls_profile_id"], "runtime_id": "test"}
            cases[0].update(tls_profile=profile, network_profile={"id": "local", "topology": "loopback-v1"})
            accepted = store.submit("owner1", str(uuid4()), selection, cases, {"validation": "verified"})

            def transport(packet: dict, registered: dict, **kwargs: object) -> dict:
                self.assertEqual(registered, profile)
                self.assertTrue(all(set(row) == {"item_index", "payload_b64"} for row in packet["records"]))
                context = store.read_json(store.group_path(accepted["group_id"]) / "cases" / packet["case_id"] / "context.json")
                self.assertNotIn("signature", context)
                ack = receive(store, packet, profile["id"])
                return {"response": ack, "error": None, "curl": {}, "tls_evidence": {}}

            with (
                patch("profiles.tls.benchmark_gateway.resolve_profile", return_value=profile),
                patch("benchmark.transport.send_packet", side_effect=transport),
            ):
                summary = execute_group(accepted["group_id"], lambda: False, store=store)
            self.assertEqual(summary["confirmed_count"], 100)
            self.assertEqual(summary["method"], "tls-benchmark-v1")
            self.assertNotIn("sign_compute_ns", summary["metrics"])
            sample = store.samples(accepted["group_id"])[0]
            self.assertNotIn("signature", sample)
            self.assertNotIn("verified_count", sample)
            config = store.group_config("owner1", accepted["group_id"])
            self.assertNotIn("sign_compute_ns", export(config, [sample], "csv")["content"].splitlines()[0])

    def test_identity_maps_cross_control_boundary_without_changing_saved_facts(self) -> None:
        facts = {"artifacts": {".runtime/ngcc/install/lib/oqsprovider.so": "a" * 64}, "modules": {"bit-128-shake": "b" * 64}}
        profile = {"runtime": {"ngcc_gateway_extension": facts}}
        internal = {"bindings": [{"profile": profile}], "config": {"cases": [{"tls_profile": profile}]}, "cases": [{"tls_profile": profile}]}
        original = deepcopy(internal)
        response = public_view(internal)
        self.assertEqual(normalize_control(200, {"code": "0000", "msg": "ok", "data": response}), response)
        self.assertEqual(internal, original)
        exposed = response["bindings"][0]["profile"]["runtime"]["ngcc_gateway_extension"]
        self.assertEqual(exposed["artifacts"], [{"path": ".runtime/ngcc/install/lib/oqsprovider.so", "sha256": "a" * 64}])
        self.assertEqual(exposed["modules"], [{"algorithm_id": "bit-128-shake", "sha256": "b" * 64}])

    def test_tls_failure_is_retained_and_101_attempts_supply_100_successful_repeats(self) -> None:
        from benchmark.cycle_protocol import receive
        from benchmark.export import export

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o700)
            store = Store(root)
            selection = parse_draft({**draft(), "repetitions": 100})
            cases = registered_plan(selection)
            profile = {"id": cases[0]["tls_profile_id"], "runtime_id": "test"}
            cases[0].update(tls_profile=profile, network_profile={"id": "local", "topology": "loopback-v1"})
            accepted = store.submit("owner1", str(uuid4()), selection, cases, {"validation": "verified"})
            calls = []

            def transport(packet: dict, registered: dict, **kwargs: object) -> dict:
                calls.append(packet)
                if len(calls) == 1:
                    return {"response": None, "error": {"error_code": "TLS_HANDSHAKE_FAILED", "message": "signature failed"}, "curl": {"tls_phase_observed_ms": 9999}, "tls_evidence": None}
                return {"response": receive(store, packet, profile["id"]), "error": None, "curl": {"tls_phase_observed_ms": 1}, "tls_evidence": {}}

            with patch("profiles.tls.benchmark_gateway.resolve_profile", return_value=profile), patch("benchmark.transport.send_packet", side_effect=transport), patch("benchmark.engine.time.sleep"):
                summary = execute_group(accepted["group_id"], lambda: False, store=store)
            rows = store.samples(accepted["group_id"])
            status = store.read_json(store.group_path(accepted["group_id"]) / "status.json")
            self.assertEqual(len(calls), 101)
            self.assertEqual(len({packet["request_id"] for packet in calls}), 101)
            self.assertEqual([packet["repeat_index"] for packet in calls], list(range(1, 102)))
            self.assertEqual([row["target_repeat_index"] for row in rows[:3]], [1, 1, 2])
            self.assertEqual([row["retry_index"] for row in rows[:3]], [0, 1, 0])
            self.assertEqual(rows[0]["error"]["error_code"], "TLS_HANDSHAKE_FAILED")
            self.assertEqual((summary["success"], summary["failed"], summary["started_repeats"], summary["not_run"]), (100, 1, 101, 0))
            self.assertEqual(summary["confirmed_count"], 10000)
            self.assertEqual(summary["metrics"]["tls_phase_observed_ms"]["count"], 100)
            self.assertEqual(summary["metrics"]["tls_phase_observed_ms"]["p95"], 1)
            self.assertEqual(status["status"], "completed_with_failures")
            self.assertEqual(status["progress"]["completed_repeats"], 100)
            self.assertEqual(status["progress"]["attempted_repeats"], 101)
            self.assertEqual(status["progress"]["percent"], 100)
            config = store.group_config("owner1", accepted["group_id"])
            csv = export(config, rows, "csv")["content"]
            self.assertIn("target_repeat_index", csv.splitlines()[0])
            self.assertIn("TLS_HANDSHAKE_FAILED", csv)

    def test_permanent_tls_failure_has_a_bound_and_cancel_can_stop_retries(self) -> None:
        for cancel in (False, True):
            with self.subTest(cancel=cancel), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                root.chmod(0o700)
                store = Store(root)
                selection = parse_draft({**draft(), "repetitions": 1})
                cases = registered_plan(selection)
                profile = {"id": cases[0]["tls_profile_id"], "runtime_id": "test"}
                cases[0].update(tls_profile=profile, network_profile={"id": "local", "topology": "loopback-v1"})
                accepted = store.submit("owner1", str(uuid4()), selection, cases, {"validation": "verified"})
                failure = {"response": None, "error": {"error_code": "TLS_HANDSHAKE_FAILED", "message": "failed"}, "curl": {}, "tls_evidence": None}
                with (
                    patch("profiles.tls.benchmark_gateway.resolve_profile", return_value=profile),
                    patch("benchmark.transport.send_packet", return_value=failure) as transport,
                    patch("benchmark.engine.time.sleep"),
                ):
                    summary = execute_group(accepted["group_id"], lambda: cancel and transport.call_count > 0, store=store)
                status = store.read_json(store.group_path(accepted["group_id"]) / "status.json")
                self.assertEqual(transport.call_count, 1 if cancel else 10)
                self.assertEqual(summary["success"], 0)
                self.assertEqual(summary["not_run"], 1)
                self.assertEqual(status["status"], "cancelled" if cancel else "failed")
                if not cancel:
                    self.assertEqual(status["error"]["error_code"], "TLS_RETRY_LIMIT")

    def test_inspection_reuses_checks_only_inside_one_request(self) -> None:
        calls = []

        @once_per_inspection
        def checked(name: str) -> dict:
            calls.append(name)
            return {"checks": [len(calls)]}

        with inspection():
            checked("module")["checks"].clear()
            with inspection():
                self.assertEqual(checked("module"), {"checks": [1]})
        with inspection():
            self.assertEqual(checked("module"), {"checks": [2]})
        self.assertEqual(checked("module"), {"checks": [3]})

    def test_failed_inspection_does_not_leave_cached_success_for_next_request(self) -> None:
        state = {"valid": True}

        @once_per_inspection
        def checked() -> bool:
            if not state["valid"]:
                raise RuntimeError("artifact changed")
            return True

        with self.assertRaisesRegex(RuntimeError, "request failed"):
            with inspection():
                self.assertTrue(checked())
                raise RuntimeError("request failed")
        state["valid"] = False
        with inspection(), self.assertRaisesRegex(RuntimeError, "artifact changed"):
            checked()


if __name__ == "__main__":
    unittest.main()
