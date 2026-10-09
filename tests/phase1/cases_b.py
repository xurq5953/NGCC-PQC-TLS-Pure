"""Fresh P09 lane-B cases for duplicate acceptance, native boundaries and leases."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from tests.phase1 import fixtures as shared
from tests.runs import fixtures
from tests.runs import gates as runs


class _NativeChecks:
    """Adapt selected existing P03 raw-C helpers into this fresh P09 gate."""

    def __init__(self, checks: runs.Checks) -> None:
        self.checks = checks

    def check(self, _gate: str, condition: Any, label: str) -> None:
        self.checks.check(condition, label)

    def require(self, _gate: str, condition: Any, label: str) -> None:
        self.checks.require(condition, label)


async def _require_lane_b_bank(checks: runs.Checks, bank_runtime: Any) -> None:
    status = bank_runtime.status()
    checks.require(status.get("status") == "running" and type(status.get("pid")) is int, "the owned isolated application process is running for P09 lane B")
    pid = status["pid"]
    identity = bank_runtime.identity(pid)
    checks.require(
        isinstance(identity, dict) and identity.get("uid") == os.getuid() and identity.get("pgid") == pid and identity.get("cwd") == str(bank_runtime.APPLICATION),
        "the P09 bank wrapper remains the exact owned private service process",
    )
    command = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    checks.require(b"tests.phase1.fixtures_b:app" in command, "the owned bank process runs the fixed P09 wrapper that delegates ordinary traffic to the P07 fixture")


def _marker(run_id: str, name: str, maximum: int = 65536) -> Any:
    from app.business.pqc.orchestration import runtime_files

    return fixtures._strict_json(runtime_files.read(runtime_files.run_directory(run_id) / name, maximum))


def _write_marker(run_id: str, name: str, value: dict[str, Any]) -> Path:
    from app.business.pqc.orchestration import runtime_files

    path = runtime_files.run_directory(run_id) / name
    runtime_files.write_once(path, runtime_files.json_bytes(value))
    info = path.stat(follow_symlinks=False)
    if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1):
        raise fixtures.GateSetupError("P09_MARKER_MODE")
    return path


async def _wait_marker(checks: runs.Checks, run_id: str, name: str, *, timeout_seconds: float = 60) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            value = _marker(run_id, name)
        except FileNotFoundError:
            value = None
        if value is not None:
            checks.require(isinstance(value, dict) and value.get("run_id") == run_id, "the exact Run-scoped P09 wrapper reached its fixed synchronization boundary")
            return value
        await asyncio.sleep(0.05)
    checks.require(False, f"the real bank request reached the bounded P09 marker {name}")
    raise runs.GateStop("required P09 wrapper marker was not observed")


def _acceptance_tuple(row: Any) -> tuple[Any, ...]:
    return (row.state, row.valid, row.reason_code, row.payload_digest, row.payment_snapshot)


async def gate_g03(checks: runs.Checks) -> None:
    """Use two live TLS POSTs for a duplicate race, then a distinct drop Run."""
    context = shared.current()
    actor, bank_runtime = context.actor, context.bank_runtime
    await _require_lane_b_bank(checks, bank_runtime)
    capabilities = await runs._capabilities(checks, actor)
    algorithm = runs._select_algorithm(checks, capabilities, "ml-dsa", "65")
    profile_id = "tls-classical-v1"

    # The worker's one genuine packet waits at the fixed bank-wrapper barrier.
    dataset = await runs._new_dataset(checks, actor, 1, 0x5090301)
    run = await runs._new_run(checks, actor, dataset, algorithm, profile_id, packet_size=1)
    concurrent_marker = {"run_id": run["run_id"], "policy": "concurrent-identical-v1"}
    _write_marker(run["run_id"], "gate-p09-concurrent.json", concurrent_marker)
    worker = await runs._start_worker()
    try:
        packet_path, packet = await runs._wait_packet_file(checks, actor, run["run_id"])
        arrival = await _wait_marker(checks, run["run_id"], "gate-p09-concurrent-arrival.json")
        checks.equal(arrival.get("arrivals"), 1, "the first actual worker TLS request is waiting before the production bank handler")
        checks.equal(arrival.get("packet_id"), packet["packet_id"], "the arrival marker names the exact persisted packet")
        checks.equal(arrival.get("request_id"), packet["request_id"], "the arrival marker names the exact persisted client request")
        checks.equal(
            arrival.get("body_sha256"), hashlib.sha256(runs._read_run_private(run["run_id"], packet_path.name)).hexdigest(), "the first barrier body hash matches the persisted C-signed packet bytes"
        )

        # This is the same signed packet file. The fixed OQS curl makes the
        # second real TLS request while the worker request remains at the gate.
        duplicate = await asyncio.to_thread(runs._run_fixed_packet, profile_id, packet_path)
        ready = await _wait_marker(checks, run["run_id"], "gate-p09-concurrent-ready.json")
        checks.equal(ready.get("arrivals"), 2, "both identical live requests reached the barrier before either production handler call")
        checks.equal(ready.get("body_sha256"), arrival.get("body_sha256"), "both simultaneous request bodies are byte-identical")
        checks.require(
            duplicate.get("exit_code") == 0 and duplicate.get("curl_http_code") == "200" and duplicate.get("http_status") == 200 and isinstance(duplicate.get("body"), dict),
            "the second fixed OQS TLS client receives the actual successful bank response",
        )
        duplicate_event = duplicate.get("event")
        checks.require(
            isinstance(duplicate_event, dict)
            and duplicate_event.get("run_id") == run["run_id"]
            and duplicate_event.get("packet_id") == packet["packet_id"]
            and duplicate_event.get("client_request_id") == packet["request_id"]
            and duplicate_event.get("status") == "200",
            "trusted gateway evidence correlates the live duplicate request to its actual packet identities",
        )

        await runs._wait_terminal(checks, actor, run["run_id"], timeout_seconds=120)
        await runs._wait_worker(checks, worker, timeout_seconds=120)
        result = await runs._run_result(checks, actor, run["run_id"])
        completed = await _wait_marker(checks, run["run_id"], "gate-p09-concurrent-complete.json")
        responses = completed.get("responses")
        checks.equal(completed.get("request_count"), 2, "the wrapper invoked the actual production acceptance handler exactly twice")
        checks.require(
            isinstance(responses, list) and len(responses) == 2 and all(item.get("status") == 200 for item in responses),
            "both concurrent production handler calls returned their real HTTP 200 outcomes",
        )
        if isinstance(responses, list) and len(responses) == 2:
            checks.equal(sorted(item.get("duplicate_count") for item in responses), [0, 1], "the bank returns one original acceptance and one confirmed duplicate")
            checks.equal([item.get("accepted_count") for item in responses], [1, 1], "each concurrent bank result refers to the same single accepted workload item")
        checks.equal(result.get("state"), "COMPLETED", "the actual worker converges after its race response")
        checks.equal(result.get("counts", {}).get("accepted"), 1, "two packet requests create only one accepted workload item")
        checks.equal(len(result.get("items", [])), 1, "the RunResult retains the one-item immutable workload partition")
        checks.require(
            len(result.get("attempts", [])) == 1 and result["attempts"][0].get("packet_id") == packet["packet_id"] and result["attempts"][0].get("request_id") == packet["request_id"],
            "only the worker's exact packet is journaled as a Run Attempt",
        )

        from app.business.pqc.domain.models import Acceptance

        original_record = dataset["items"][0]
        row = await Acceptance.get(run_id=UUID(run["run_id"]), payment_id=original_record["payment_id"])
        before = _acceptance_tuple(row)
        checks.equal(row.state, "ACCEPTED", "the exact payment has one durable accepted row after the race")
        checks.equal(await Acceptance.filter(run_id=UUID(run["run_id"]), payment_id=original_record["payment_id"]).count(), 1, "the race leaves a single persisted Acceptance identity")

        # End the completed, exactly-two-request race stimulus before a new
        # packet probes the real production conflict handler. Keep its complete
        # evidence marker for independent acceptance review.
        from app.business.pqc.orchestration import runtime_files

        stimulus = runtime_files.run_directory(run["run_id"]) / "gate-p09-concurrent.json"
        checks.equal(json.loads(runtime_files.read(stimulus, 4096)), concurrent_marker, "only this owned completed race stimulus is retired")
        stimulus.unlink()

        # Make a legal C signature over a changed payload, keeping the accepted
        # payment ID and frozen Run context. The bank must reject the conflict.
        from native.external.registry import RegistryRunner
        from tools.contracts.canonical_encoding import decode_payload, encode_payload

        packet_record = packet["records"][0]
        signed_context, old_payment = decode_payload(base64.b64decode(packet_record["payload_b64"], validate=True))
        changed_payment = dict(old_payment, amount_fen=old_payment["amount_fen"] + 1)
        changed_payload = encode_payload(signed_context, changed_payment)
        private_key = runs._read_run_private(run["run_id"], "secrets/private-key", 64 * 1024 * 1024)
        private_meta = runs._read_run_private(run["run_id"], "secrets/private-key.meta", 4096)
        with RegistryRunner().execute(
            algorithm,
            "sign_batch",
            key_ref="private-key",
            message_refs=["changed-payload"],
            output_refs=["changed-signature"],
            inputs={"private-key": private_key, "private-key.meta": private_meta, "changed-payload": changed_payload},
        ) as signed:
            changed_signature = signed.read("changed-signature")
        conflict_packet = json.loads(json.dumps(packet))
        conflict_packet["packet_id"] = str(uuid4())
        conflict_packet["request_id"] = str(uuid4())
        conflict_packet["records"][0]["payload_b64"] = base64.b64encode(changed_payload).decode("ascii")
        conflict_packet["records"][0]["signature_b64"] = base64.b64encode(changed_signature).decode("ascii")
        conflict_dir = runs._private_workdir("conflict-packet")
        conflict_path = conflict_dir / "request.json"
        from app.business.pqc.orchestration import runtime_files

        runs._write_private(conflict_path, runtime_files.json_bytes(conflict_packet))
        conflict = await asyncio.to_thread(runs._run_fixed_packet, profile_id, conflict_path)
        checks.require(
            conflict.get("exit_code") == 0 and conflict.get("curl_http_code") == "409" and conflict.get("http_status") == 409,
            "a distinct real TLS request with a valid changed C signature returns HTTP 409",
        )
        checks.require(isinstance(conflict.get("body"), dict) and conflict["body"].get("error_code") == "CONTENT_CONFLICT", "the bank identifies the changed accepted payment as CONTENT_CONFLICT")
        after = await Acceptance.get(run_id=UUID(run["run_id"]), payment_id=original_record["payment_id"])
        checks.equal(_acceptance_tuple(after), before, "validly re-signed conflicting content cannot overwrite the original Acceptance tuple")
        checks.equal(len((await runs._run_result(checks, actor, run["run_id"])).get("attempts", [])), 1, "the direct conflict probe cannot append a second worker Attempt")
        event = conflict.get("event")
        checks.require(
            isinstance(event, dict)
            and event.get("status") == "409"
            and event.get("profile_id") == profile_id
            and event.get("run_id") == run["run_id"]
            and event.get("packet_id") == conflict_packet["packet_id"]
            and event.get("client_request_id") == conflict_packet["request_id"],
            "the trusted gateway event correlates the real content-conflict request",
        )
        runs._assert_partition(checks, result)
    finally:
        if worker.process.returncode is None:
            await runs._wait_worker(checks, worker, timeout_seconds=120)
        if not checks.failures:
            expected_markers = {
                "gate-p09-concurrent.json": concurrent_marker,
                "gate-p09-concurrent-arrival.json": arrival,
                "gate-p09-concurrent-ready.json": ready,
                "gate-p09-concurrent-complete.json": completed,
            }
            for name, expected in expected_markers.items():
                path = runs._run_root(run["run_id"]) / name
                if path.exists():
                    actual = _marker(run["run_id"], name)
                    checks.equal(actual, expected, f"P09 marker {name} remains the exact observed Run-scoped result before cleanup")
                    path.unlink()
            state_path = runs._run_root(run["run_id"]) / "gate-p09-concurrent-state.json"
            if state_path.exists():
                state = _marker(run["run_id"], "gate-p09-concurrent-state.json")
                checks.require(
                    state.get("arrivals") == 2 and state.get("body_sha256") == arrival.get("body_sha256") and state.get("responses") == completed.get("responses"),
                    "shared barrier state records the exact two verified production responses",
                )
                state_path.unlink()
            lock_path = runs._run_root(run["run_id"]) / "gate-p09-lane-b.lock"
            if lock_path.exists():
                lock_info = lock_path.stat(follow_symlinks=False)
                checks.require(
                    stat.S_ISREG(lock_info.st_mode) and lock_info.st_uid == os.getuid() and stat.S_IMODE(lock_info.st_mode) == 0o600 and lock_info.st_nlink == 1,
                    "only the exact owner-only barrier lock file is removed after both handlers finish",
                )
                lock_path.unlink()

    # Response-loss is a separate fresh Run. The wrapper first awaits the real
    # bank route and a visible accepted row, then sends only a prefix of its
    # original response and closes the actual upstream connection.
    drop_dataset = await runs._new_dataset(checks, actor, 1, 0x5090302)
    drop_run = await runs._new_run(checks, actor, drop_dataset, algorithm, profile_id, packet_size=1)
    drop_marker = {"run_id": drop_run["run_id"], "policy": "commit-then-truncate-v1"}
    _write_marker(drop_run["run_id"], "gate-p09-drop-response.json", drop_marker)
    drop_worker = await runs._start_worker()
    try:
        _drop_path, drop_packet = await runs._wait_packet_file(checks, actor, drop_run["run_id"])
        receipt = await _wait_marker(checks, drop_run["run_id"], "gate-p09-drop-complete.json", timeout_seconds=75)
        checks.require(
            receipt.get("status") == 200 and receipt.get("request_count") == 1 and receipt.get("delivered_prefix_bytes", 0) < receipt.get("response_bytes", 0),
            "the fixture truncates the actual committed bank response after exactly one POST",
        )
        checks.equal(receipt.get("packet_id"), drop_packet["packet_id"], "the committed-and-truncated response belongs to the exact persisted packet")
        checks.equal(receipt.get("request_id"), drop_packet["request_id"], "the response-loss marker preserves the actual request identity")
        checks.equal(receipt.get("acceptance", {}).get("state"), "ACCEPTED", "the actual Acceptance row was committed before the response was truncated")
        checks.require(not (runs._run_root(drop_run["run_id"]) / "gate-p09-drop-repeated.json").exists(), "the actual worker made no second POST while resolving its uncertain response")

        # The frozen curl/gateway boundary is itself 120 seconds. Observe and
        # reap the real worker before polling its final state, as the existing
        # P07 transport-timeout acceptance does; an equal 120-second observer
        # deadline can expire before result publication and cleanup finish.
        checks.equal(drop_run["config"]["packet_timeout_s"], 120, "response loss keeps the frozen production packet timeout")
        await runs._wait_worker(checks, drop_worker, timeout_seconds=175)
        await runs._wait_terminal(checks, actor, drop_run["run_id"], timeout_seconds=20)
        checks.require(not (runs._run_root(drop_run["run_id"]) / "gate-p09-drop-repeated.json").exists(), "no later worker retry reached the response-loss wrapper before terminal completion")
        drop_result = await runs._run_result(checks, actor, drop_run["run_id"])
        observations = runs._run_observations(drop_run["run_id"])
        checks.equal(len(drop_result.get("attempts", [])), 1, "lost response produces exactly one production Attempt")
        checks.equal(len(observations), 1, "lost response produces exactly one persisted transport observation")
        if drop_result.get("attempts"):
            checks.equal(drop_result["attempts"][0].get("state"), "UNKNOWN", "possibly-sent response loss remains UNKNOWN")
            checks.equal(drop_result["attempts"][0].get("packet_id"), drop_packet["packet_id"], "UNKNOWN is attached to the exact sent packet")
        if observations:
            checks.equal((observations[0].get("transport") or {}).get("outcome"), "UNKNOWN", "the real OQS curl classifies the committed but truncated response as UNKNOWN")
        checks.equal(drop_result.get("counts", {}).get("accepted"), 1, "queryable durable Acceptance remains authoritative after transport uncertainty")
        checks.equal(drop_result.get("counts", {}).get("unknown"), 0, "durable accepted rows remain ACCEPTED even while their transport Attempt is UNKNOWN")
        checks.equal(drop_result.get("state"), "FAILED", "the incomplete committed response fails this Run without converting acceptance state")
        checks.equal(await runs._wait_accepted_count(drop_run["run_id"], 1, timeout_seconds=1), 1, "authenticated Run reconciliation sees the actual Acceptance after transport uncertainty")
        events = await runs._all_events(actor, drop_run["run_id"])
        checks.equal(sum(event.get("event_type") == "PACKET_SENT" for event in events), 1, "one real PACKET_SENT event proves the worker never resubmitted the uncertain packet")
        checks.equal(len(runs._packet_files(drop_run["run_id"])), 1, "the Run retains only its original packet file")
        runs._assert_partition(checks, drop_result)
    finally:
        if drop_worker.process.returncode is None:
            await runs._wait_worker(checks, drop_worker, timeout_seconds=120)
        path = runs._run_root(drop_run["run_id"]) / "gate-p09-drop-response.json"
        if path.exists() and not checks.failures:
            checks.equal(_marker(drop_run["run_id"], "gate-p09-drop-response.json"), drop_marker, "only the exact response-loss stimulus marker is removed")
            path.unlink()
        if not checks.failures:
            attempt_path = runs._run_root(drop_run["run_id"]) / "gate-p09-drop-attempt.json"
            if attempt_path.exists():
                checks.require(
                    _marker(drop_run["run_id"], "gate-p09-drop-attempt.json")
                    == {
                        "run_id": drop_run["run_id"],
                        "packet_id": drop_packet["packet_id"],
                        "request_id": drop_packet["request_id"],
                        "policy": "commit-then-truncate-v1",
                        "request_count": 1,
                    },
                    "one wrapper invocation is recorded for the exact real response-loss request",
                )
                attempt_path.unlink()
            completion = runs._run_root(drop_run["run_id"]) / "gate-p09-drop-complete.json"
            if completion.exists():
                actual = _marker(drop_run["run_id"], "gate-p09-drop-complete.json")
                checks.equal(actual, receipt, "only the exact observed response-loss receipt is removed after its assertions")
                completion.unlink()
            lock_path = runs._run_root(drop_run["run_id"]) / "gate-p09-lane-b.lock"
            if lock_path.exists():
                lock_info = lock_path.stat(follow_symlinks=False)
                checks.require(
                    stat.S_ISREG(lock_info.st_mode) and lock_info.st_uid == os.getuid() and stat.S_IMODE(lock_info.st_mode) == 0o600 and lock_info.st_nlink == 1,
                    "only the exact owner-only response-loss lock file is removed after the request",
                )
                lock_path.unlink()


def _raw_boundary(checks: runs.Checks, runner: Any, native: Any) -> None:
    """Run only fixed existing C parser/path/size/RNG cases, not P03 gates."""
    from native.core import launcher

    manifest = native.manifest_for(runner, "ecdsa")
    keys = native.new_keypair(runner, manifest, "p09-g04")
    golden = native.read_goldens()["ascii"]
    task = native.task_value(manifest, key_ref="private-key", message_refs=["message"], output_refs=["signature"])
    files = native.sign_inputs(keys, {"message": golden})
    adapter = _NativeChecks(checks)

    traversal = dict(task, message_refs=["../outside"])
    native.run_raw_in_workspace(adapter, manifest, traversal, files, expected_code=2, expected_error=None, expected_absent_refs=["signature"])

    runtime_root = Path(native.PARENT_RUNTIME_ROOT)
    runtime_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for label, argv_task in (("absolute task path", "/etc/passwd"),):
        with tempfile.TemporaryDirectory(prefix="p09-g04-path-", dir=runtime_root) as temporary:
            workspace = Path(temporary)
            os.chmod(workspace, 0o700)
            proc = subprocess.run(
                [str(launcher.BINARY), "--task", argv_task, "--out", str(workspace)],
                cwd=workspace,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
                check=False,
            )
            checks.check(proc.returncode == 2 and not (workspace / "result.json").exists(), f"fixed native C rejects {label} before result publication")

    with tempfile.TemporaryDirectory(prefix="p09-g04-size-", dir=runtime_root) as temporary:
        workspace = Path(temporary)
        os.chmod(workspace, 0o700)
        task_path = workspace / "task-invalid.json"
        descriptor = os.open(task_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(b" " * (1024 * 1024 + 1))
        proc = subprocess.run(
            [str(launcher.BINARY), "--task", str(task_path), "--out", str(workspace)],
            cwd=workspace,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        checks.check(proc.returncode == 2 and not (workspace / "result.json").exists(), "fixed native C rejects task JSON above 1 MiB without publishing a result")

    def make_symlink(workspace: Path) -> None:
        native.write_private(workspace / "key-source", keys["private"])
        os.symlink("key-source", workspace / "private-key")

    native.run_raw_in_workspace(
        adapter,
        manifest,
        task,
        {"private-key.meta": keys["private_meta"], "message": golden},
        special_setup=make_symlink,
        expected_absent_refs=["signature"],
    )

    def make_hardlink(workspace: Path) -> None:
        native.write_private(workspace / "key-source", keys["private"])
        os.link(workspace / "key-source", workspace / "private-key")

    native.run_raw_in_workspace(
        adapter,
        manifest,
        task,
        {"private-key.meta": keys["private_meta"], "message": golden},
        special_setup=make_hardlink,
        expected_absent_refs=["signature"],
    )

    def make_fifo(workspace: Path) -> None:
        os.mkfifo(workspace / "message", 0o600)

    native.run_raw_in_workspace(
        adapter,
        manifest,
        task,
        {"private-key": keys["private"], "private-key.meta": keys["private_meta"]},
        special_setup=make_fifo,
        expected_absent_refs=["signature"],
    )

    oversized = dict(task, message_refs=["message"])
    native.run_raw_in_workspace(
        adapter,
        manifest,
        oversized,
        {"private-key": keys["private"], "private-key.meta": keys["private_meta"], "message": b"x" * 4097},
        expected_code=2,
        expected_error="LIMIT_EXCEEDED",
        expected_absent_refs=["signature"],
    )

    fault_binary = Path(native.FAULT_BINARY)
    fixed_fault_binary = Path(launcher.BUILD_ROOT) / "pqfin-native-fault"
    checks.require(fault_binary.resolve(strict=True) == fixed_fault_binary.resolve(strict=True), "RNG fault injection uses only the exact provenance-bound pqfin-native-fault binary")
    checks.require(
        native.verify_build_provenance(adapter, "P03-G06", Path(launcher.BUILD_ROOT), ("pqfin-native", "pqfin-native-fault"), "OFF"),
        "the normal and fixed RNG-fault C binaries match current source provenance",
    )
    ml_manifest = native.manifest_for(runner, "ml-dsa")
    ml_keys = native.new_keypair(runner, ml_manifest, "p09-g04-rng")
    rng_task = native.task_value(
        ml_manifest,
        key_ref="private-key",
        message_refs=["first-message", "second-message"],
        output_refs=["first-signature", "second-signature"],
    )
    rng_files = native.sign_inputs(
        ml_keys,
        {
            "first-message": b"p09 fixed second-RNG-call failure one",
            "second-message": b"p09 fixed second-RNG-call failure two",
        },
    )
    rng_result = native.run_raw_in_workspace(
        adapter,
        ml_manifest,
        rng_task,
        rng_files,
        expected_code=4,
        expected_error="NATIVE_FAILURE",
        binary=fixed_fault_binary,
        env_overrides={"PQFIN_TEST_FAIL_RAND_AT": "2"},
        expected_absent_refs=["first-signature", "second-signature"],
        forbidden_bytes=[ml_keys["private"]],
    )
    checks.require(
        isinstance(rng_result, dict) and rng_result.get("error", {}).get("error_code") == "NATIVE_FAILURE",
        "the isolated second-RNG failure leaves no signature outputs and emits the fixed native failure contract",
    )


def _launcher_protocol_fixture(checks: runs.Checks, runner: Any, manifest: dict[str, Any]) -> None:
    """Patch only NativeRunner's child boundary; this is protocol-only coverage."""
    from types import SimpleNamespace

    from native.core import launcher
    from tools.contracts.errors import ContractError

    actual_subprocess = launcher.subprocess
    actual_wait = launcher.wait_process
    current_case = {"name": ""}

    class FixedChild:
        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            expected = str(runner.binary)
            checks.require(bool(argv) and argv[0] == expected, "protocol fixture accepts only the registered NativeRunner binary argv")
            checks.require(
                len(argv) == 5 and argv[1] == "--task" and argv[3] == "--out" and kwargs.get("cwd") is not None and Path(kwargs["cwd"]) == Path(argv[4]),
                "protocol fixture remains bound to the prepared task workspace",
            )
            workspace = Path(argv[4])
            task_path = Path(argv[2])
            checks.require(
                task_path.parent == workspace and task_path.name.startswith("task-") and task_path.name.endswith(".json"),
                "protocol fixture receives only NativeRunner's exact generated UUID task path",
            )
            from tools.contracts.canonical_encoding import load_json

            task = load_json(task_path.read_bytes())
            checks.require(
                isinstance(task, dict)
                and task.get("operation") == "keygen"
                and all(task.get(key) == manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id"))
                and task.get("output_refs") == ["p09-public", "p09-private"],
                "protocol-only child outcome is bound to the registered keygen task and fixed refs",
            )
            stdout = kwargs.get("stdout")
            stderr = kwargs.get("stderr")
            if stdout is None or stderr is None:
                raise AssertionError("fixed launcher fixture requires bounded captured output files")
            stdout.write(b'{"event_type":"STARTED"}' if current_case["name"] == "partial" else b'{"event_type":"STARTED"}\n')
            stderr.write(b"")
            if current_case["name"] == "partial":
                result_path = workspace / "result.json"
                result_path.write_bytes(b"{}")
                os.chmod(result_path, 0o600)
            self.args = argv
            self.returncode = None
            self.pid = -1

    launcher.subprocess = SimpleNamespace(Popen=FixedChild, DEVNULL=actual_subprocess.DEVNULL, TimeoutExpired=actual_subprocess.TimeoutExpired)

    def completed(process: Any, timeout: float, **_kwargs: Any) -> int:
        checks.equal(timeout, 120, "protocol fixture preserves the registered NativeRunner default timeout")
        process.returncode = 0
        return 0

    launcher.wait_process = completed
    try:
        for name in ("missing-result", "partial"):
            current_case["name"] = name
            try:
                runner.execute(
                    {key: manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")},
                    "keygen",
                    output_refs=["p09-public", "p09-private"],
                )
            except ContractError as error:
                checks.equal(error.code, "RESULT_INCOMPLETE", f"fixed {name} protocol outcome is rejected by NativeRunner without a successful Execution")
            else:
                checks.require(False, f"fixed {name} protocol outcome cannot be consumed as a successful Execution")
    finally:
        launcher.subprocess = actual_subprocess
        launcher.wait_process = actual_wait


async def _real_native_timeout(checks: runs.Checks, runner: Any) -> None:
    """Stop one identity-checked registered C keygen and keep the true 120 s deadline."""
    from native.core import launcher
    from tests.runs.sign_crash_worker import _read_child_task
    from tools.contracts.errors import ContractError

    manifest = next(item for item in runner.manifests if item.get("algorithm_id") == "ml-dsa" and item.get("parameter_set_id") == "65")
    triple = {key: manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    expected_outputs = ["p09-timeout-public", "p09-timeout-private"]
    captured: dict[str, Any] = {"phases": [], "stopped": False, "task": None, "identity": None, "workspace": None, "group_members": []}

    def observe(event: dict[str, Any]) -> None:
        captured["phases"].append(event)
        if event.get("phase") == "prepared":
            workspace = Path(event["workspace"])
            checks.require(
                event.get("kind") == "native" and workspace.parent == launcher.PRIVATE_ROOT and not workspace.is_symlink() and re.fullmatch(r"task-[0-9a-f]{32}", workspace.name) is not None,
                "prepared timeout invocation is inside the frozen private native root",
            )
            captured["workspace"] = str(workspace)
            captured["prepared_command_sha256"] = event.get("command_sha256")
            return
        if event.get("phase") != "started":
            return
        pid, pgid = event.get("pid"), event.get("pgid")
        checks.require(type(pid) is int and pid > 0 and pgid == pid, "started timeout child is its own exact process group")
        identity = fixtures.safe_proc_identity(pid)
        workspace_value = captured.get("workspace")
        checks.require(
            isinstance(identity, dict)
            and set(identity) == {"pid", "pgid", "start_time", "uid", "command_sha256"}
            and identity.get("pid") == pid
            and identity.get("pgid") == pgid
            and isinstance(identity.get("start_time"), str)
            and identity.get("uid") == os.getuid(),
            "started C child has a complete current PID/PGID/start-time/UID/argv identity",
        )
        if identity is None or not isinstance(workspace_value, str):
            raise runs.GateStop("native timeout identity not available")
        workspace = Path(workspace_value)
        proc = Path("/proc") / str(pid)
        executable = (proc / "exe").resolve(strict=True)
        cwd = (proc / "cwd").resolve(strict=True)
        checks.require(executable == runner.binary.resolve(strict=True), "timeout target executable is the exact provenance-bound baseline native binary")
        checks.require(cwd == workspace.resolve(strict=True), "timeout target cwd is its exact private task workspace")
        checks.require(identity.get("command_sha256") == captured.get("prepared_command_sha256"), "started argv digest matches the preceding prepared NativeRunner argv")
        child = {"workspace": {"kind": "native", "path": workspace_value}, "identity": identity}
        task = _read_child_task(child)
        checks.require(
            task.get("operation") == "keygen" and all(task.get(key) == value for key, value in triple.items()) and task.get("output_refs") == expected_outputs,
            "the UUID-named real native task is the exact registered keygen triple and output set",
        )
        task_file = workspace / f"task-{task['task_id']}.json"
        checks.require(task_file.name == f"task-{task.get('task_id')}.json", "the actual task file name is the exact UUID contained in its validated task schema")
        cmd = [str(runner.binary), "--task", str(task_file), "--out", str(workspace)]
        expected_sha = hashlib.sha256(b"\0".join(os.fsencode(value) for value in cmd) + b"\0").hexdigest()
        checks.require(captured.get("prepared_command_sha256") == expected_sha, "prepared command digest is recomputed from the exact registered binary and task references")

        # Revalidate all authority immediately before the one test stimulus.
        second_identity = fixtures.safe_proc_identity(pid)
        second_task = _read_child_task(child)
        group = runs._group_members(pgid)
        checks.require(
            second_identity == identity and second_task == task and len(group) == 1 and group[0] == identity,
            "PID identity, task UUID/content and sole-member process group are unchanged immediately before SIGSTOP",
        )
        if second_identity != identity or second_task != task or len(group) != 1 or group[0] != identity:
            raise runs.GateStop("native timeout target failed its last identity check")
        os.killpg(pgid, signal.SIGSTOP)
        deadline = time.monotonic() + 3
        stopped = False
        while time.monotonic() < deadline:
            if runs._proc_state(pid) in {"T", "t"}:
                stopped = True
                break
            time.sleep(0.01)
        checks.require(stopped and fixtures.safe_proc_identity(pid) == identity, "the only SIGSTOP target is the unchanged real C keygen process")
        captured["stopped"] = stopped
        captured["task"] = task
        captured["identity"] = identity
        captured["group_members"] = group

    failure = None
    try:
        runner.execute(triple, "keygen", output_refs=expected_outputs, timeout=120, process_observer=observe)
    except ContractError as error:
        failure = error.code
    checks.equal(failure, "NATIVE_TIMEOUT", "the unchanged 120-second real NativeRunner timeout maps to NATIVE_TIMEOUT")
    checks.require(captured.get("stopped") is True and captured.get("identity") is not None, "the fixed stop stimulus occurred only after complete real task/process verification")
    phases = [event.get("phase") for event in captured["phases"]]
    checks.require(
        "prepared" in phases and "started" in phases and "sigterm_sent" in phases and "sigkill_sent" in phases and "reaped" in phases,
        "the real timeout performs the unchanged TERM grace, exact KILL escalation and reap lifecycle",
    )
    identity = captured.get("identity")
    if isinstance(identity, dict):
        signal_events = [event for event in captured["phases"] if event.get("phase") in {"sigterm_sent", "sigkill_sent", "reaped"}]
        checks.require(
            all(event.get("pid") == identity["pid"] and event.get("pgid") == identity["pgid"] for event in signal_events),
            "every production timeout termination/reap callback names the exact recorded child group",
        )
        checks.require(fixtures.safe_proc_identity(identity["pid"]) is None, "timed-out real C PID is fully reaped before NativeRunner returns")
        checks.equal(runs._group_members(identity["pgid"]), [], "no process remains in the exact timed-out child group")
    workspace_value = captured.get("workspace")
    if isinstance(workspace_value, str):
        checks.require(not Path(workspace_value).exists(), "failed NativeRunner timeout consumes no partial result and removes only its reaped task workspace")


async def gate_g04(checks: runs.Checks) -> None:
    """Fresh registered C crash, parser/RNG/path boundaries and full timeout."""
    context = shared.current()
    await _require_lane_b_bank(checks, context.bank_runtime)
    _real_curl_body_boundaries(checks)
    actor = context.actor
    capabilities = await runs._capabilities(checks, actor)
    algorithm = runs._select_algorithm(checks, capabilities, "ml-dsa", "65")

    # Existing fixed observer intentionally targets one actual 1000-record
    # sign_batch child; no caller-selected executable or new production seam.
    dataset = await runs._new_dataset(checks, actor, 1000, 0x5090401)
    run = await runs._new_run(checks, actor, dataset, algorithm, "tls-classical-v1")
    marker_value = {"run_id": run["run_id"], "policy": "stop-first-sign-start-v1"}
    runs._enable_native_stop(checks, run["run_id"])
    worker = await runs._start_native_crash_worker(run["run_id"], actor.user_id)
    try:
        await runs._wait_state(checks, actor, run["run_id"], {"RUNNING"}, timeout_seconds=90)
        binary = runs._algorithm_run_binary(algorithm)
        lease, child = await runs._wait_for_child(checks, run["run_id"], executable=binary, kind="native", timeout_seconds=90)
        checks.require(
            lease.get("worker") == worker.identity and runs._lease_child_is_live(child, executable=binary), "the stopped native sign child belongs to the exact owned worker and registered binary"
        )
        checks.equal(runs._proc_state(child["identity"]["pid"]) in {"T", "t"}, True, "the existing fixed marker pauses the exact real sign child at its started boundary")
        from tests.runs.sign_crash_worker import _read_child_task

        task_before = _read_child_task(child)
        checks.require(
            task_before.get("operation") == "sign_batch" and len(task_before.get("message_refs", [])) == 1000 and len(task_before.get("output_refs", [])) == 1000,
            "the crash targets the fixture's one exact real 1000-message C sign task",
        )
        identity_before = fixtures.safe_proc_identity(child["identity"]["pid"])
        task_after = _read_child_task(child)
        checks.require(
            identity_before == child["identity"] and task_after == task_before and runs._lease_child_is_live(child, executable=binary),
            "full process identity and UUID-named task content remain unchanged immediately before SIGKILL",
        )
        runs._signal_exact_child_group(checks, child, signal.SIGKILL, executable=binary)
        await runs._wait_worker(checks, worker, timeout_seconds=90)
        await runs._wait_terminal(checks, actor, run["run_id"], timeout_seconds=30)
        result = await runs._run_result(checks, actor, run["run_id"])
        checks.equal(result.get("state"), "FAILED", "real registered C sign death fails the Run instead of publishing a complete result")
        checks.equal(result.get("counts", {}).get("not_sent"), 1000, "all workload rows remain NOT_SENT before any packet submission")
        checks.equal(result.get("attempts"), [], "native child crash creates no HTTP Attempt")
        checks.equal(len(runs._packet_files(run["run_id"])), 0, "native child crash creates no submitted packet file")
        runs._assert_partition(checks, result)
    finally:
        if worker.process.returncode is None:
            await runs._wait_worker(checks, worker, timeout_seconds=90)
        path = runs._run_root(run["run_id"]) / "gate-native-stop.json"
        if path.exists():
            checks.equal(_marker(run["run_id"], "gate-native-stop.json"), marker_value, "only the exact fixed native-crash marker is removed")
            path.unlink()

    from native.core import launcher
    from tests.native.core import gates as native

    native_runner = launcher.NativeRunner("baseline")
    _raw_boundary(checks, native_runner, native)
    _launcher_protocol_fixture(checks, native_runner, native.manifest_for(native_runner, "ecdsa"))
    await _real_native_timeout(checks, native_runner)


def _real_curl_body_boundaries(checks: runs.Checks) -> None:
    """Run the existing real OQS-curl probe in an isolated helper process."""
    helper = r"""
import json
import os
import re
import stat
from pathlib import Path

from tests.tls import gates
from tools.contracts.canonical_encoding import load_json

work_root = gates.RUNTIME / "gate-work"
owned = []

def run_probe(body):
    before = {path.name for path in work_root.iterdir()} if work_root.exists() else set()
    result = None
    try:
        result = gates._curl_probe("tls-classical-v1", with_auth=True, body=body, max_time="30")
    finally:
        after = {path.name for path in work_root.iterdir()}
        created = after - before
        if len(created) == 1:
            owned.append(work_root / next(iter(created)))
    event = result.get("event") if isinstance(result, dict) else None
    try:
        document = load_json(result.get("body", b"")) if isinstance(result, dict) else None
    except Exception:
        document = None
    return {
        "exit_code": result.get("exit_code") if isinstance(result, dict) else None,
        "status": result.get("http_status") if isinstance(result, dict) else None,
        "stats_status": (result.get("stats") or {}).get("http_code") if isinstance(result, dict) else None,
        "event_status": str(event.get("status")) if isinstance(event, dict) else None,
        "error_code": document.get("error_code") if isinstance(document, dict) else None,
    }

try:
    malformed = run_probe(b'{"schema_version":')
    oversized = run_probe(b" " * (16 * 1024 * 1024 + 1))
    print(json.dumps({"malformed": malformed, "oversized": oversized}, sort_keys=True))
finally:
    for directory in owned:
        if (directory.is_symlink() or directory.resolve(strict=True) != directory
                or directory.parent != work_root or re.fullmatch(r"[0-9a-f]{32}", directory.name) is None):
            raise RuntimeError("P09 curl helper directory escaped its exact generated work path")
        info = directory.stat(follow_symlinks=False)
        if not (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o700):
            raise RuntimeError("P09 curl helper directory lost its private identity")
        for path in directory.iterdir():
            child = path.stat(follow_symlinks=False)
            if not (stat.S_ISREG(child.st_mode) and child.st_uid == os.getuid()
                    and stat.S_IMODE(child.st_mode) == 0o600 and child.st_nlink == 1):
                raise RuntimeError("P09 curl helper output lost its private identity")
            path.unlink()
        directory.rmdir()
"""
    process = subprocess.run(
        [sys.executable, "-c", helper],
        cwd=runs.ROOT,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=75,
        check=False,
    )
    checks.require(process.returncode == 0, "the existing OQS-curl probe completes both real TLS request-body boundaries in isolation")
    try:
        summary = fixtures._strict_json(process.stdout)
    except Exception:
        summary = None
    checks.require(isinstance(summary, dict), "the isolated fixed curl helper returns only bounded status summaries")
    if not isinstance(summary, dict):
        return
    malformed = summary.get("malformed")
    oversized = summary.get("oversized")
    checks.require(
        isinstance(malformed, dict)
        and malformed.get("exit_code") == 0
        and malformed.get("status") == 422
        and malformed.get("stats_status") == "422"
        and malformed.get("event_status") == "422"
        and malformed.get("error_code") == "INVALID_JSON",
        "the real OQS curl receives trusted HTTP 422 INVALID_JSON for a truncated JSON request",
    )
    checks.require(
        isinstance(oversized, dict) and oversized.get("exit_code") == 0 and oversized.get("status") == 413 and oversized.get("stats_status") == "413" and oversized.get("event_status") == "413",
        "the real OQS curl receives trusted HTTP 413 for a request body above the frozen 16 MiB gateway bound",
    )


async def gate_g05(checks: runs.Checks) -> None:
    """A held live Run excludes contenders; cancellation closes only queued work."""
    context = shared.current()
    actor, bank_runtime = context.actor, context.bank_runtime
    await _require_lane_b_bank(checks, bank_runtime)
    capabilities = await runs._capabilities(checks, actor)
    algorithm = runs._select_algorithm(checks, capabilities, "ml-dsa", "65")

    # The reviewed P07 response-hold fixture accepts exactly 100 verified
    # items. Reuse its fixed stimulus; only the cancelled Run can be one item.
    first_dataset = await runs._new_dataset(checks, actor, 100, 0x5090501)
    first = await runs._new_run(checks, actor, first_dataset, algorithm, "tls-hybrid-v1", packet_size=100)
    await _live_owner_flock_refusal(checks, actor, first["run_id"])
    runs._enable_first_response_hold(checks, first["run_id"])
    worker = await runs._start_worker()
    held = None
    try:
        _packet_path, packet = await runs._wait_packet_file(checks, actor, first["run_id"])
        held = await runs._wait_first_response_held(checks, first["run_id"], packet, timeout_seconds=75)
        checks.equal((await runs._status(actor, first["run_id"])).get("state") in runs.ACTIVE, True, "the first Run remains active while its already-committed response is held")

        # Create the queued contender only after the first request is visibly
        # held. This makes first/second ordering independent of timestamp ties
        # and the Run-ID tiebreaker in claim_next().
        second_dataset = await runs._new_dataset(checks, actor, 1, 0x5090502)
        second = await runs._new_run(checks, actor, second_dataset, algorithm, "tls-classical-v1", packet_size=1)
        checks.equal((await runs._status(actor, second["run_id"])).get("state"), "QUEUED", "the second fresh Run remains queued behind the one live worker")

        contender = await runs._start_worker(capture=True)
        output = await runs._wait_worker(checks, contender, timeout_seconds=15, expect_code=1)
        refusal = fixtures._strict_json(output)
        checks.require(isinstance(refusal, dict) and refusal.get("error_code") == "INVALID_STATE_TRANSITION", "a second real worker is refused by the existing single-worker lease")
        checks.equal((await runs._status(actor, first["run_id"])).get("state") in runs.ACTIVE, True, "the contender cannot displace the current exact worker")
        checks.equal((await runs._status(actor, second["run_id"])).get("state"), "QUEUED", "the contender cannot claim the later Run")

        cancel = actor.request("POST", f"/runs/{second['run_id']}/cancel")
        checks.equal(cancel.status, 200, "the owner cancels only the still-queued second Run through the real control route")
        checks.equal(runs._active_data(cancel).get("state"), "QUEUED", "cancellation remains a durable request until the real worker closes that queued Run")
        cancel_event = await runs._wait_event(checks, actor, second["run_id"], "CANCEL_REQUESTED", timeout_seconds=10)
        checks.equal(cancel_event.get("event_type"), "CANCEL_REQUESTED", "the exact second Run records its cancellation event")
    finally:
        await runs._release_first_response(checks, first["run_id"], held, confirm=held is not None)
        if worker.process.returncode is None:
            await runs._wait_worker(checks, worker, timeout_seconds=180)

    await runs._wait_terminal(checks, actor, first["run_id"], timeout_seconds=30)
    if (await runs._status(actor, second["run_id"])).get("state") not in runs.TERMINAL:
        closer = await runs._start_worker()
        await runs._wait_worker(checks, closer, timeout_seconds=90)
    await runs._wait_terminal(checks, actor, second["run_id"], timeout_seconds=30)
    first_result = await runs._run_result(checks, actor, first["run_id"])
    second_result = await runs._run_result(checks, actor, second["run_id"])
    checks.equal(first_result.get("state"), "COMPLETED", "the first real Run completes once after response release")
    checks.equal(first_result.get("counts", {}).get("accepted"), 100, "the fixed held packet has its 100 actual accepted items")
    checks.equal(second_result.get("state"), "CANCELLED", "the queued cancelled Run is closed by the real worker")
    checks.equal(second_result.get("counts", {}).get("not_sent"), 1, "the cancelled queued Run's only item remains NOT_SENT")
    checks.equal(second_result.get("counts", {}).get("unknown"), 0, "queued cancellation invents no uncertain submitted item")
    checks.equal(second_result.get("attempts"), [], "queued cancellation creates no HTTP Attempt")
    checks.equal(runs._packet_files(second["run_id"]), [], "queued cancellation creates no packet file")
    second_events = await runs._all_events(actor, second["run_id"])
    checks.equal(sum(event.get("event_type") == "PACKET_SENT" for event in second_events), 0, "only the first Run reaches packet submission; the cancelled Run is never dispatched")
    runs._assert_partition(checks, first_result)
    runs._assert_partition(checks, second_result)
    runs._clear_released_response_markers(checks, first["run_id"])


async def _live_owner_flock_refusal(checks: runs.Checks, actor: Any, run_id: str) -> None:
    """Exercise recovery refusal with a real live owner record and free flock."""
    from app.business.pqc.orchestration import runtime_files
    from tools.contracts.errors import ContractError
    from worker.pqc.lease import SingleWorkerLease, identity

    before = await runs._status(actor, run_id)
    checks.equal(before.get("state"), "QUEUED", "the lease refusal probe begins with the exact fresh Run still queued")
    owner = SingleWorkerLease()
    expected: dict[str, Any] | None = None
    original: bytes | None = None
    try:
        owner.__enter__()
        owner.begin(run_id)
        expected = dict(owner.record)
        original = runtime_files.read(owner.active_path, 65536)
        checks.equal(fixtures._strict_json(original), expected, "the probe publishes the current process's authentic worker identity and exact queued Run ID")
        owner.__exit__(None, None, None)

        failure_code = None
        contender = SingleWorkerLease()
        try:
            contender.__enter__()
        except ContractError as error:
            failure_code = error.code
        finally:
            if contender.fd is not None:
                contender.__exit__(None, None, None)

        checks.equal(failure_code, "RECOVERY_REQUIRED", "a contender refuses recovery when the exact recorded owner process is still alive despite a free flock")
        checks.equal(identity(owner.pid), owner.owner, "the recorded owner PID/start-time/UID/command identity remains the same live process")
        checks.equal(runtime_files.read(owner.active_path, 65536), original, "refused recovery preserves the exact active-worker record byte-for-byte")
        after = await runs._status(actor, run_id)
        checks.equal(after.get("state"), "QUEUED", "refused recovery does not claim or rewrite the fresh queued Run")
    finally:
        if owner.fd is not None:
            owner.__exit__(None, None, None)
        if expected is not None and owner.active_path.exists():
            # Reacquire the real private flock, then use SingleWorkerLease.clear
            # with the exact record written above. A mismatch leaves it intact.
            clearer = SingleWorkerLease()
            lock_path = owner.active_path.parent / "worker.lock"
            descriptor = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(descriptor)
                checks.require(
                    stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
                    "cleanup reacquires only the owner-only global worker lock",
                )
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                clearer.fd = descriptor
                clearer.record = expected
                descriptor = -1
                checks.equal(runtime_files.read(owner.active_path, 65536), original, "cleanup still sees only the exact live-owner probe record")
                clearer.clear()
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
                if clearer.fd is not None:
                    clearer.__exit__(None, None, None)
