"""Fresh P09 lane-A cases for signatures, TLS, registry, and artifacts.

The module deliberately defers runtime imports until a gate is entered.  The
P09 dispatcher installs its live context first, and the case functions reuse
small P07 helpers without invoking a historical gate.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import copy
import hashlib
import http.client
import json
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
_FIXTURE_ALGORITHM = "aigis-sig-p09-unbuilt-fixture"
_FIXTURE_PARAMETER = "mode2-sm3-p09-fixture"
_FIXTURE_IMPLEMENTATION = "pqmagic-ref-p09-unbuilt"


def packet_variant(
    packet: dict[str, Any],
    *,
    run_id: str | None = None,
    signature: bytes | None = None,
    mutate_signature: bool = False,
) -> dict[str, Any]:
    """Return one first-record packet with fresh transport identities."""
    if not isinstance(packet, dict) or not isinstance(packet.get("records"), list) or not packet["records"]:
        raise ValueError("a non-empty packet is required")
    if signature is not None and mutate_signature:
        raise ValueError("choose one signature transformation")
    value = copy.deepcopy(packet)
    value["packet_id"] = str(uuid.uuid4())
    value["request_id"] = str(uuid.uuid4())
    value["records"] = [copy.deepcopy(packet["records"][0])]
    if run_id is not None:
        value["run_id"] = run_id
    if signature is not None or mutate_signature:
        original = base64.b64decode(value["records"][0]["signature_b64"], validate=True)
        if signature is None:
            if not original:
                raise ValueError("the registered signature must not be empty")
            changed = bytes((original[0] ^ 1,)) + original[1:]
        else:
            changed = signature
        if not changed:
            raise ValueError("replacement signature must not be empty")
        value["records"][0]["signature_b64"] = base64.b64encode(changed).decode("ascii")
    return value


def unbuilt_signature_manifest(source: dict[str, Any]) -> dict[str, Any]:
    """Clone a real closed Aigis declaration with a unique unavailable triple."""
    value = copy.deepcopy(source)
    value.update(
        algorithm_id=_FIXTURE_ALGORITHM,
        parameter_set_id=_FIXTURE_PARAMETER,
        implementation_id=_FIXTURE_IMPLEMENTATION,
        registration_id=f"{_FIXTURE_ALGORITHM}:{_FIXTURE_PARAMETER}:{_FIXTURE_IMPLEMENTATION}",
    )
    return value


def decode_artifact(downloaded: dict[str, Any]) -> bytes:
    """Validate exact artifact content length and SHA before returning bytes."""
    if not isinstance(downloaded, dict) or downloaded.get("encoding") != "base64":
        raise ValueError("artifact encoding is not the fixed base64 representation")
    raw = base64.b64decode(downloaded.get("content_b64", ""), validate=True)
    if type(downloaded.get("size_bytes")) is not int or len(raw) != downloaded["size_bytes"]:
        raise ValueError("artifact content length differs from its declaration")
    if not isinstance(downloaded.get("sha256"), str) or hashlib.sha256(raw).hexdigest() != downloaded["sha256"]:
        raise ValueError("artifact content digest differs from its declaration")
    return raw


def _control_body(response: Any) -> dict[str, Any]:
    try:
        value = response.json()
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _artifact_bypass_violations() -> list[str]:
    """Find production imports of test factories and mint access at acceptance."""
    business_root = ROOT / "app/business/pqc"
    violations: list[str] = []
    for path in sorted(business_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
                if any(name.startswith("tests.business.pqc.test_factory") for name in names):
                    violations.append("test-factory-import")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                names = [alias.name for alias in node.names]
                if module.startswith("tests.business.pqc.test_factory") or any(name.startswith("tests.business.pqc.test_factory") for name in names):
                    violations.append("test-factory-import")
    repository = ROOT / "app/business/pqc/business/repository.py"
    source = repository.read_text(encoding="utf-8")
    if "_mint_from_verified_payload" in source:
        violations.append("acceptance-mint-access")
    return violations


def _curl_verify_probe(
    runs: Any,
    profile_id: str,
    *,
    body: bytes = b"{}",
    group: str | None = None,
    ca_file: Path | None = None,
    host: str = "localhost",
    with_auth: bool = False,
    extra_headers: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run the frozen OQS curl policy with only the fixed P05 negative knobs."""
    from app.business.pqc.transport import client as transport
    from profiles.tls import gateway

    _profile, url, binary, client_headers, frozen_ca, _certificate = transport._check_profile(profile_id)
    directory = runs._private_workdir("negative-curl")
    request_path = directory / "request.json"
    runs._write_private(request_path, body)
    for name in ("body.bin", "response.headers"):
        runs._write_private(directory / name, b"")
    argv = transport._curl_argv(binary, profile_id, url, frozen_ca, client_headers, request_path, directory)
    argv[argv.index("--max-time") + 1] = "10"
    if group is not None:
        argv[argv.index("--curves") + 1] = group
    if ca_file is not None:
        argv[argv.index("--cacert") + 1] = str(ca_file)
    if host != "localhost":
        port = url.split(":", 2)[2].split("/", 1)[0]
        argv[-1] = f"https://{host}:{port}/api/pqc/v1/bank/verify-packet"
    if not with_auth:
        credential = "@" + str(client_headers)
        position = argv.index(credential)
        del argv[position - 1 : position + 1]
    if extra_headers:
        position = argv.index("--data-binary")
        injected: list[str] = []
        for header in extra_headers:
            injected.extend(("--header", header))
        argv[position:position] = injected
    try:
        completed = subprocess.run(
            argv,
            cwd=ROOT,
            env=transport._safe_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "http_status": None, "request_id": None, "stats": None, "event": None, "body": b"", "timed_out": True}
    try:
        stats = transport.parse_curl_stats(completed.stdout)
    except (ValueError, TypeError):
        stats = None
    raw_headers = runs._read_private(directory / "response.headers", gateway.RUNTIME, 1024 * 1024)
    raw_body = runs._read_private(directory / "body.bin", gateway.RUNTIME, 16 * 1024 * 1024)
    status = request_id = None
    event = None
    if stats is not None and stats["http_code"] != "000":
        try:
            status, request_id, _headers = transport._parse_response_headers(raw_headers)
            if status != int(stats["http_code"]):
                status = None
                request_id = None
            elif request_id is not None:
                event = gateway.read_access_event(request_id)
        except (ValueError, TimeoutError, OSError):
            pass
    return {
        "exit_code": completed.returncode,
        "http_status": status,
        "request_id": request_id,
        "stats": stats,
        "event": event,
        "body": raw_body,
        "timed_out": False,
    }


def _check_trusted_event(checks: Any, event: Any, packet: dict[str, Any], profile_id: str, group: str, *, correlated: bool = True) -> None:
    checks.require(isinstance(event, dict), "a completed TLS request has exactly one trusted access event")
    if not isinstance(event, dict):
        return
    checks.equal(event.get("profile_id"), profile_id, "trusted event records the negotiated registered profile")
    checks.equal(event.get("group"), group, "trusted event records the actual negotiated TLS group")
    if not correlated:
        for field in ("run_id", "packet_id", "client_request_id"):
            checks.require(event.get(field) in {"", "-"}, "packet validation refusal publishes no untrusted packet correlation")
        return
    checks.equal(event.get("run_id"), packet["run_id"], "trusted event run identity comes from the parsed packet")
    checks.equal(event.get("packet_id"), packet["packet_id"], "trusted event packet identity comes from the parsed packet")
    checks.equal(event.get("client_request_id"), packet["request_id"], "trusted event request identity comes from the parsed packet")


def _acceptance_tuple(row: Any) -> tuple[Any, ...]:
    return (
        row.state,
        row.valid,
        row.reason_code,
        row.payload_digest,
        copy.deepcopy(row.payment_snapshot),
    )


class _ExpansionChecksAdapter:
    """Forward expansion-helper assertions into the active P09 gate checks."""

    def __init__(self, checks: Any, gate_id: str) -> None:
        self._checks = checks
        self._gate_id = gate_id

    def check(self, condition: Any, label: str) -> None:
        self._checks.check(condition, f"{self._gate_id}: {label}")

    def require(self, condition: Any, label: str) -> None:
        self._checks.require(condition, f"{self._gate_id}: {label}")


async def _assert_acceptance_unchanged(checks: Any, run_id: str, payment_id: str, expected: tuple[Any, ...]) -> None:
    from uuid import UUID

    from app.business.pqc.domain.models import Acceptance

    row = await Acceptance.filter(run_id=UUID(run_id), payment_id=payment_id).first()
    checks.require(row is not None, "the original P09 Acceptance row remains present")
    if row is not None:
        checks.equal(_acceptance_tuple(row), expected, "negative packet leaves the full persisted Acceptance tuple unchanged")
    checks.equal(
        await Acceptance.filter(run_id=UUID(run_id), state="ACCEPTED").count(),
        100,
        "negative packet adds no accepted payment to the fresh one-packet Run",
    )


async def gate_g01(checks: Any) -> None:
    from tests.phase1.fixtures import current
    from tests.runs import gates as runs

    context = current()
    actor = context.actor
    capabilities = await runs._capabilities(checks, actor)
    checks.require(capabilities.get("demo_mode") is True, "the isolated P09 runtime enables only the fixed demonstration fault")
    algorithm = runs._select_algorithm(checks, capabilities, "ml-dsa", "65")

    # First-ever invalid signature is a separate fresh PENDING item.  The
    # worker preserves the frozen record/signature and changes exactly one fen.
    pending_dataset = await runs._new_dataset(checks, actor, 1, 0x5090101)
    pending_digest = pending_dataset["dataset_digest"]
    pending_item = copy.deepcopy(pending_dataset["items"][0])
    pending_run = await runs._new_run(
        checks,
        actor,
        pending_dataset,
        algorithm,
        "tls-hybrid-v1",
        packet_size=1,
        fault_plan="first-amount-plus-one",
    )
    await runs._run_worker_once(checks)
    await runs._wait_terminal(checks, actor, pending_run["run_id"])
    pending_result = await runs._run_result(checks, actor, pending_run["run_id"])
    checks.equal(pending_result["state"], "COMPLETED_WITH_REJECTIONS", "first invalid signature completes as a classified rejection")
    checks.equal(pending_result["counts"].get("accepted"), 0, "first invalid signature accepts no item")
    checks.equal(pending_result["counts"].get("rejected"), 1, "first invalid signature rejects exactly its one item")
    checks.require(
        len(pending_result.get("items", [])) == 1
        and pending_result["items"][0].get("state") == "REJECTED"
        and pending_result["items"][0].get("valid") is False
        and pending_result["items"][0].get("reason_code") == "SIGNATURE_INVALID",
        "the real first-time C verification failure is persisted as REJECTED/SIGNATURE_INVALID",
    )
    checks.require(
        len(pending_result.get("attempts", [])) == 1 and pending_result["attempts"][0].get("state") == "CONFIRMED" and pending_result["attempts"][0].get("http_status") == 200,
        "first-ever invalid signature is a confirmed HTTP 200 per-item result, not a transport failure",
    )
    from app.business.pqc.bank_transport.storage import resolve_context
    from native.external.registry import RegistryRunner
    from tools.contracts.canonical_encoding import CONTEXT_FIELDS, decode_payload, encode_payload

    packet_files = runs._packet_files(pending_run["run_id"])
    checks.equal(len(packet_files), 1, "one-item invalid-signature Run sends one actual packet")
    if packet_files:
        wire = packet_files[0][1]["records"][0]
        changed_payload = base64.b64decode(wire["payload_b64"], validate=True)
        signed_context, changed_record = decode_payload(changed_payload)
        checks.equal(changed_record, dict(pending_item, amount_fen=pending_item["amount_fen"] + 1), "fixed demonstration changes only the first signed amount by one fen")
        registered = runs._load_run_json(pending_run["run_id"], "context.json")
        checks.equal(signed_context, {key: registered[key] for key in CONTEXT_FIELDS}, "changed payload preserves the exact server-registered RunContext")
        _registration, public_key, public_metadata = resolve_context(pending_run["run_id"])
        original_payload = encode_payload(signed_context, pending_item)
        native = RegistryRunner()
        with native.execute(
            algorithm,
            "verify_batch",
            key_ref="p09-pending-public",
            message_refs=["p09-original-payload"],
            signature_refs=["p09-preserved-signature"],
            inputs={
                "p09-pending-public": public_key,
                "p09-pending-public.meta": public_metadata,
                "p09-original-payload": original_payload,
                "p09-preserved-signature": base64.b64decode(wire["signature_b64"], validate=True),
            },
        ) as checked:
            checks.require(
                len(checked.result.get("items", [])) == 1 and checked.result["items"][0].get("valid") is True,
                "the signature bytes preserved in the changed packet still verify over the original frozen payment with real C",
            )
    after_dataset = runs._active_data(actor.request("GET", f"/datasets/{pending_dataset['dataset_id']}"))
    checks.equal(after_dataset.get("dataset_digest"), pending_digest, "fixed signature fault does not change the frozen Dataset digest")
    checks.equal(after_dataset.get("items"), [pending_item], "fixed signature fault does not change the frozen Dataset record")
    runs._assert_partition(checks, pending_result)

    # One real 100-row C-signed packet is accepted and held after commit.  The
    # fixed hold is packet-sized, so these focused negative requests remain a
    # single P09 packet while preserving the immutable accepted tuple.
    dataset = await runs._new_dataset(checks, actor, 100, 0x5090102)
    run = await runs._new_run(checks, actor, dataset, algorithm, "tls-hybrid-v1", packet_size=100)
    runs._enable_first_response_hold(checks, run["run_id"])
    worker = await runs._start_worker()
    held: dict[str, Any] | None = None
    try:
        _packet_path, original_packet = await runs._wait_packet_file(checks, actor, run["run_id"])
        held = await runs._wait_first_response_held(checks, run["run_id"], original_packet)
        checks.equal(await runs._wait_accepted_count(run["run_id"], 100, timeout_seconds=50), 100, "all real C-signed workload rows committed before negative requests")
        from uuid import UUID

        from app.business.pqc.domain.models import Acceptance

        payment_id = original_packet["records"][0]["payment_id"]
        accepted = await Acceptance.filter(run_id=UUID(run["run_id"]), payment_id=payment_id).first()
        checks.require(accepted is not None and accepted.state == "ACCEPTED", "the selected packet item is accepted before each negative request")
        if accepted is None:
            return
        before = _acceptance_tuple(accepted)

        async def post_variant(packet: dict[str, Any], profile_id: str, expected_status: int, expected_error: str, group: str, *, correlated: bool = True) -> None:
            from app.business.pqc.orchestration import runtime_files

            directory = runs._private_workdir("conflict-packet")
            path = directory / "request.json"
            runs._write_private(path, runtime_files.json_bytes(packet))
            observed = await asyncio.to_thread(runs._run_fixed_packet, profile_id, path)
            checks.equal(observed.get("http_status"), expected_status, "real OQS curl receives the exact expected bank conflict layer")
            body = observed.get("body")
            checks.require(isinstance(body, dict) and body.get("error_code") == expected_error, "bank response uses the single frozen error code for this negative case")
            _check_trusted_event(checks, observed.get("event"), packet, profile_id, group, correlated=correlated)
            await _assert_acceptance_unchanged(checks, run["run_id"], payment_id, before)

        # The payload stays fixed; only one signature byte changes.  The bank
        # runs actual C verify_batch, then immutable outcome CAS returns 409.
        changed_signature = packet_variant(original_packet, mutate_signature=True)
        await post_variant(changed_signature, "tls-hybrid-v1", 409, "CONTENT_CONFLICT", "X25519MLKEM768")

        # A different real C key signs the exact canonical payload.  The bank's
        # registered original public key rejects this signature at C verify.
        from native.external.registry import RegistryRunner

        native = RegistryRunner()
        with native.execute(algorithm, "keygen", output_refs=["p09-wrong-public", "p09-wrong-private"]) as keys:
            wrong_private = keys.read("p09-wrong-private")
            wrong_private_meta = keys.read("p09-wrong-private.meta")
        payload = base64.b64decode(original_packet["records"][0]["payload_b64"], validate=True)
        with native.execute(
            algorithm,
            "sign_batch",
            key_ref="p09-wrong-private",
            message_refs=["p09-wrong-message"],
            output_refs=["p09-wrong-signature"],
            inputs={
                "p09-wrong-private": wrong_private,
                "p09-wrong-private.meta": wrong_private_meta,
                "p09-wrong-message": payload,
            },
        ) as signed:
            signature = signed.read("p09-wrong-signature")
        wrong_key_packet = packet_variant(original_packet, signature=signature)
        await post_variant(wrong_key_packet, "tls-hybrid-v1", 409, "CONTENT_CONFLICT", "X25519MLKEM768")

        # Outer Run identity and actual gateway profile are each changed alone.
        cross_run = packet_variant(original_packet, run_id=str(uuid.uuid4()))
        # The semantic packet parser rejects the outer/payload Run mismatch
        # before the route can emit identity headers from a validated packet.
        await post_variant(cross_run, "tls-hybrid-v1", 409, "RUN_CONTEXT_MISMATCH", "X25519MLKEM768", correlated=False)
        wrong_profile = packet_variant(original_packet)
        await post_variant(wrong_profile, "tls-classical-v1", 409, "PROFILE_MISMATCH", "X25519")
    finally:
        await runs._release_first_response(checks, run["run_id"], held, confirm=held is not None)
        await runs._wait_worker(checks, worker, timeout_seconds=660)
    await runs._wait_terminal(checks, actor, run["run_id"])
    result = await runs._run_result(checks, actor, run["run_id"])
    checks.equal(result["counts"].get("accepted"), 100, "the four negative cases preserve the unique accepted partition")
    checks.equal(result["counts"].get("rejected"), 0, "rejected conflict requests do not create item rejections")
    runs._clear_released_response_markers(checks, run["run_id"])
    runs._assert_partition(checks, result)


async def gate_g02(checks: Any) -> None:
    from uuid import UUID

    from app.business.pqc.domain.models import Acceptance
    from profiles.tls import gateway
    from tests.phase1.fixtures import current
    from tests.runs import gates as runs
    from tests.tls import fixtures as tls_fixtures
    from tools.contracts.canonical_encoding import load_json

    current()
    profile_id = "tls-hybrid-v1"
    _profile, _url, _binary, _client_headers, _ca_file, _certificate = __import__("app.business.pqc.transport.client", fromlist=["_check_profile"])._check_profile(profile_id)
    wrong_ca = Path("/etc/ssl/certs/ca-certificates.crt")
    checks.require(wrong_ca.is_file(), "the frozen Ubuntu runtime has a non-project CA bundle for this controlled negative")
    for label, kwargs in (
        ("wrong CA", {"ca_file": wrong_ca}),
        ("wrong hostname", {"host": "127.0.0.1"}),
        ("disjoint TLS group", {"group": "X25519"}),
    ):
        observed = _curl_verify_probe(runs, profile_id, **kwargs)
        checks.require(not observed.get("timed_out") and observed.get("exit_code") not in (None, 0), f"{label} fails in the real fixed OQS curl handshake")
        checks.require(observed.get("http_status") is None, f"{label} fails before an HTTP bank response")
        checks.require(
            isinstance(observed.get("stats"), dict) and observed["stats"].get("http_code") == "000",
            f"{label} produces the fixed curl HTTP 000 status without a successful fallback",
        )

    fixture = tls_fixtures.create_fixture(profile_id)
    packet = tls_fixtures.signed_packet(fixture)
    body = json.dumps(packet, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    owned_run_id = UUID(packet["run_id"])
    checks.equal(await Acceptance.filter(run_id=owned_run_id).count(), 0, "verify-only fixture begins without any Acceptance row")
    forged = _curl_verify_probe(
        runs,
        profile_id,
        body=body,
        with_auth=True,
        extra_headers=(
            "X-PQFIN-Internal-Token: attacker-controlled",
            "X-PQFIN-Request-ID: " + "f" * 32,
            "X-PQFIN-TLS-Profile: tls-classical-v1",
            "X-PQFIN-TLS-Version: TLSv1.2",
            "X-PQFIN-TLS-Group: X25519",
            "X-PQFIN-TLS-Cipher: forged-cipher",
            "X-PQFIN-Connection-ID: 999999",
            "X-PQFIN-Connection-Requests: 99",
            "X-PQFIN-Session-Reused: r",
            "X-PQFIN-Early-Data: 1",
            "X-PQFIN-Run-ID: " + "a" * 36,
            "X-PQFIN-Packet-ID: " + "b" * 36,
            "X-PQFIN-Client-Request-ID: " + "c" * 36,
        ),
    )
    checks.equal(forged.get("http_status"), 200, "authenticated forged-header request reaches actual verify-only bank route")
    result = load_json(forged.get("body", b""))
    checks.require(
        result.get("run_id") == packet["run_id"]
        and result.get("packet_id") == packet["packet_id"]
        and result.get("request_id") == packet["request_id"]
        and len(result.get("items", [])) == 1
        and result["items"][0].get("valid") is True,
        "verify-only response is bound to the actual real C-signed packet rather than caller-supplied identity headers",
    )
    _check_trusted_event(checks, forged.get("event"), packet, profile_id, "X25519MLKEM768")
    event = forged.get("event")
    checks.require(
        isinstance(event, dict) and event.get("nginx_request_id") != "f" * 32,
        "trusted Nginx request identity overwrites the forged client request header",
    )

    missing_auth = _curl_verify_probe(runs, profile_id, body=body, with_auth=False)
    checks.equal(missing_auth.get("http_status"), 403, "real TLS gateway rejects a missing client credential")
    checks.require(
        isinstance(missing_auth.get("event"), dict) and missing_auth["event"].get("profile_id") == profile_id and missing_auth["event"].get("group") == "X25519MLKEM768",
        "missing-auth request still records its actual TLS profile and group",
    )
    connection = http.client.HTTPConnection("127.0.0.1", 20999, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/pqc/v1/bank/verify-packet",
            body=body,
            headers={"Content-Type": "application/json"},
        )
        direct = connection.getresponse()
        direct_status = direct.status
        direct_body = direct.read(4096)
    finally:
        connection.close()
    checks.equal(direct_status, 403, "direct private-bank listener rejects a request without trusted gateway credentials")
    try:
        direct_error = load_json(direct_body)
    except Exception:
        direct_error = {}
    checks.equal(direct_error.get("error_code"), "UNAUTHORIZED", "direct-listener rejection is explicitly UNAUTHORIZED")
    checks.equal(await Acceptance.filter(run_id=owned_run_id).count(), 0, "verify-only TLS probes and direct denial create no Acceptance row")

    client_headers, gateway_token_file = gateway.credential_files()
    client_material = runs._read_private(client_headers, gateway.RUNTIME, 2048)
    gateway_material = runs._read_private(gateway_token_file, gateway.RUNTIME, 2048).strip()
    client_token = client_material.split(b"Bearer ", 1)[-1].strip()
    raw_line = event.get("raw_line", "").encode("utf-8") if isinstance(event, dict) else b""
    checks.require(
        client_token not in raw_line and gateway_material not in raw_line,
        "trusted gateway access evidence contains neither client nor internal credential material",
    )


async def gate_g06(checks: Any) -> None:
    from tests.phase1.fixtures import current
    from tests.runs import gates as runs

    context = current()
    actor = context.actor
    capabilities = await runs._capabilities(checks, actor)
    aigis = runs._select_algorithm(checks, capabilities, "aigis-sig", "mode2-sm3")
    dataset = await runs._new_dataset(checks, actor, 1, 0x5090601)
    run = await runs._new_run(checks, actor, dataset, aigis, "tls-hybrid-v1", packet_size=1)
    await runs._run_worker_once(checks)
    await runs._wait_terminal(checks, actor, run["run_id"])
    result = await runs._run_result(checks, actor, run["run_id"])
    checks.equal(result.get("state"), "COMPLETED", "fresh Aigis P09 worker Run completes through actual C and TLS")
    checks.equal(result.get("counts", {}).get("accepted"), 1, "fresh Aigis P09 Run commits its one actual verified item")
    checks.equal(result.get("counts", {}).get("rejected"), 0, "fresh Aigis P09 Run has no fabricated rejection")
    checks.equal(result.get("config", {}).get("algorithm"), aigis, "RunResult retains the exact discovered Aigis triple")
    runs._assert_partition(checks, result)

    # Exercise production RegistryRunner and the real authenticated control
    # route in this process.  Only the in-memory declaration loader and
    # already-supported build-root constant are patched; no manifest file,
    # HTTP response, or executable is fabricated.
    from uuid import UUID

    from app.business.pqc.business import repository as business_repository
    from app.business.pqc.domain.models import RunMetadata
    from app.business.pqc.orchestration import service as orchestration_service
    from native.core import launcher
    from native.external import registry as native_registry
    from native.external.registry import RegistryRunner
    from tests.native.expansion import gates as expansion
    from tools.contracts.errors import ContractError

    old_build_root = launcher.BUILD_ROOT
    old_load_json = native_registry.load_json
    old_service_runner = orchestration_service.runner
    isolated: Path | None = None
    created_calls: list[object] = []
    old_create_run = business_repository.create_run
    try:
        expansion_checks = _ExpansionChecksAdapter(checks, "P09-G06")
        isolated = expansion.isolated_extension_build_root(expansion_checks, ("pqfin-kem-native",))
        aigis_declaration = launcher.REPO / "native/external/pqmagic-aigis-sig/registrations.json"
        declaration_bytes = aigis_declaration.read_bytes()

        def load_with_unbuilt_fixture(raw: bytes) -> Any:
            value = old_load_json(raw)
            if raw != declaration_bytes:
                return value
            if not isinstance(value, list):
                raise RuntimeError("registered Aigis declaration shape changed")
            base = next(item for item in value if item.get("kind") == "signature")
            return [*value, unbuilt_signature_manifest(base)]

        native_registry.load_json = load_with_unbuilt_fixture
        launcher.BUILD_ROOT = isolated
        unavailable_registry = RegistryRunner()
        matches = [
            (manifest, capability)
            for manifest in unavailable_registry.manifests
            for capability in unavailable_registry._capabilities
            if all(manifest.get(key) == capability.get(key) for key in ("algorithm_id", "parameter_set_id", "implementation_id")) and manifest.get("algorithm_id") == _FIXTURE_ALGORITHM
        ]
        checks.equal(len(matches), 1, "actual production RegistryRunner discovers exactly one new in-memory declaration")
        fixture_triple = {
            "algorithm_id": _FIXTURE_ALGORITHM,
            "parameter_set_id": _FIXTURE_PARAMETER,
            "implementation_id": _FIXTURE_IMPLEMENTATION,
        }
        if matches:
            manifest, capability = matches[0]
            checks.require(manifest.get("kind") == "signature" and manifest.get("entrypoint_id") == "p04-aigis-native-runner", "synthetic fixture retains the closed real Aigis signature entrypoint")
            checks.require(
                capability.get("declared") is True
                and capability.get("built") is False
                and capability.get("selftest_passed") is False
                and capability.get("available") is False
                and capability.get("reason_code") == "NATIVE_UNAVAILABLE",
                "unbuilt registry extension is declared but remains unavailable with the production reason",
            )
        try:
            unexpected_execution = unavailable_registry.execute(
                fixture_triple,
                "keygen",
                output_refs=["p09-fixture-public", "p09-fixture-private"],
            )
            unexpected_execution.close()
            checks.check(False, "actual RegistryRunner refuses execution of the unbuilt fixture")
        except ContractError as error:
            checks.equal(getattr(error, "code", None), "NATIVE_UNAVAILABLE", "actual RegistryRunner fails before any native task for the unbuilt fixture")

        async def counted_create_run(*args: Any, **kwargs: Any) -> Any:
            created_calls.append(object())
            return await old_create_run(*args, **kwargs)

        business_repository.create_run = counted_create_run
        orchestration_service.runner = lambda: unavailable_registry

        try:
            import httpx
        except ImportError:
            checks.require(False, "the frozen test runtime supplies HTTPX for the actual control ASGI route")
            return
        from redis.asyncio import Redis

        from app import fastapi_app
        from app.core.redis import close_redis
        from worker.pqc.entrypoint import app as production_app

        headers = {"Authorization": "Bearer " + actor.token, "Accept": "application/json"}
        transport = httpx.ASGITransport(app=production_app)
        missing = object()
        previous_redis = getattr(fastapi_app.state, "redis", missing)
        request_redis = Redis.from_url(context.settings.REDIS_URL, decode_responses=False)
        fastapi_app.state.redis = request_redis
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://p09-test") as client:
                capabilities_response = await client.get("/api/v1/business/pqc/v1/capabilities", headers=headers)
                checks.equal(capabilities_response.status_code, 200, "actual authenticated control ASGI route exposes registry capability data")
                capability_body = _control_body(capabilities_response)
                checks.equal(capability_body.get("code"), "0000", "capabilities request uses the ordinary production control envelope")
                data = capability_body.get("data") if isinstance(capability_body.get("data"), dict) else {}
                records = data.get("algorithms") if isinstance(data.get("algorithms"), list) else []
                exposed = [
                    item
                    for item in records
                    if isinstance(item, dict)
                    and isinstance(item.get("manifest"), dict)
                    and item["manifest"].get("algorithmId") == _FIXTURE_ALGORITHM
                    and item["manifest"].get("parameterSetId") == _FIXTURE_PARAMETER
                    and item["manifest"].get("implementationId") == _FIXTURE_IMPLEMENTATION
                ]
                checks.equal(len(exposed), 1, "production capability route enumerates the exact unavailable extension without a hardcoded UI list")
                if exposed:
                    exposed_capability = exposed[0].get("capability", {})
                    checks.require(
                        exposed_capability.get("available") is False and exposed_capability.get("reasonCode") == "NATIVE_UNAVAILABLE",
                        "HTTP capability response preserves the unavailable state and reason",
                    )

                before_rows = await RunMetadata.filter(owner_id=str(actor.user_id), dataset_id=UUID(dataset["dataset_id"])).count()
                response = await client.post(
                    "/api/v1/business/pqc/v1/runs",
                    headers=headers,
                    json={
                        "datasetId": dataset["dataset_id"],
                        "algorithm": {
                            "algorithmId": _FIXTURE_ALGORITHM,
                            "parameterSetId": _FIXTURE_PARAMETER,
                            "implementationId": _FIXTURE_IMPLEMENTATION,
                        },
                        "tlsProfileId": "tls-hybrid-v1",
                        "packetSize": 1,
                    },
                )
                rejected = _control_body(response)
                error_data = rejected.get("data") if isinstance(rejected.get("data"), dict) else {}
                checks.equal(rejected.get("code"), "4400", "unavailable extension is rejected by the normal control error envelope")
                checks.equal(error_data.get("errorCode"), "NATIVE_UNAVAILABLE", "actual create route returns the exact NATIVE_UNAVAILABLE preflight error")
                checks.equal(created_calls, [], "business.create_run is never reached after unavailable preflight")
                after_rows = await RunMetadata.filter(owner_id=str(actor.user_id), dataset_id=UUID(dataset["dataset_id"])).count()
                checks.equal(after_rows, before_rows, "unavailable preflight creates no Run row for the valid frozen Dataset")
        finally:
            if previous_redis is missing:
                delattr(fastapi_app.state, "redis")
            else:
                fastapi_app.state.redis = previous_redis
            await close_redis(request_redis)
    finally:
        business_repository.create_run = old_create_run
        orchestration_service.runner = old_service_runner
        native_registry.load_json = old_load_json
        launcher.BUILD_ROOT = old_build_root
        if isolated is not None and isolated.exists():
            cache_root = expansion.CACHE_ROOT
            if isolated.is_symlink() or isolated.resolve() != isolated or isolated.parent != cache_root or not isolated.name.startswith("p04-isolated-build-"):
                checks.check(False, "isolated extension build cleanup refuses an unexpected path")
            else:
                shutil.rmtree(isolated)


async def gate_g07(checks: Any) -> None:
    from tests.phase1.fixtures import current
    from tests.runs import gates as runs

    context = current()
    actor = context.actor
    capabilities = await runs._capabilities(checks, actor)
    algorithm = runs._select_algorithm(checks, capabilities, "ml-dsa", "65")
    checks.require(capabilities.get("demo_mode") is True, "the isolated P09 runtime enables the fixed invalid-signature case")

    # Fresh invalid-signature zero-acceptance case: one C-signed payload is
    # mutated by the existing fixed demonstration path, then refused by bank.
    rejected_dataset = await runs._new_dataset(checks, actor, 1, 0x5090701)
    rejected_run = await runs._new_run(
        checks,
        actor,
        rejected_dataset,
        algorithm,
        "tls-hybrid-v1",
        packet_size=1,
        fault_plan="first-amount-plus-one",
    )
    await runs._run_worker_once(checks)
    await runs._wait_terminal(checks, actor, rejected_run["run_id"])
    rejected_result = await runs._run_result(checks, actor, rejected_run["run_id"])
    checks.equal(rejected_result.get("counts", {}).get("accepted"), 0, "fresh invalid-signature P09 Run accepts no payment")
    checks.equal(rejected_result.get("counts", {}).get("rejected"), 1, "fresh invalid-signature P09 Run records one rejection")
    checks.require(
        len(rejected_result.get("items", [])) == 1 and rejected_result["items"][0].get("state") == "REJECTED" and rejected_result["items"][0].get("reason_code") == "SIGNATURE_INVALID",
        "fresh rejected Run is backed by the real bank/C verification result",
    )
    checks.require(
        len(rejected_result.get("attempts", [])) == 1 and rejected_result["attempts"][0].get("state") == "CONFIRMED" and rejected_result["attempts"][0].get("http_status") == 200,
        "fresh invalid-signature artifact-source case is a confirmed HTTP 200 item rejection",
    )

    # A separate ordinary accepted Run supplies exact, current public artifact
    # bytes and secret candidates for the download boundary checks.
    dataset = await runs._new_dataset(checks, actor, 1, 0x5090702)
    run = await runs._new_run(checks, actor, dataset, algorithm, "tls-hybrid-v1", packet_size=1)
    await runs._run_worker_once(checks)
    await runs._wait_terminal(checks, actor, run["run_id"])
    result = await runs._run_result(checks, actor, run["run_id"])
    checks.equal(result.get("state"), "COMPLETED", "fresh artifact source Run completes successfully through real execution")
    checks.equal(result.get("counts", {}).get("accepted"), 1, "fresh artifact source Run commits one accepted item")
    runs._assert_partition(checks, result)

    from app.business.pqc.orchestration import runtime_files
    from app.business.pqc.orchestration.artifacts import PUBLIC_ARTIFACT_IDS, PUBLIC_ARTIFACT_NAMES
    from profiles.tls import gateway

    listing = runs._active_data(actor.request("GET", f"/runs/{run['run_id']}/artifacts"))
    metadata = listing.get("artifacts")
    checks.require(
        isinstance(metadata, list) and {item.get("name") for item in metadata} == set(PUBLIC_ARTIFACT_NAMES),
        "authenticated artifact route exposes exactly the fixed public basename allowlist",
    )
    checks.require(
        isinstance(metadata, list) and len(metadata) == len(PUBLIC_ARTIFACT_IDS) and {item.get("artifact_id"): item.get("name") for item in metadata} == dict(PUBLIC_ARTIFACT_IDS),
        "listed artifact IDs resolve uniquely to the exact public names",
    )
    artifacts: dict[str, bytes] = {}
    if isinstance(metadata, list):
        for item in metadata:
            artifact_id = item.get("artifact_id")
            name = item.get("name")
            checks.require(name in PUBLIC_ARTIFACT_NAMES, "listed artifact name belongs to the frozen public allowlist")
            checks.require(PUBLIC_ARTIFACT_IDS.get(artifact_id) == name, "download resource ID resolves only to its fixed public basename")
            downloaded = runs._active_data(actor.request("GET", f"/runs/{run['run_id']}/artifacts/{artifact_id}"))
            checks.require(
                downloaded.get("run_id") == run["run_id"] and downloaded.get("artifact_id") == artifact_id and downloaded.get("name") == name,
                "artifact response binds its exact Run, public ID, and basename",
            )
            raw = decode_artifact(downloaded)
            checks.equal(hashlib.sha256(raw).hexdigest(), item.get("sha256"), "download bytes match the listing SHA-256")
            artifacts[name] = raw
    checks.equal(artifacts.get("result.json"), runtime_files.json_bytes(result), "public result artifact bytes exactly equal the committed authoritative RunResult")

    private_key = runs._read_run_private(run["run_id"], "secrets/private-key", 64 * 1024 * 1024)
    client_headers, gateway_token_file = gateway.credential_files()
    client_material = runs._read_private(client_headers, gateway.RUNTIME, 2048)
    gateway_material = runs._read_private(gateway_token_file, gateway.RUNTIME, 2048).strip()
    token_material = (
        actor.token.encode("ascii"),
        actor.foreign_token.encode("ascii"),
        client_material,
        client_material.split(b"Bearer ", 1)[-1].strip(),
        gateway_material,
    )
    checks.require(bool(private_key) and all(bool(secret) for secret in token_material), "secret scan uses actual nonempty private key, two actor JWTs and gateway credentials")
    for name, raw in artifacts.items():
        checks.require(
            private_key not in raw and all(secret not in raw for secret in token_material),
            f"public artifact {name} contains no Run private key, JWT, or gateway credential",
        )
        checks.require(b"Authorization:" not in raw and b"Bearer " not in raw, f"public artifact {name} contains no serialized authorization header")
    checks.require("private-key" not in {item.get("name") for item in (metadata or [])}, "private key is excluded from the public artifact list")
    from tests.runs import fixtures

    private_reply = actor.request("GET", f"/runs/{run['run_id']}/artifacts/private-key")
    private_code, private_error = fixtures.gate_error(private_reply)
    checks.require(
        private_reply.status < 500 and private_code not in (None, "0000") and private_error == "SCHEMA_INVALID", "direct private-key resource is rejected by the closed artifact-ID boundary"
    )
    checks.equal(private_reply.body.get("data", {}).get("field"), "artifact_id", "private resource rejection names the artifact-ID boundary")
    traversal_reply = actor.request("GET", f"/runs/{run['run_id']}/artifacts/..%2Fsecrets%2Fprivate-key")
    traversal_code, traversal_error = fixtures.gate_error(traversal_reply)
    checks.require(
        traversal_reply.status in (400, 404) or (traversal_reply.status < 500 and traversal_code not in (None, "0000") and traversal_error == "SCHEMA_INVALID"),
        "encoded traversal is rejected by routing or the closed artifact-ID boundary, without an unrelated server failure",
    )

    foreign_result = fixtures.control_request("GET", f"/runs/{run['run_id']}/result", actor.foreign_token)
    foreign_code, foreign_error = fixtures.gate_error(foreign_result)
    checks.require(foreign_code != "0000" and foreign_error == "RUN_NOT_FOUND", "a separate authenticated user cannot read the artifact source Run")
    checks.equal(_artifact_bypass_violations(), [], "production PQC code imports no test factory and the acceptance repository cannot mint verified instructions")
