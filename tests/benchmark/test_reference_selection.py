"""Reference policy and independent TLS selection regressions."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from app.business.pqc.benchmark_api.control import DraftBody
from app.business.pqc.benchmark_api.service import public_view
from benchmark import menu, reference_catalog
from benchmark.types import parse_draft
from native.nist.catalog import algorithms as nist_algorithms
from profiles.tls import benchmark_gateway, reference_bindings, reference_materials
from profiles.tls.backends import tongsuo
from profiles.tls.inspection import inspection
from tools.contracts.boundary import normalize_control
from tools.contracts.errors import ContractError


def draft(**changes) -> dict:
    return {
        "spec_version": "tls-benchmark-v1",
        "sampling_policy": "successful_repeats",
        "dataset": {"source": "auto", "dataset_id": None},
        "key_establishment_ids": ["ke-nist-mlkem768"],
        "tls_authentication_ids": ["auth-nist-mldsa65"],
        "network_profile_ids": ["local"],
        "repetitions": 1,
        "tls_mode": "hybrid",
        "tls_backend_id": "oqs-reference",
        "classical_group": "x25519",
        "security_level": 3,
        **changes,
    }


class ReferenceSelectionTests(unittest.TestCase):
    def test_nist_minimum_is_historical_metadata_only(self) -> None:
        self.assertEqual(menu.plan(parse_draft(draft(security_level=5))), menu.plan(parse_draft(draft(security_level=0))))

    def test_large_parameter_inventory_reuses_ports_by_signature_context(self) -> None:
        signatures = [{"id": f"auth-s{index}", "kind": "signature", "available": True, "modes": ["pure_pqc"], "collection": "NGCC", "tls_name": f"sig{index}"} for index in range(300)]
        kems = [{"id": f"ke-k{index}", "kind": "kem", "available": True, "collection": "NGCC", "tls_name": f"kem{index}", "code_point": 0xF000 + index} for index in range(2)]
        with patch.object(reference_bindings, "algorithms", return_value=signatures + kems):
            rows = reference_bindings.bindings()
        self.assertEqual(len(rows), 600)
        self.assertEqual(len({row["port"] for row in rows}), 300)
        self.assertTrue(all(28000 <= row["port"] < 45000 for row in rows))
        self.assertEqual(rows[0]["port"], rows[1]["port"])
        self.assertNotEqual(rows[0]["group_aliases"], rows[1]["group_aliases"])

    def setUp(self) -> None:
        rows = nist_algorithms()
        patcher = patch("benchmark.reference_catalog.tls_proof", return_value={"tls_available_ids": [row["id"] for row in rows], "algorithms": rows})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_standard_hybrid_and_pure_use_same_independent_selections(self) -> None:
        hybrid = menu.plan(parse_draft(draft()))[0]
        pure = menu.plan(parse_draft(draft(tls_mode="pure_pqc", classical_group=None)))[0]
        self.assertEqual(hybrid["key_establishment_id"], pure["key_establishment_id"])
        self.assertNotEqual(hybrid["tls_profile_id"], pure["tls_profile_id"])

    def test_unavailable_hybrid_and_sm2_auth_are_reported_at_runtime(self) -> None:
        for changes in (
            {"key_establishment_ids": ["ke-nist-mlkem512"]},
            {"tls_authentication_ids": ["auth-classic-sm2"]},
        ):
            with self.subTest(changes=changes):
                case = menu.plan(parse_draft(draft(**changes)))[0]
                with self.assertRaises(ValueError):
                    reference_bindings.trial_binding(case["tls_profile_id"])

    def test_classical_authentication_is_independent_of_pure_pqc_key_establishment(self) -> None:
        settings = draft(tls_mode="pure_pqc", classical_group=None, tls_authentication_ids=["auth-classic-ecdsa-p256"])
        binding = reference_bindings.trial_binding(menu.plan(parse_draft(settings))[0]["tls_profile_id"])
        self.assertEqual(binding["signature_scheme"], "ecdsa_secp256r1_sha256")
        self.assertEqual(binding["group_code_point"], 0x0201)

    def test_more_than_200_combinations_use_only_the_total_repeat_limit(self) -> None:
        options = menu.options()
        keys = [item["id"] for item in options["key_establishments"][:10]]
        auth = [item["id"] for item in options["signatures"][:21]]
        selection = draft(key_establishment_ids=keys, tls_authentication_ids=auth)
        self.assertEqual(len(menu.plan(parse_draft(selection))), 210)
        self.assertEqual(len(DraftBody.model_validate(draft(tls_authentication_ids=[f"sig-{index}" for index in range(210)])).tls_authentication_ids), 210)
        self.assertNotIn("cases", options["limits"])
        with self.assertRaises(ContractError) as error:
            parse_draft({**selection, "repetitions": 5})
        self.assertEqual(error.exception.code, "EXPERIMENT_LIMIT_EXCEEDED")

    def test_menu_is_static_and_keeps_unavailable_algorithms(self) -> None:
        with patch("subprocess.run", side_effect=AssertionError("menu must not execute programs")):
            value = menu.options()
        sm2 = next(row for row in value["signatures"] if row["family"] == "SM2")
        self.assertFalse(sm2["available"])
        self.assertIn("8998", sm2["reason"])
        self.assertTrue({"ML-DSA", "SLH-DSA", "Falcon"} <= {row["family"] for row in value["signatures"]})
        self.assertEqual(len([row for row in value["key_establishments"] if row["family"] == "HQC"]), 3)

    def test_primitive_success_cannot_enable_unverified_tls(self) -> None:
        with patch("benchmark.reference_catalog.tls_proof", return_value={}):
            row = next(row for row in reference_catalog.choices("signature") if row["id"] == "auth-nist-mldsa65")
        self.assertFalse(row["available"])
        self.assertIn("TLS 验证", row["reason"])

    def test_failed_ngcc_runtime_remains_selectable_with_a_short_diagnostic(self) -> None:
        self.assertIn("KeyShare", reference_catalog.runtime_issue("hep-qc-reference-iccs", {"hep-qc-reference-iccs": "internal error"}))
        self.assertIsNone(reference_catalog.runtime_issue("hep-qc-reference-iccs", {}))

    def test_all_network_presets_can_be_planned_before_runtime_preparation(self) -> None:
        rows = menu.plan(parse_draft(draft(network_profile_ids=["local", "delay20", "limited"])))
        self.assertEqual({row["network_profile_id"] for row in rows}, {"local", "delay20", "limited"})

    def test_missing_selected_certificate_is_prepared_before_listener_activation(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(benchmark_gateway, "reference_active", return_value=True),
            patch.object(reference_materials, "paths", return_value=(Path(temporary) / "leaf", Path(temporary) / "key")),
            patch.object(reference_materials, "ca_file", return_value=Path(temporary) / "ca"),
            patch.object(reference_materials, "authentication", return_value={"validation_status": "experimental"}),
            patch.object(reference_materials, "prepare") as prepare,
        ):
            benchmark_gateway.prepare_selected_authentication("auth-example")
            prepare.assert_called_once_with(["auth-example"], backend_id="oqs-reference")

    def test_iccs_build_registration_is_available_despite_failed_functional_diagnostics(self) -> None:
        source = next(row for row in reference_catalog.ngcc.algorithms() if row["family"] == "BiT")
        source = {**source, "uses_iccs": True, "hash_backend": "ICCS", "build_status": "pass", "adaptation_status": "pass", "primitive_status": "fail", "tls_eligible": True}
        evidence = {"algorithms": [source], "tls_available_ids": [], "tls_failures": [{"id": source["id"], "reason": "upstream runtime failure"}]}
        with patch.object(reference_catalog.ngcc, "algorithms", return_value=[source]), patch.object(reference_catalog, "tls_proof", return_value=evidence):
            row = next(row for row in reference_catalog.choices("signature") if row["family"] == "BiT")
            self.assertTrue(row["available"])
            self.assertTrue(row["uses_iccs"])
            self.assertEqual(row["validation_status"], "experimental")
            self.assertIsNone(row["security_level"])
        evidence["algorithms"] = [{**source, "module_sha256": "0" * 64}]
        with patch.object(reference_catalog.ngcc, "algorithms", return_value=[source]), patch.object(reference_catalog, "tls_proof", return_value=evidence):
            row = next(row for row in reference_catalog.choices("signature") if row["family"] == "BiT")
            self.assertFalse(row["available"])

    def test_ngcc_preserves_its_own_strength_without_nist_mapping(self) -> None:
        source = next(row for row in reference_catalog.ngcc.algorithms() if row["family"] == "BiT")
        with patch("benchmark.reference_catalog.ngcc.algorithms", return_value=[{**source, "claimed_nist_level": None}]):
            bit = next(row for row in reference_catalog.algorithms() if row["family"] == "BiT")
        self.assertIsNone(bit["claimed_nist_level"])
        self.assertIsNone(bit["security_level"])
        self.assertEqual(bit["security_bits"], 128)
        self.assertEqual(bit["claimed_security_bits"], 128)

    def test_reference_evidence_paths_cross_http_boundary(self) -> None:
        value = {"runtime": {"artifacts": {".runtime/tls-reference/libssl.so.3": "a" * 64}, "reports": {"build-report.json": "b" * 64}}}
        public = public_view(value)
        self.assertEqual(normalize_control(200, {"code": "0000", "msg": "ok", "data": public}), public)
        self.assertIsInstance(public["runtime"]["reports"], list)

    def test_kernel_loss_field_crosses_http_boundary_without_changing_raw_evidence(self) -> None:
        value = {"network_observation": {"qdiscs": [{"dev": "r0", "options": {"loss-random": {"loss": 0.01, "correlation": 0}}}]}}
        public = public_view(value)
        normalized = normalize_control(200, {"code": "0000", "msg": "ok", "data": public})
        self.assertEqual(normalized["network_observation"]["qdiscs"][0]["options"]["loss_random"]["loss"], 0.01)
        self.assertIn("loss-random", value["network_observation"]["qdiscs"][0]["options"])

    def test_startup_inventory_snapshot_is_reused_but_not_retained_between_operations(self) -> None:
        rows = nist_algorithms()
        evidence = {"tls_available_ids": [row["id"] for row in rows], "algorithms": rows}
        with patch.object(benchmark_gateway, "reference_active", return_value=True), patch.object(reference_catalog, "tls_proof", return_value=evidence) as proof:
            with inspection():
                first = benchmark_gateway.registry()
                first.clear()
                self.assertTrue(benchmark_gateway.registry())
                reference_catalog.algorithms()
                self.assertEqual(proof.call_args_list.count(call()), 1)
            with inspection():
                benchmark_gateway.registry()
                self.assertEqual(proof.call_args_list.count(call()), 2)

    def test_gateway_shares_certificate_contexts_without_mixing_tls_modes_or_losing_ports(self) -> None:
        base = {"tls_backend_id": "oqs-reference", "tls_authentication_id": "auth-nist-mldsa65", "signature_scheme": "mldsa65", "cipher": "TLS_AES_256_GCM_SHA384"}
        profiles = [
            {**base, "id": "one", "port": 31000, "tls_mode": "pure_pqc", "expected_group": "mlkem512"},
            {**base, "id": "two", "port": 31004, "tls_mode": "pure_pqc", "expected_group": "mlkem768"},
            {**base, "id": "three", "port": 31008, "tls_mode": "hybrid", "expected_group": "X25519MLKEM768"},
        ]
        with (
            patch.object(benchmark_gateway, "registry", return_value=profiles),
            patch.object(benchmark_gateway, "listening_profiles", return_value=profiles),
            patch.object(reference_materials, "paths", return_value=(Path("/tmp/cert.pem"), Path("/tmp/key.pem"))),
        ):
            configuration = benchmark_gateway._template("a" * 48)
        self.assertEqual(configuration.count("ssl_certificate "), 2)
        self.assertIn("ssl_ecdh_curve mlkem512:mlkem768;", configuration)
        self.assertIn("ssl_ecdh_curve X25519MLKEM768;", configuration)
        for profile in profiles:
            self.assertEqual(configuration.count(f"listen 127.0.0.1:{profile['port']} ssl;"), 1)
            self.assertIn(f'"{profile["port"]}:{profile["expected_group"]}" {profile["id"]};', configuration)

    def test_startup_defers_existing_certificates_but_explicit_validation_still_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            materials = Path(directory)
            identity = "auth-nist-mldsa65"
            cert, key, ca, ca_key = [materials / (identity + suffix) for suffix in (".pem", ".key.pem", ".ca.pem", ".ca.key.pem")]
            for path in (cert, key, ca, ca_key):
                path.write_bytes(b"test material")
            with (
                patch.object(reference_materials, "MATERIALS", materials),
                patch("benchmark.store.Store", return_value=Mock()),
                patch("profiles.tls.reference_bindings.bindings", return_value=[{"tls_authentication_id": identity}]),
                patch.object(reference_materials, "paths", return_value=(cert, key)),
                patch.object(reference_materials, "ca_file", return_value=ca),
                patch.object(reference_materials.base, "_private_file") as private_file,
                patch.object(reference_materials, "certificate_metadata", side_effect=ContractError("PROFILE_UNVERIFIED", "Invalid certificate")) as verify,
                patch.object(reference_materials, "command", side_effect=AssertionError("Startup must not run crypto for existing materials")),
            ):
                self.assertEqual(reference_materials.prepare(validate_existing=False), {identity: {"status": "prepared"}})
                verify.assert_not_called()
                self.assertEqual(private_file.call_count, 4)
                with self.assertRaises(ContractError):
                    reference_materials.prepare()
                verify.assert_called_once_with(identity)
                ca_key.unlink()
                with self.assertRaisesRegex(ContractError, "Incomplete"):
                    reference_materials.prepare(validate_existing=False)

    def test_failed_ca_signature_is_recorded_and_missing_material_reports_its_actual_stage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            materials = Path(directory)
            identity = "auth-ngcc-ops-digital-signature-algorithm-reference-iccs"
            row = {"family": "OPS Digital Signature Algorithm", "tls_name": "opssig", "module_sha256": "a" * 64}
            cert, key, ca = [materials / (identity + suffix) for suffix in (".pem", ".key.pem", ".ca.pem")]
            store = Mock()
            with (
                patch.object(reference_materials, "MATERIALS", materials),
                patch("benchmark.store.Store", return_value=store),
                patch("profiles.tls.reference_bindings.bindings", return_value=[{"tls_authentication_id": identity}]),
                patch.object(reference_materials, "authentication", return_value=row),
                patch.object(reference_materials, "paths", return_value=(cert, key)),
                patch.object(reference_materials, "ca_file", return_value=ca),
                patch.object(reference_materials, "command", side_effect=[b"", ContractError("PROFILE_UNVERIFIED", "oqs_sig_sign: /private/build/path")]) as command,
            ):
                with self.assertRaisesRegex(ContractError, "OPS Digital Signature Algorithm.*CA 自签名.*签名接口返回失败") as failure:
                    reference_materials.prepare([identity])
                ca_arguments = command.call_args_list[1].args
                ca_subject = ca_arguments[ca_arguments.index("-subj") + 1]
                self.assertLessEqual(len(ca_subject.removeprefix("/CN=").encode()), 64)
                self.assertNotIn("/private", str(failure.exception))
                record_path, record = store.write_json.call_args.args
                self.assertEqual(record_path.name, identity + ".failure.json")
                self.assertEqual(record["module_sha256"], row["module_sha256"])
                store.read_json.return_value = record
                with self.assertRaisesRegex(ContractError, "最近一次证书准备.*CA 自签名"):
                    reference_materials.certificate_metadata(identity)
                self.assertEqual(command.call_count, 2)
                row["module_sha256"] = "b" * 64
                with self.assertRaisesRegex(ContractError, "TLS 证书尚未准备成功") as stale:
                    reference_materials.certificate_metadata(identity)
                self.assertNotIn("CA 自签名", str(stale.exception))

    def test_preparation_retries_transient_handshake_and_keeps_failures_separate(self) -> None:
        from benchmark import catalog

        row = next(row for row in reference_bindings.bindings() if row["tls_authentication_id"] == "auth-nist-mldsa65")
        profile = {"id": row["id"]}
        with (
            patch.object(benchmark_gateway, "registry", return_value=[row]),
            patch.object(benchmark_gateway, "probe", side_effect=[ContractError("TLS_HANDSHAKE_FAILED", "one failed handshake"), {}]) as probe,
            patch.object(benchmark_gateway, "prepare_selected_authentication"),
            patch.object(benchmark_gateway, "activate_selected_profiles"),
            patch.object(benchmark_gateway, "resolve_profile", return_value=profile),
            patch("benchmark.catalog.time.sleep"),
        ):
            value = catalog.options(profile_ids={row["id"]})
        self.assertEqual(probe.call_count, 2)
        self.assertTrue(value["bindings"][0]["available"])
        self.assertEqual(len(value["tls_preparation_failures"]), 1)
        self.assertEqual(value["tls_preparation_failures"][0]["error"]["error_code"], "TLS_HANDSHAKE_FAILED")

    def test_preparation_missing_material_is_reported_once_without_handshake_retry(self) -> None:
        from benchmark import catalog

        row = next(row for row in reference_bindings.bindings() if row["tls_authentication_id"] == "auth-nist-mldsa65")
        with (
            patch.object(benchmark_gateway, "registry", return_value=[row]),
            patch.object(benchmark_gateway, "probe", side_effect=ContractError("PROFILE_UNVERIFIED", "certificate preparation failed")) as probe,
            patch.object(benchmark_gateway, "prepare_selected_authentication"),
            patch.object(benchmark_gateway, "activate_selected_profiles"),
        ):
            value = catalog.options(profile_ids={row["id"]})
        self.assertEqual(probe.call_count, 1)
        self.assertFalse(value["bindings"][0]["available"])


class TongsuoSelectionTests(unittest.TestCase):
    def test_native_nist_uses_backend_proof_and_version_without_shared_object(self) -> None:
        source = next(row for row in nist_algorithms() if row["id"] == "mlkem768")
        source = {**source, "primitive_status": "not_run", "tls_eligible": False, "module_sha256": None}
        provider = {"id": source["id"], "tls_name": "MLKEM768", "code_point": 513, "implementation_source": "native", "implementation_version": "openHiTLS test version"}
        proof = {
            "algorithms": [provider],
            "tls_available_ids": [source["id"]],
            "verified_pairs": [{"key_establishment_id": source["canonical_id"], "tls_authentication_id": "auth-nist-mldsa65"}],
        }
        with patch.object(reference_catalog, "nist_algorithms", return_value=[source]), patch.object(reference_catalog, "tls_proof", return_value=proof):
            row = next(row for row in reference_catalog.choices("kem", "openhitls") if row["id"] == source["canonical_id"])
            self.assertEqual((row["implementation_source"], row["implementation_version"], row["algorithm_standard"]), ("native", "openHiTLS test version", "FIPS 203"))
            proof["verified_pairs"] = []
            self.assertFalse(reference_catalog.choices("kem", "openhitls"))

    def test_pairs_are_backend_local_and_bound_to_reference_module_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temp, patch.object(tongsuo, "prefix", return_value=Path(temp) / "install"):
            runtime = Path(temp)
            available = [row for row in reference_catalog.ngcc.algorithms() if row.get("tls_eligible") and row.get("primitive_status") == "pass" and row.get("module_sha256")]
            kems = [row for row in available if row["kind"] == "kem"][:2]
            sigs = [row for row in available if row["kind"] == "signature"][:2]
            keys = ["ke-ngcc-" + row["id"] for row in kems]
            auth = ["auth-ngcc-" + row["id"] for row in sigs]
            pairs = [{"key_establishment_id": key, "tls_authentication_id": sig} for key, sig in zip(keys, auth, strict=True)]
            provider = {"backend_id": "tongsuo", "algorithms": [*sigs, *kems]}
            validation = {"backend_id": "tongsuo", "verified_pairs": pairs, "tls_available_ids": [row["id"] for row in provider["algorithms"]], "reports": {}}

            def write_reports() -> None:
                for name in tongsuo.PROOF_REPORTS:
                    data = json.dumps(provider if name == "provider-build-report.json" else {"backend_id": "tongsuo"}).encode()
                    (runtime / name).write_bytes(data)
                    validation["reports"][name] = hashlib.sha256(data).hexdigest()
                (runtime / "validation-report.json").write_text(json.dumps(validation))

            write_reports()
            menu_entry = next(row for row in menu.options()["tls_backends"] if row["id"] == "tongsuo")
            self.assertTrue(menu_entry["available"])
            self.assertEqual(menu_entry["verified_pairs"], pairs)
            self.assertNotIn("network_profile_ids", menu_entry)
            settings = draft(tls_backend_id="tongsuo", tls_mode="pure_pqc", classical_group=None, key_establishment_ids=keys[:1], tls_authentication_ids=auth[:1])
            with inspection():
                case = menu.plan(parse_draft(settings))[0]
                binding = reference_bindings.trial_binding(case["tls_profile_id"])
                self.assertTrue(binding["id"].startswith("bench-tongsuo-"))
                self.assertGreaterEqual(binding["port"], 32000)
                for changes in ({"tls_authentication_ids": auth[1:]}, {"network_profile_ids": ["delay20"]}, {"tls_mode": "hybrid", "classical_group": "x25519"}):
                    with self.subTest(changes=changes):
                        self.assertEqual(len(menu.plan(parse_draft({**settings, **changes}))), 1)
            provider["algorithms"][0] = dict(sigs[0], module_sha256="0" * 64)
            write_reports()
            self.assertEqual(len(reference_bindings.bindings("tongsuo")), 1)
            (runtime / "handshake-report.json").write_text("{}")
            self.assertEqual(reference_bindings.bindings("tongsuo"), [])
            self.assertTrue(next(row for row in menu.options()["tls_backends"] if row["id"] == "tongsuo")["available"])


if __name__ == "__main__":
    unittest.main()
