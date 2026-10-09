"""P04 acceptance gates for the isolated Aigis and ML-KEM adapters."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from native.core import launcher
from native.core.build import compile_sources
from native.external import registry as production_registry
from tools.contracts.errors import ContractError
from tools.contracts.validate import load_bundle

GATE_IDS = tuple(f"P04-G{i:02d}" for i in range(1, 7))
ENVIRONMENT = json.loads((REPO_ROOT / ".plan/environment.lock.json").read_text("utf-8"))
BINDING = json.loads((REPO_ROOT / ".plan/repo_binding.local.json").read_text("utf-8"))
CACHE_ROOT = Path(BINDING["runtime_build_root"])
DATA_ROOT = Path(BINDING["runtime_data_root"])
UV = REPO_ROOT / ".runtime/tools/uv"
JUST = REPO_ROOT / ".runtime/tools/just"
FROZEN_PYTHON = DATA_ROOT / "framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12"
P02_EVIDENCE = REPO_ROOT / ".plan/evidence/P02.json"
P03_GATES = REPO_ROOT / "tests/native/core/gates.py"
EXTENSION_DIFF = REPO_ROOT / "native/external/extension-diff.md"
SOURCE_SELECTION = REPO_ROOT / ".plan/source-selection.json"
ProductionRegistryRunner = production_registry.RegistryRunner


class GateChecks:
    def __init__(self, gate: str) -> None:
        self.gate = gate
        self.assertions = 0
        self.failures: list[str] = []
        self.details: dict[str, object] = {}

    def check(self, condition: bool, label: str) -> None:
        self.assertions += 1
        if not condition:
            self.failures.append(label)
            print(f"FAIL {self.gate}: {label}", file=sys.stderr)

    def require(self, condition: bool, label: str) -> None:
        self.check(condition, label)
        if not condition:
            raise AssertionError(label)

    def add_report_assertions(self, count: object, label: str) -> None:
        if type(count) is int and count > 0:
            self.assertions += count
        else:
            self.check(False, f"{label} did not report a positive assertion count")


def run_process(checks: GateChecks, argv: list[str], *, label: str,
                timeout: int = 180) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(
            argv,
            cwd=REPO_ROOT,
            env={**os.environ, "OPENSSL_CONF": "/dev/null"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        checks.check(False, f"{label} failed to complete: {type(error).__name__}: {error}")
        return None


def output_json(checks: GateChecks, proc: subprocess.CompletedProcess[bytes], label: str) -> dict | None:
    try:
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        checks.check(bool(lines), f"{label} writes a structured summary line")
        value = json.loads(lines[-1].decode("utf-8", errors="strict")) if lines else None
        checks.check(isinstance(value, dict), f"{label} summary is a JSON object")
        return value if isinstance(value, dict) else None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        checks.check(False, f"{label} summary is invalid JSON: {error}")
        return None


def verify_locked_tool(checks: GateChecks, tool: Path, relative_key: str, label: str) -> bool:
    try:
        expected = ENVIRONMENT["installed_tool_sha256"][relative_key]
        actual = hashlib.sha256(tool.read_bytes()).hexdigest()
        checks.check(actual == expected, f"{label} matches frozen tool digest")
        return actual == expected
    except (KeyError, OSError) as error:
        checks.check(False, f"{label} locked executable is unavailable: {error}")
        return False


def verify_build(checks: GateChecks, suffix: str, target_names: tuple[str, ...]) -> bool:
    build_root = CACHE_ROOT / suffix
    provenance_path = build_root / "build-provenance.json"
    try:
        provenance = json.loads(provenance_path.read_text("utf-8"))
        sources = compile_sources()
        checks.check(provenance.get("sanitize") == ("ON" if suffix == "native-asan" else "OFF"),
                     f"{suffix} provenance records the expected sanitizer mode")
        checks.check(provenance.get("sources") == sources,
                     f"{suffix} source snapshot matches the current build inputs")
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        checks.check(False, f"{suffix} build provenance is unreadable or stale: {error}")
        return False

    ok = True
    binaries = provenance.get("binaries", {})
    for name in target_names:
        path = build_root / name
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            matches = path.is_file() and not path.is_symlink() and binaries.get(name) == digest
        except OSError:
            matches = False
        checks.check(matches, f"{suffix}/{name} is a real prebuilt bound by build provenance")
        ok = ok and matches
    return ok


def isolated_extension_build_root(checks: GateChecks, included_targets: tuple[str, ...]) -> Path:
    source_root = launcher.BUILD_ROOT
    provenance_path = source_root / "build-provenance.json"
    provenance = json.loads(provenance_path.read_text("utf-8"))
    checks.require(source_root.parent == CACHE_ROOT and CACHE_ROOT.resolve() == CACHE_ROOT
                   and not CACHE_ROOT.is_symlink(),
                   "frozen cache root is canonical for isolated extension build")
    checks.require(provenance.get("sources") == compile_sources(),
                   "isolated availability scenarios use current source-bound provenance")
    baseline_hash = hashlib.sha256(launcher.BINARY.read_bytes()).hexdigest()
    checks.require(provenance.get("binaries", {}).get(launcher.BINARY.name) == baseline_hash,
                   "baseline executable remains bound to the copied current provenance")

    targets = {name: source_root / name for name in included_targets}
    for name, path in targets.items():
        checks.require(path.is_file() and not path.is_symlink()
                       and provenance.get("binaries", {}).get(name)
                       == hashlib.sha256(path.read_bytes()).hexdigest(),
                       f"{name} is real and bound to the current build provenance")

    isolated = CACHE_ROOT / ("p04-isolated-build-" + uuid.uuid4().hex)
    os.mkdir(isolated, 0o700)
    try:
        shutil.copyfile(provenance_path, isolated / "build-provenance.json")
        os.chmod(isolated / "build-provenance.json", 0o600)
        for name, source in targets.items():
            target = isolated / name
            shutil.copyfile(source, target)
            os.chmod(target, 0o700)
            checks.require(hashlib.sha256(target.read_bytes()).hexdigest()
                           == provenance["binaries"][name],
                           f"isolated {name} copy retains the provenance-bound binary bytes")
        return isolated
    except BaseException:
        if isolated.resolve() == isolated and isolated.parent == CACHE_ROOT and not isolated.is_symlink():
            shutil.rmtree(isolated)
        raise


def run_prebuilt_adapter(checks: GateChecks, suffix: str, binary_name: str,
                         label: str, *, kem: bool) -> dict | None:
    build_root = CACHE_ROOT / suffix
    verify_build(checks, suffix, (binary_name,))
    binary = build_root / binary_name
    if not binary.is_file() or binary.is_symlink():
        checks.check(False, f"{label} prebuilt binary is absent or symlinked")
        return None
    env = {**os.environ, "OPENSSL_CONF": "/dev/null"}
    if suffix == "native-asan":
        env.update(ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                   UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1")
    try:
        proc = subprocess.run(
            [str(binary)], cwd=REPO_ROOT, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        checks.check(False, f"{label} prebuilt process failed: {type(error).__name__}: {error}")
        return None
    checks.check(proc.returncode == 0, f"{label} prebuilt process exits 0")
    diagnostic = proc.stderr.decode("utf-8", errors="replace")
    checks.check("AddressSanitizer" not in diagnostic and "runtime error:" not in diagnostic,
                 f"{label} has no ASan/UBSan report")
    report = output_json(checks, proc, label)
    if report is None:
        return None
    checks.add_report_assertions(report.get("assertions"), label)
    checks.check(type(report.get("skipped")) is int and report["skipped"] == 0,
                 f"{label} reports no skipped assertions")
    if kem:
        checks.check(report.get("secret_values_emitted") is False,
                     f"{label} confirms shared-secret values were not emitted")
        checks.check(type(report.get("roundtrips")) is int and report["roundtrips"] >= 64,
                     f"{label} performed at least 64 real ML-KEM roundtrips")
        checks.check(type(report.get("keygen_calls")) is int and report["keygen_calls"] >= 66,
                     f"{label} generated independent keys for roundtrip and wrong-key checks")
        checks.check(type(report.get("encaps_calls")) is int and report["encaps_calls"] >= 65
                     and type(report.get("decaps_calls")) is int and report["decaps_calls"] >= 66,
                     f"{label} executed real encapsulation and decapsulation calls")
    else:
        checks.check(report.get("status") == "PASS",
                     f"{label} upstream-comparison test reports PASS")
        checks.check(type(report.get("real_keypairs")) is int and report["real_keypairs"] > 0
                     and type(report.get("real_signatures")) is int and report["real_signatures"] > 0,
                     f"{label} exercised real Aigis keygen and signature APIs")
    return report


def runner_for(registry: ProductionRegistryRunner, group: str) -> launcher.NativeRunner:
    return next(item for item in registry.runners if item.registry_group == group)


def manifest_for(runner: launcher.NativeRunner, algorithm: str) -> dict:
    return next(item for item in runner.manifests if item["algorithm_id"] == algorithm)


def triple(manifest: dict) -> dict[str, str]:
    return {key: manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}


def execute(registry: ProductionRegistryRunner, manifest: dict, operation: str, *,
            key_ref: str | None = None, messages: tuple[str, ...] = (),
            signatures: tuple[str, ...] = (), outputs: tuple[str, ...] = (),
            ciphertext_ref: str | None = None, inputs: dict[str, bytes] | None = None,
            requested_implementation: str = "auto") -> dict:
    with registry.execute(
        triple(manifest), operation, key_ref=key_ref, message_refs=messages,
        signature_refs=signatures, output_refs=outputs, ciphertext_ref=ciphertext_ref,
        inputs=inputs or {}, requested_implementation=requested_implementation,
    ) as result:
        artifact_refs = list(outputs)
        if operation in {"keygen", "kem_roundtrip"}:
            artifact_refs.extend(f"{ref}.meta" for ref in outputs)
        return {
            "result": result.result,
            "artifacts": {ref: result.read(ref) for ref in artifact_refs},
            "events": result.events,
            "stderr": result.stderr,
        }


def keypair(registry: ProductionRegistryRunner, manifest: dict, stem: str) -> dict[str, bytes]:
    public_ref, private_ref = f"{stem}-public", f"{stem}-private"
    value = execute(registry, manifest, "keygen", outputs=(public_ref, private_ref))
    return {
        "public": value["artifacts"][public_ref],
        "private": value["artifacts"][private_ref],
        "public_meta": value["artifacts"][f"{public_ref}.meta"],
        "private_meta": value["artifacts"][f"{private_ref}.meta"],
    }


def signature_roundtrip(registry: ProductionRegistryRunner, manifest: dict,
                        gate: GateChecks, stem: str) -> tuple[dict, dict]:
    keys = keypair(registry, manifest, stem)
    message_ref, signature_ref = f"{stem}-message", f"{stem}-signature"
    message = b"PQFIN-P04-REGISTRY-PROTOCOL-V1\x00\xff"
    signed = execute(
        registry, manifest, "sign_batch", key_ref="private-key", messages=(message_ref,),
        outputs=(signature_ref,), inputs={"private-key": keys["private"],
        "private-key.meta": keys["private_meta"], message_ref: message},
    )
    verified = execute(
        registry, manifest, "verify_batch", key_ref="public-key", messages=(message_ref,),
        signatures=(signature_ref,), inputs={"public-key": keys["public"],
        "public-key.meta": keys["public_meta"], message_ref: message,
        signature_ref: signed["artifacts"][signature_ref]},
    )
    sign_item = signed["result"]["items"][0]
    verify_item = verified["result"]["items"][0]
    gate.check(signed["result"]["status"] == "PROCESSED" and sign_item["signature_actual_length"] > 0,
               f"{manifest['registration_id']} produced an actual protocol signature")
    gate.check(verify_item["valid"] is True,
               f"{manifest['registration_id']} verified the exact original message bytes")
    gate.check(signed["stderr"].find(keys["private"].hex()) < 0
               and verified["stderr"].find(keys["public"].hex()) < 0,
               f"{manifest['registration_id']} diagnostics contain no raw key bytes")
    return signed["result"], verified["result"]


def run_with_registry(gate: GateChecks, callback) -> None:
    base = launcher.PRIVATE_ROOT
    run_root = base / f"acceptance-{uuid.uuid4().hex}"
    try:
        gate.require(not base.is_symlink() and base.resolve() == base,
                     "frozen private runtime root is canonical")
        os.mkdir(run_root, 0o700)
        launcher.PRIVATE_ROOT = run_root
        registry = ProductionRegistryRunner()
        callback(registry)
    finally:
        launcher.PRIVATE_ROOT = base
        if run_root.exists() and run_root.resolve() == run_root and run_root.parent == base:
            shutil.rmtree(run_root)


def check_registry_capabilities(checks: GateChecks, registry: ProductionRegistryRunner) -> None:
    checks.check(len(registry.manifests) == 4 and len(registry._capabilities) == 4,
                 "dynamic registry discovers two baseline signatures, Aigis and ML-KEM")
    by_id = {item["algorithm_id"]: item for item in registry._capabilities}
    for algorithm in ("ecdsa", "ml-dsa", "aigis-sig", "ml-kem"):
        cap = by_id.get(algorithm, {})
        checks.check(cap.get("declared") is True and cap.get("built") is True
                     and cap.get("selftest_passed") is True and cap.get("runtime_compatible") is True
                     and cap.get("available") is True and cap.get("reason_code") is None,
                     f"{algorithm} availability follows a real registered build and selftest")
    checks.check(by_id.get("aigis-sig", {}).get("actual_implementation") == "ref",
                 "Aigis auto dispatch reports the proven REF implementation")
    checks.check(by_id.get("ml-kem", {}).get("actual_implementation") == "auto",
                 "ML-KEM reports liboqs auto dispatch without an AVX2 claim")


def verify_p02_source_snapshots(checks: GateChecks) -> None:
    import importlib.util

    p02 = json.loads(P02_EVIDENCE.read_text("utf-8"))
    source_snapshot = p02.get("source_snapshot", {})
    router_spec = importlib.util.spec_from_file_location(
        "p04_readonly_route_plan", REPO_ROOT / "Plan/tools/route_plan.py")
    if router_spec is None or router_spec.loader is None:
        checks.check(False, "read-only route_plan snapshot function is unavailable")
        return
    router = importlib.util.module_from_spec(router_spec)
    router_spec.loader.exec_module(router)
    for scope, root in (("contracts", REPO_ROOT / "contracts/v1"),
                        ("contract_tools", REPO_ROOT / "tools/contracts")):
        actual = router.snapshot_paths(REPO_ROOT, [root.relative_to(REPO_ROOT).as_posix()])
        checks.check(source_snapshot.get(scope) == actual,
                     f"P02 {scope} source remains byte-identical to its frozen baseline")


def run_kem_registry_roundtrip(checks: GateChecks, registry: ProductionRegistryRunner) -> None:
    kem_runner = runner_for(registry, "kem")
    manifest = manifest_for(kem_runner, "ml-kem")
    value = execute(registry, manifest, "kem_roundtrip")
    result = value["result"]
    checks.check(result["shared_secret_match"] is True and result["shared_secret_length"] == 32,
                 "B07 KEM roundtrip matches a real encapsulation and decapsulation")
    checks.check(not any(key in result for key in ("shared_secret", "secret", "secret_bytes"))
                 and "shared_secret" not in value["stderr"]
                 and all("secret" not in event for event in value["events"]),
                 "B07 KEM roundtrip exposes no shared-secret bytes in result, events or diagnostics")


def kem_secret_fields_absent(checks: GateChecks, value: dict, label: str) -> None:
    result = value["result"]
    allowed_decision_fields = {"shared_secret_match", "shared_secret_length"}
    secret_payload_fields = [key for key in result
                             if "secret" in key.lower() and key not in allowed_decision_fields]
    checks.check(not secret_payload_fields
                 and type(result.get("shared_secret_match")) is bool
                 and type(result.get("shared_secret_length")) is int
                 and "secret" not in value["stderr"].lower()
                 and all(not any("secret" in str(key).lower() for key in event)
                         for event in value["events"]),
                 f"{label} exposes only the B07 match/length decision and no secret material")


def run_kem_external_ciphertext(checks: GateChecks, registry: ProductionRegistryRunner,
                                manifest: dict, stem: str) -> None:
    keys = keypair(registry, manifest, stem + "-keys")
    base_inputs = {"kem-private": keys["private"], "kem-private.meta": keys["private_meta"]}
    source = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                     outputs=("origin-ciphertext",), inputs=base_inputs)
    ciphertext = source["artifacts"]["origin-ciphertext"]
    sidecar = source["artifacts"]["origin-ciphertext.meta"]
    checks.check(len(ciphertext) == 1088 and bool(sidecar),
                 "trusted sidecar and fixed-length ciphertext came from a real prior Execution.read")
    kem_secret_fields_absent(checks, source, "internal encapsulation")

    inputs = {**base_inputs, "origin-ciphertext": ciphertext,
              "origin-ciphertext.meta": sidecar}
    valid = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                    ciphertext_ref="origin-ciphertext", inputs=inputs)
    checks.check(valid["result"]["status"] == "PROCESSED"
                 and valid["result"]["shared_secret_match"] is True
                 and valid["result"]["shared_secret_length"] == 32,
                 "external ciphertext with its real trusted sidecar decapsulates and matches")
    kem_secret_fields_absent(checks, valid, "external ciphertext match")

    changed = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
    changed_inputs = {**inputs, "origin-ciphertext": changed}
    bitflip = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                      ciphertext_ref="origin-ciphertext", inputs=changed_inputs)
    checks.check(bitflip["result"]["status"] == "PROCESSED"
                 and bitflip["result"]["shared_secret_match"] is False
                 and bitflip["result"]["shared_secret_length"] == 32,
                 "fixed-length ciphertext bitflip reaches real implicit rejection and reports mismatch")
    kem_secret_fields_absent(checks, bitflip, "bitflipped ciphertext")

    reexport = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                       ciphertext_ref="origin-ciphertext", outputs=("changed-reexport",),
                       inputs=changed_inputs)
    checks.check(reexport["result"]["shared_secret_match"] is False
                 and len(reexport["artifacts"]["changed-reexport"]) == 1088
                 and bool(reexport["artifacts"]["changed-reexport.meta"]),
                 "negative ciphertext re-export preserves a bounded private sidecar")
    reexport_inputs = {**base_inputs,
                       "changed-reexport": reexport["artifacts"]["changed-reexport"],
                       "changed-reexport.meta": reexport["artifacts"]["changed-reexport.meta"]}
    repeated = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                       ciphertext_ref="changed-reexport", inputs=reexport_inputs)
    checks.check(repeated["result"]["status"] == "PROCESSED"
                 and repeated["result"]["shared_secret_match"] is False,
                 "re-export cannot rebind a negative ciphertext to a matching secret commitment")
    kem_secret_fields_absent(checks, reexport, "negative ciphertext re-export")
    kem_secret_fields_absent(checks, repeated, "re-exported negative ciphertext")

    second = keypair(registry, manifest, stem + "-wrong-key")
    wrong_key_inputs = {"kem-private": second["private"],
                        "kem-private.meta": second["private_meta"],
                        "origin-ciphertext": ciphertext,
                        "origin-ciphertext.meta": sidecar}
    wrong_key = execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                        ciphertext_ref="origin-ciphertext", inputs=wrong_key_inputs)
    checks.check(wrong_key["result"]["status"] == "PROCESSED"
                 and wrong_key["result"]["shared_secret_match"] is False
                 and wrong_key["result"]["shared_secret_length"] == 32,
                 "ciphertext paired with a different registered private key reaches real decapsulation and mismatches")
    kem_secret_fields_absent(checks, wrong_key, "wrong-key ciphertext")

    for label, supplied in (
        ("missing sidecar", {key: value for key, value in inputs.items()
                              if key != "origin-ciphertext.meta"}),
        ("sidecar triple mismatch", {**inputs, "origin-ciphertext.meta":
                                     b"PQFINKEM1 not-ml-kem " + sidecar.split(b" ", 2)[2]}),
    ):
        try:
            execute(registry, manifest, "kem_roundtrip", key_ref="kem-private",
                    ciphertext_ref="origin-ciphertext", inputs=supplied)
            checks.check(False, f"{label} is rejected before a result can claim a match")
        except ContractError as error:
            checks.check(error.code == "NATIVE_INPUT_INVALID",
                         f"{label} fails closed as an invalid controlled input")


def run_preflight_kem() -> int:
    checks = GateChecks("P04-preflight-kem")
    verify_locked_tool(checks, UV, ".runtime/tools/uv", "frozen uv")
    verify_locked_tool(checks, JUST, ".runtime/tools/just", "frozen just")
    reports = []
    for suffix in ("native", "native-asan"):
        report = run_prebuilt_adapter(checks, suffix, "pqfin-kem-test", f"{suffix} ML-KEM adapter test", kem=True)
        if report is not None:
            reports.append({"build": suffix, "assertions": report.get("assertions"),
                            "roundtrips": report.get("roundtrips"),
                            "keygen_calls": report.get("keygen_calls"),
                            "encaps_calls": report.get("encaps_calls"),
                            "decaps_calls": report.get("decaps_calls")})
    checks.details["prebuilt_tests"] = reports
    return emit(checks)


def run_preflight_registry() -> int:
    checks = GateChecks("P04-preflight-registry-smoke")
    verify_locked_tool(checks, UV, ".runtime/tools/uv", "frozen uv")
    verify_locked_tool(checks, JUST, ".runtime/tools/just", "frozen just")
    try:
        def smoke(registry: ProductionRegistryRunner) -> None:
            check_registry_capabilities(checks, registry)
            run_kem_registry_roundtrip(checks, registry)
            run_kem_external_ciphertext(
                checks, registry, manifest_for(runner_for(registry, "kem"), "ml-kem"),
                "p04-preflight-kem-external")
        run_with_registry(checks, smoke)
    except Exception as error:
        context = (f" code={error.code} field={error.field}"
                   if isinstance(error, ContractError) else "")
        checks.check(False, f"RegistryRunner smoke failed: {type(error).__name__}:{context} {error}")
    return emit(checks)


def run_g01(checks: GateChecks) -> None:
    selection = json.loads(SOURCE_SELECTION.read_text("utf-8"))["selected_source"]
    checks.check(selection.get("id") == "pqmagic-aigis-sig"
                 and selection.get("commit") == "b9ea5ce134966b8f90d637bab97178a92ae130f3"
                 and selection.get("algorithm_family") == "Aigis-sig",
                 "selected Aigis source and fixed upstream commit are recorded")
    checks.check(selection.get("parameter_set_id") == "mode2-sm3"
                 and selection.get("parameter_value") == 2
                 and selection.get("hash_backend") == "SM3 upstream default",
                 "selected parameter and SM3 backend match the frozen P04 tuple")
    source_root = REPO_ROOT / ".runtime/upstream/pqmagic"
    source_hashes = selection.get("api_source_sha256", {})
    for relative, expected in source_hashes.items():
        try:
            actual = hashlib.sha256((source_root / relative).read_bytes()).hexdigest()
        except OSError:
            actual = None
        checks.check(actual == expected, f"frozen Aigis upstream source hash matches {relative}")
    checks.check(bool(source_hashes), "source selection contains upstream API/source hash pins")

    try:
        def exercise(registry: ProductionRegistryRunner) -> None:
            check_registry_capabilities(checks, registry)
            aigis = runner_for(registry, "aigis")
            manifest = manifest_for(aigis, "aigis-sig")
            checks.check(manifest["backend"] == "external_executable"
                         and manifest["source_commit"] == selection["commit"]
                         and manifest["kind"] == "signature"
                         and manifest["length_bounds"]["public_key_max_bytes"] == 1312
                         and manifest["length_bounds"]["private_key_max_bytes"] == 3376
                         and manifest["length_bounds"]["signature_max_bytes"] == 2445,
                         "Aigis manifest is independent of liboqs and uses frozen raw lengths")
            sign_result, verify_result = signature_roundtrip(registry, manifest, checks, "p04-g01-aigis")
            checks.check(set(sign_result) == set(verify_result),
                         "keygen/sign/verify use the unchanged B07 result field schema")
            checks.details["aigis"] = {"registration_id": manifest["registration_id"],
                                       "source_commit": manifest["source_commit"],
                                       "binary_sha256": aigis.binary_sha256,
                                       "actual_implementation": aigis.actual_implementation}
        run_with_registry(checks, exercise)
    except Exception as error:
        checks.check(False, f"real Aigis protocol test failed: {type(error).__name__}: {error}")


def run_g02(checks: GateChecks) -> None:
    try:
        def exercise(registry: ProductionRegistryRunner) -> None:
            aigis = runner_for(registry, "aigis")
            manifest = manifest_for(aigis, "aigis-sig")
            keys = keypair(registry, manifest, "p04-g02-aigis")
            second = keypair(registry, manifest, "p04-g02-other")
            message = b"P04 negative binary payload\x00\xff"
            signature_ref = "p04-g02-signature"
            signed = execute(
                registry, manifest, "sign_batch", key_ref="private-key", messages=("message",),
                outputs=(signature_ref,), inputs={"private-key": keys["private"],
                "private-key.meta": keys["private_meta"], "message": message},
            )
            signature = signed["artifacts"][signature_ref]
            tests = (
                ("changed message", keys, message + b"!", signature),
                ("wrong public key", second, message, signature),
                ("truncated signature", keys, message, signature[:-1]),
            )
            for label, selected_keys, selected_message, selected_signature in tests:
                verified = execute(
                    registry, manifest, "verify_batch", key_ref="public-key", messages=("message",),
                    signatures=("signature",), inputs={"public-key": selected_keys["public"],
                    "public-key.meta": selected_keys["public_meta"], "message": selected_message,
                    "signature": selected_signature},
                )
                item = verified["result"]["items"][0]
                checks.check(verified["result"]["status"] == "PROCESSED" and item["valid"] is False,
                             f"Aigis treats {label} as a real invalid-signature decision")

            try:
                execute(
                    registry, manifest, "verify_batch", key_ref="public-key", messages=("message",),
                    signatures=("signature",), inputs={"public-key": keys["public"],
                    "public-key.meta": keys["public_meta"], "message": message,
                    "signature": signature + b"\x00"},
                )
                checks.check(False, "oversized Aigis signature must be rejected by the native input bound")
            except ContractError as error:
                checks.check(error.code == "LIMIT_EXCEEDED",
                             "one-byte-over-bound signature is rejected with LIMIT_EXCEEDED")

        run_with_registry(checks, exercise)
    except Exception as error:
        checks.check(False, f"real Aigis negative protocol checks failed: {type(error).__name__}: {error}")

    reports = []
    for suffix in ("native", "native-asan"):
        report = run_prebuilt_adapter(checks, suffix, "pqfin-aigis-test",
                                      f"{suffix} Aigis upstream comparison", kem=False)
        if report is not None:
            reports.append({"build": suffix, "assertions": report.get("assertions"),
                            "real_keypairs": report.get("real_keypairs"),
                            "real_signatures": report.get("real_signatures")})
    checks.details["upstream_comparison"] = reports


def run_g03(checks: GateChecks) -> None:
    reports = []
    for suffix in ("native", "native-asan"):
        report = run_prebuilt_adapter(checks, suffix, "pqfin-kem-test",
                                      f"{suffix} ML-KEM adapter test", kem=True)
        if report is not None:
            reports.append({"build": suffix, "assertions": report.get("assertions"),
                            "roundtrips": report.get("roundtrips"),
                            "keygen_calls": report.get("keygen_calls"),
                            "encaps_calls": report.get("encaps_calls"),
                            "decaps_calls": report.get("decaps_calls")})
    try:
        def exercise(registry: ProductionRegistryRunner) -> None:
            check_registry_capabilities(checks, registry)
            run_kem_registry_roundtrip(checks, registry)
            run_kem_external_ciphertext(
                checks, registry, manifest_for(runner_for(registry, "kem"), "ml-kem"),
                "p04-g03-kem-external")
        run_with_registry(checks, exercise)
    except Exception as error:
        checks.check(False, f"RegistryRunner KEM roundtrip failed: {type(error).__name__}: {error}")
    checks.details["prebuilt_tests"] = reports


def run_g04(checks: GateChecks) -> None:
    try:
        def exercise(registry: ProductionRegistryRunner) -> None:
            check_registry_capabilities(checks, registry)
            shape_by_algorithm: dict[str, tuple[set[str], set[str]]] = {}
            aigis_runner = runner_for(registry, "aigis")
            aigis_manifest = manifest_for(aigis_runner, "aigis-sig")
            for group, algorithm in (("baseline", "ecdsa"), ("baseline", "ml-dsa"),
                                     ("aigis", "aigis-sig")):
                item_runner = runner_for(registry, group)
                manifest = manifest_for(item_runner, algorithm)
                signed, verified = signature_roundtrip(registry, manifest, checks, "p04-g04-" + algorithm)
                shape_by_algorithm[algorithm] = (set(signed), set(signed["items"][0]))
                checks.check(set(signed) == set(verified)
                             and set(signed["items"][0]) == set(verified["items"][0]),
                             f"{algorithm} task/result fields follow the common B07 protocol")
            distinct_shapes = {tuple(sorted(top)) + ("|",) + tuple(sorted(item))
                               for top, item in shape_by_algorithm.values()}
            checks.check(len(distinct_shapes) == 1,
                         "ECDSA, ML-DSA and Aigis expose the same task/result fields")
            bundle = load_bundle()
            result_fields = set(bundle["$defs"]["crypto_result"]["properties"])
            item_fields = set(bundle["$defs"]["crypto_result_item"]["properties"])
            checks.check(all(top == result_fields and item == item_fields
                             for top, item in shape_by_algorithm.values()),
                         "actual signature results match the frozen B07 schema field set")
            verify_p02_source_snapshots(checks)

            kem_runner = runner_for(registry, "kem")
            kem_manifest = manifest_for(kem_runner, "ml-kem")
            rejected = 0
            for operation in ("sign_batch", "verify_batch"):
                try:
                    execute(registry, kem_manifest, operation, key_ref="private-key",
                            messages=("message",),
                            signatures=("signature",) if operation == "verify_batch" else (),
                            outputs=("signed",) if operation == "sign_batch" else ())
                except ContractError as error:
                    checks.check(error.code == "NATIVE_INPUT_INVALID",
                                 f"KEM {operation} is rejected by the common native contract")
                    rejected += error.code == "NATIVE_INPUT_INVALID"
            checks.check(rejected == 2, "KEM is never exposed as a payment-signature operation")

            old_build = launcher.BUILD_ROOT
            isolated_build = isolated_extension_build_root(checks, ("pqfin-kem-native",))
            try:
                checks.check(not (isolated_build / "pqfin-aigis-native").exists(),
                             "isolated build root omits only the Aigis executable")
                launcher.BUILD_ROOT = isolated_build
                partial = ProductionRegistryRunner()
                partial_caps = {item["algorithm_id"]: item for item in partial._capabilities}
                checks.check(partial_caps.get("aigis-sig", {}).get("declared") is True
                             and partial_caps.get("aigis-sig", {}).get("built") is False
                             and partial_caps.get("aigis-sig", {}).get("selftest_passed") is False
                             and partial_caps.get("aigis-sig", {}).get("available") is False
                             and partial_caps.get("aigis-sig", {}).get("reason_code") == "NATIVE_UNAVAILABLE",
                             "production registry retains the valid Aigis declaration as unavailable when its binary is absent")
                checks.check(partial_caps.get("ecdsa", {}).get("available") is True
                             and partial_caps.get("ml-dsa", {}).get("available") is True
                             and partial_caps.get("ml-kem", {}).get("available") is True,
                             "missing Aigis binary does not hide verified baseline and KEM capabilities")
                try:
                    execute(partial, aigis_manifest, "keygen",
                            outputs=("p04-unbuilt-aigis-public", "p04-unbuilt-aigis-private"))
                    checks.check(False, "production registry must refuse execution of unbuilt Aigis")
                except ContractError as error:
                    checks.check(error.code == "NATIVE_UNAVAILABLE",
                                 "production registry refuses unbuilt Aigis with NATIVE_UNAVAILABLE")
                retained_ecdsa = manifest_for(runner_for(partial, "baseline"), "ecdsa")
                signature_roundtrip(partial, retained_ecdsa, checks, "p04-g04-retained-ecdsa")
                run_kem_registry_roundtrip(checks, partial)
            finally:
                launcher.BUILD_ROOT = old_build
                if (isolated_build.exists() and isolated_build.resolve() == isolated_build
                        and isolated_build.parent == CACHE_ROOT and not isolated_build.is_symlink()):
                    shutil.rmtree(isolated_build)

            selftest_build = isolated_extension_build_root(
                checks, ("pqfin-aigis-native", "pqfin-kem-native"))
            original_native_runner = launcher.NativeRunner
            try:
                launcher.BUILD_ROOT = selftest_build

                def fail_aigis_selftest(group="baseline"):
                    if group == "aigis":
                        raise ContractError("SELFTEST_FAILED", "Injected classified selftest failure")
                    return original_native_runner(group)

                launcher.NativeRunner = fail_aigis_selftest
                failed_selftest = ProductionRegistryRunner()
                failed_caps = {item["algorithm_id"]: item for item in failed_selftest._capabilities}
                failed_aigis = failed_caps.get("aigis-sig", {})
                checks.check(failed_aigis.get("declared") is True
                             and failed_aigis.get("built") is True
                             and failed_aigis.get("selftest_passed") is False
                             and failed_aigis.get("runtime_compatible") is False
                             and failed_aigis.get("available") is False
                             and failed_aigis.get("reason_code") == "SELFTEST_FAILED"
                             and failed_aigis.get("binary_sha256")
                             == hashlib.sha256((selftest_build / "pqfin-aigis-native").read_bytes()).hexdigest(),
                             "classified selftest failure retains a built but unavailable Aigis record bound to its real binary")
                checks.check(failed_caps.get("ecdsa", {}).get("available") is True
                             and failed_caps.get("ml-dsa", {}).get("available") is True
                             and failed_caps.get("ml-kem", {}).get("available") is True,
                             "classified Aigis selftest failure preserves other groups after their real selftests")
                try:
                    execute(failed_selftest, aigis_manifest, "keygen",
                            outputs=("p04-selftest-failed-public", "p04-selftest-failed-private"))
                    checks.check(False, "production registry must refuse the failed-selftest Aigis capability")
                except ContractError as error:
                    checks.check(error.code == "SELFTEST_FAILED",
                                 "production registry exposes the classified selftest reason on selection")

                def fail_aigis_source(group="baseline"):
                    if group == "aigis":
                        raise ContractError("SOURCE_UNVERIFIED", "Injected source-integrity failure")
                    return original_native_runner(group)

                launcher.NativeRunner = fail_aigis_source
                try:
                    ProductionRegistryRunner()
                    checks.check(False, "source-integrity errors must not degrade into unavailable capabilities")
                except ContractError as error:
                    checks.check(error.code == "SOURCE_UNVERIFIED",
                                 "production registry fails closed on a source-integrity error")

                original_load_json = production_registry.load_json

                def invalid_aigis_schema(raw):
                    value = original_load_json(raw)
                    if b"aigis-sig" in raw:
                        value[0]["backend"] = "invalid-backend"
                    return value

                production_registry.load_json = invalid_aigis_schema
                try:
                    ProductionRegistryRunner()
                    checks.check(False, "schema-invalid declarations must not degrade into unavailable capabilities")
                except ContractError as error:
                    checks.check(error.code == "SCHEMA_INVALID",
                                 "production registry fails closed on an invalid manifest schema")
                finally:
                    production_registry.load_json = original_load_json
            finally:
                launcher.NativeRunner = original_native_runner
                launcher.BUILD_ROOT = old_build
                if (selftest_build.exists() and selftest_build.resolve() == selftest_build
                        and selftest_build.parent == CACHE_ROOT and not selftest_build.is_symlink()):
                    shutil.rmtree(selftest_build)
            checks.details["signature_result_fields"] = sorted(result_fields)
            checks.details["signature_item_fields"] = sorted(item_fields)
        run_with_registry(checks, exercise)
    except Exception as error:
        checks.check(False, f"dynamic registry/schema checks failed: {type(error).__name__}: {error}")


def run_g05(checks: GateChecks) -> None:
    try:
        def exercise(registry: ProductionRegistryRunner) -> None:
            aigis = runner_for(registry, "aigis")
            manifest = manifest_for(aigis, "aigis-sig")
            capability = next(item for item in aigis._capabilities if item["algorithm_id"] == "aigis-sig")
            selection = json.loads(SOURCE_SELECTION.read_text("utf-8"))["selected_source"]
            checks.check(capability["requested_implementation"] == "auto"
                         and capability["actual_implementation"] == "ref"
                         and capability["available"] is True,
                         "auto request reports only the real registered REF implementation")
            checks.check(selection.get("available_implementations") == ["std"]
                         and manifest["implementation_id"] == "pqmagic-ref",
                         "only the available upstream standard implementation is declared")
            aigis_source = REPO_ROOT / ".runtime/upstream/pqmagic/sig/aigis-sig"
            implementation_dirs = sorted(path.name for path in aigis_source.iterdir() if path.is_dir())
            checks.check(implementation_dirs == ["std"],
                         "frozen Aigis source contains no AVX2 implementation target")

            build_ninja = CACHE_ROOT / "native/build.ninja"
            ninja_lines = build_ninja.read_text("utf-8").splitlines()
            edge_indexes = [index for index, line in enumerate(ninja_lines)
                            if line.startswith("build ") and "pqfin_aigis_source.dir/" in line
                            and ".o:" in line]
            edge_blocks = []
            for index in edge_indexes:
                end = index + 1
                while end < len(ninja_lines) and ninja_lines[end].startswith((" ", "\t")):
                    end += 1
                edge_blocks.append(ninja_lines[index:end])
            expected_flags = ("-march=x86-64", "-mtune=generic", "-fno-tree-vectorize",
                              "-fno-tree-slp-vectorize")
            per_source_flags = [next((line.strip()[8:] for line in block
                                      if line.strip().startswith("FLAGS = ")), "")
                                for block in edge_blocks]
            flags_match = bool(edge_blocks) and all(
                all(flag in flags for flag in expected_flags)
                and "-march=native" not in flags and "-mavx2" not in flags
                for flags in per_source_flags)
            checks.check(flags_match,
                         "actual Ninja edges for every Aigis source use generic x86-64 flags with vectorization disabled")

            try:
                execute(registry, manifest, "benchmark", requested_implementation="avx2")
                checks.check(False, "explicit AVX2 request must be denied")
            except ContractError as error:
                checks.check(error.code == "IMPLEMENTATION_UNVERIFIED",
                             "explicit AVX2 request is rejected without fallback")
            unproven = aigis.capability(manifest, requested="avx2")
            checks.check(unproven["available"] is False
                         and unproven["reason_code"] == "IMPLEMENTATION_UNVERIFIED",
                         "unbuilt AVX2 capability remains unavailable with an explicit reason")
            checks.details["avx2"] = {"declared": False, "available": False,
                                      "reason": "no Aigis AVX2 implementation or target in frozen source"}
        run_with_registry(checks, exercise)
    except Exception as error:
        checks.check(False, f"REF/AVX2 guard checks failed: {type(error).__name__}: {error}")


def run_g06(checks: GateChecks) -> None:
    measurement_lock = REPO_ROOT / ".plan/claims/measurement.lock"
    if not measurement_lock.is_dir():
        checks.check(False, "P03 full regression requires the active formal measurement lock")
        return
    verify_locked_tool(checks, UV, ".runtime/tools/uv", "frozen uv")
    verify_locked_tool(checks, JUST, ".runtime/tools/just", "frozen just")
    verify_p02_source_snapshots(checks)

    proc = run_process(
        checks,
        [str(UV), "run", "--no-project", "--offline", "--python", str(FROZEN_PYTHON),
         str(P03_GATES), "--case", "all"],
        label="P03 six-gate regression", timeout=2400,
    )
    if proc is not None:
        checks.check(proc.returncode == 0, "complete P03 gate runner exits 0")
        report = output_json(checks, proc, "P03 six-gate regression")
        if report is not None:
            counts = report.get("counts", {})
            p03_ids = [f"P03-G{i:02d}" for i in range(1, 7)]
            checks.add_report_assertions(report.get("assertions"), "P03 six-gate regression")
            checks.check(report.get("status") == "PASS" and report.get("skipped") == 0
                         and all(type(counts.get(gate)) is int and counts[gate] > 0 for gate in p03_ids),
                         "all six P03 gates pass with positive assertions and no skips")
            if report.get("failures"):
                for failure in report["failures"]:
                    checks.check(False, f"P03 regression failure: {failure}")
            checks.details["p03"] = {"assertions": report.get("assertions"), "counts": counts}
        if proc.stderr:
            checks.details["p03_stderr_sha256"] = hashlib.sha256(proc.stderr).hexdigest()
    else:
        checks.check(False, "P03 regression process did not return a report")

    extension_text = EXTENSION_DIFF.read_text("utf-8")
    required = ("native/CMakeLists.txt", "native/core/launcher.py", "native/core/build.py",
                "native/core/include/pqfin.h", "native/core/common.c", "Business and frontend files are outside P04")
    for phrase in required:
        checks.check(phrase in extension_text, f"extension-diff documents shared boundary: {phrase}")
    terms = re.compile(r"aigis-sig|ml-kem|pqmagic|p04", re.IGNORECASE)
    business_roots = (REPO_ROOT / "app/business/pqc", REPO_ROOT / "web/src/views/pqc",
                      REPO_ROOT / "web/src/service/pqc")
    scanned = 0
    for root in business_roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in {".py", ".ts", ".vue"}:
                scanned += 1
                try:
                    found = terms.search(path.read_text("utf-8"))
                except UnicodeDecodeError as error:
                    checks.check(False, f"business source is not readable UTF-8: {path}: {error}")
                    continue
                checks.check(found is None,
                             f"business/frontend source has no P04-specific algorithm branch: {path.relative_to(REPO_ROOT)}")
    checks.check(scanned > 0, "business/frontend scan covered actual source files")
    checks.details["business_files_scanned"] = scanned


def emit(checks: GateChecks) -> int:
    if checks.assertions == 0:
        checks.check(False, "gate executed zero assertions")
    status = "FAIL" if checks.failures else "PASS"
    exit_code = 0 if status == "PASS" else 1
    report = {"gate_id": checks.gate, "status": status, "assertions": checks.assertions,
              "skipped": 0, "failures": checks.failures, "exit_code": exit_code}
    if checks.details:
        report["details"] = checks.details
    print(json.dumps(report, ensure_ascii=True, separators=(",", ":")))
    return exit_code


def run_gate(gate: str) -> int:
    checks = GateChecks(gate)
    try:
        if gate == "P04-G01":
            run_g01(checks)
        elif gate == "P04-G02":
            run_g02(checks)
        elif gate == "P04-G03":
            run_g03(checks)
        elif gate == "P04-G04":
            run_g04(checks)
        elif gate == "P04-G05":
            run_g05(checks)
        elif gate == "P04-G06":
            run_g06(checks)
    except Exception as error:
        checks.check(False, f"uncaught gate error: {type(error).__name__}: {error}")
    return emit(checks)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=(*GATE_IDS, "all"))
    parser.add_argument("--preflight-kem", action="store_true")
    parser.add_argument("--preflight-registry", action="store_true")
    args = parser.parse_args()
    if args.preflight_kem and not args.preflight_registry and args.case is None:
        return run_preflight_kem()
    if args.preflight_registry and not args.preflight_kem and args.case is None:
        return run_preflight_registry()
    if args.case is None or args.preflight_kem or args.preflight_registry:
        parser.error("select exactly one gate case or one preflight mode")
    gates = GATE_IDS if args.case == "all" else (args.case,)
    failures = 0
    for gate in gates:
        failures += run_gate(gate)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
