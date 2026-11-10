"""P03 integration acceptance gates; consumes only prebuilt native binaries."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import uuid

REPO_ROOT = Path(__file__).resolve().parents[3]
import sys

sys.path.insert(0, str(REPO_ROOT))

from native.core import launcher
from native.core.build import compile_sources
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate
from native.platform_support import IS_MACOS, cache_root, data_root

GATE_IDS = tuple(f"P03-G{i:02d}" for i in range(1, 7))
PARENT_RUNTIME_ROOT = data_root() / "native"
FAULT_BINARY = Path(
    os.environ.get(
        "PQFIN_FAULT_NATIVE_BINARY",
        str(cache_root() / "native/pqfin-native-fault"),
    )
)
SANITIZED_BINARY = Path(
    os.environ.get(
        "PQFIN_SANITIZED_NATIVE_BINARY",
        str(cache_root() / "native-asan/pqfin-native"),
    )
)
GOLDENS = {
    "ascii": REPO_ROOT / "contracts/v1/vectors/ascii/payload.bin",
    "chinese": REPO_ROOT / "contracts/v1/vectors/chinese/payload.bin",
}


class GateChecks:
    def __init__(self) -> None:
        self.counts = {gate: 0 for gate in GATE_IDS}
        self.failures: list[str] = []

    def check(self, gate: str, condition: bool, label: str) -> None:
        self.counts[gate] += 1
        if not condition:
            self.failures.append(f"{gate}: {label}")
            print(f"FAIL {gate}: {label}", file=sys.stderr)

    def require(self, gate: str, condition: bool, label: str) -> None:
        self.check(gate, condition, label)
        if not condition:
            raise AssertionError(label)

    def record_external_report(self, gate: str, report: dict, label: str) -> None:
        count = report.get("assertions")
        if type(count) is int and count > 0:
            self.counts[gate] += count
        else:
            self.check(gate, False, f"{label} reported no positive assertion count")
        skipped = report.get("skipped")
        self.check(gate, type(skipped) is int and skipped == 0,
                   f"{label} reported skipped={skipped}")
        if report.get("status") not in (None, "PASS"):
            self.check(gate, False, f"{label} reported status={report.get('status')}")
        print(f"REPORT {gate} {label}: {json.dumps(report, separators=(',', ':'))}")


def read_goldens() -> dict[str, bytes]:
    values = {name: path.read_bytes() for name, path in GOLDENS.items()}
    if any(not value for value in values.values()):
        raise AssertionError("P02 golden payloads must be nonempty")
    return values


def triple(manifest: dict) -> dict[str, str]:
    return {
        name: manifest[name]
        for name in ("algorithm_id", "parameter_set_id", "implementation_id")
    }


def manifest_for(runner: launcher.NativeRunner, algorithm: str) -> dict:
    return next(item for item in runner.manifests if item["algorithm_id"] == algorithm)


def new_keypair(runner: launcher.NativeRunner, manifest: dict, stem: str = "key") -> dict:
    execution = runner.execute(
        triple(manifest),
        "keygen",
        output_refs=[f"{stem}-public", f"{stem}-private"],
    )
    result = execution.result
    if result["status"] != "PROCESSED" or result["exit_code"] != 0:
        raise AssertionError(f"{manifest['registration_id']} keygen did not process")
    return {
        "public": execution.read(f"{stem}-public"),
        "private": execution.read(f"{stem}-private"),
        "public_meta": execution.read(f"{stem}-public.meta"),
        "private_meta": execution.read(f"{stem}-private.meta"),
    }


def sign_inputs(keypair: dict, messages: dict[str, bytes], key_ref: str = "private-key") -> dict[str, bytes]:
    values = {
        key_ref: keypair["private"],
        f"{key_ref}.meta": keypair["private_meta"],
    }
    values.update(messages)
    return values


def verify_inputs(
    keypair: dict,
    messages: dict[str, bytes],
    signatures: dict[str, bytes],
    key_ref: str = "public-key",
) -> dict[str, bytes]:
    values = {
        key_ref: keypair["public"],
        f"{key_ref}.meta": keypair["public_meta"],
    }
    values.update(messages)
    values.update(signatures)
    return values


def run_g01(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    goldens = read_goldens()
    for algorithm in ("ecdsa", "ml-dsa"):
        manifest = manifest_for(runner, algorithm)
        keys = new_keypair(runner, manifest, f"g01-{algorithm}")
        checks.require(
            "P03-G01",
            len(keys["public"]) > 0 and len(keys["private"]) > 0,
            f"{algorithm} generated independent nonempty public/private keys",
        )
        messages = {f"message-{name}": payload for name, payload in goldens.items()}
        outputs = [f"signature-{name}" for name in goldens]
        signed = runner.execute(
            triple(manifest),
            "sign_batch",
            key_ref="private-key",
            message_refs=list(messages),
            output_refs=outputs,
            inputs=sign_inputs(keys, messages),
        )
        checks.require(
            "P03-G01",
            signed.result["status"] == "PROCESSED"
            and signed.result["exit_code"] == 0
            and len(signed.result["items"]) == 2,
            f"{algorithm} signed both exact P02 golden payload references",
        )
        checks.require(
            "P03-G01",
            all(item["signature_actual_length"] > 0 for item in signed.result["items"]),
            f"{algorithm} reports actual nonzero signature lengths",
        )
        signatures = {ref: signed.read(ref) for ref in outputs}
        verify_refs = [f"verify-{name}" for name in goldens]
        verified = runner.execute(
            triple(manifest),
            "verify_batch",
            key_ref="public-key",
            message_refs=list(messages),
            signature_refs=verify_refs,
            inputs=verify_inputs(
                keys,
                messages,
                dict(zip(verify_refs, signatures.values(), strict=True)),
            ),
        )
        checks.require(
            "P03-G01",
            [item["valid"] for item in verified.result["items"]] == [True, True],
            f"{algorithm} verifies both P02 payloads using original bytes",
        )
        validate("crypto_result", signed.result, manifest=manifest)
        validate("crypto_result", verified.result, manifest=manifest)
        checks.check("P03-G01", True, f"{algorithm} crypto results pass P02 schema validation")


def run_g02(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    goldens = read_goldens()
    original = goldens["ascii"]
    for algorithm in ("ecdsa", "ml-dsa"):
        manifest = manifest_for(runner, algorithm)
        keys = new_keypair(runner, manifest, f"g02-{algorithm}")
        signature = runner.execute(
            triple(manifest),
            "sign_batch",
            key_ref="private-key",
            message_refs=["original-message"],
            output_refs=["original-signature"],
            inputs=sign_inputs(keys, {"original-message": original}),
        ).read("original-signature")
        second_keys = new_keypair(runner, manifest, f"g02-second-{algorithm}")
        altered = bytearray(original)
        altered[0] ^= 1
        cases = {
            "tampered-message": (keys, bytes(altered), signature),
            "wrong-public-key": (second_keys, original, signature),
            "empty-signature": (keys, original, b""),
            "truncated-signature": (keys, original, signature[:-1]),
        }
        for label, (verify_key, payload, signed_bytes) in cases.items():
            refs = {"message": payload, "signature": signed_bytes}
            result = runner.execute(
                triple(manifest),
                "verify_batch",
                key_ref="public-key",
                message_refs=["message"],
                signature_refs=["signature"],
                inputs=verify_inputs(verify_key, refs, {}),
            ).result
            checks.require(
                "P03-G02",
                result["status"] == "PROCESSED"
                and result["exit_code"] == 0
                and len(result["items"]) == 1
                and result["items"][0]["valid"] is False
                and result["items"][0]["reason_code"] == "SIGNATURE_INVALID",
                f"{algorithm} {label} is invalid data with process exit 0",
            )


def run_g03(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    goldens = read_goldens()
    for algorithm in ("ecdsa", "ml-dsa"):
        manifest = manifest_for(runner, algorithm)
        keys = new_keypair(runner, manifest, f"g03-{algorithm}")
        messages = {
            f"batch-message-{index:03d}": goldens["ascii"] if index % 2 == 0 else goldens["chinese"]
            for index in range(100)
        }
        output_refs = [f"batch-signature-{index:03d}" for index in range(100)]
        signed = runner.execute(
            triple(manifest),
            "sign_batch",
            key_ref="private-key",
            message_refs=list(messages),
            output_refs=output_refs,
            inputs=sign_inputs(keys, messages),
        )
        items = signed.result["items"]
        checks.require(
            "P03-G03",
            len(items) == 100 and signed.result["status"] == "PROCESSED",
            f"{algorithm} performs one real 100-message sign batch",
        )
        checks.require(
            "P03-G03",
            all(0 < item["signature_actual_length"] <= item["buffer_capacity"] for item in items),
            f"{algorithm} reports each actual length within its capacity",
        )
        signatures = {f"batch-verify-signature-{i:03d}": signed.read(ref) for i, ref in enumerate(output_refs)}
        verify_refs = list(signatures)
        verified = runner.execute(
            triple(manifest),
            "verify_batch",
            key_ref="public-key",
            message_refs=list(messages),
            signature_refs=verify_refs,
            inputs=verify_inputs(keys, messages, signatures),
        )
        checks.require(
            "P03-G03",
            len(verified.result["items"]) == 100
            and all(item["valid"] is True for item in verified.result["items"]),
            f"{algorithm} verifies all 100 corresponding original messages",
        )
        if algorithm == "ecdsa":
            lengths = {item["signature_actual_length"] for item in items}
            checks.require(
                "P03-G03",
                all(item["buffer_capacity"] == 72 for item in items)
                and len(lengths) >= 2
                and any(length < item["buffer_capacity"] for item in items for length in [item["signature_actual_length"]]),
                "ECDSA DER actual length varies across the 100 items and is not replaced by capacity",
            )


def task_value(
    manifest: dict,
    *,
    operation: str = "sign_batch",
    key_ref: str | None = "private-key",
    message_refs: list[str] | None = None,
    signature_refs: list[str] | None = None,
    output_refs: list[str] | None = None,
) -> dict:
    return {
        "schema_version": "1.0.0",
        "task_id": str(uuid.uuid4()),
        "operation": operation,
        **triple(manifest),
        "key_ref": key_ref,
        "message_refs": ["message"] if message_refs is None else message_refs,
        "signature_refs": [] if signature_refs is None else signature_refs,
        "ciphertext_ref": None,
        "output_refs": ["signature-out"] if output_refs is None else output_refs,
        "iterations": None,
    }


def write_private(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def run_assertion_report(
    checks: GateChecks,
    gate: str,
    binary: Path,
    args: list[str] | None = None,
) -> dict | None:
    if not binary.is_file() or binary.is_symlink():
        checks.check(gate, False, f"prebuilt test binary is missing or symlinked: {binary}")
        return None
    prefix = REPO_ROOT / ".runtime/crypto/install"
    child_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "OPENSSL_CONF": "/dev/null",
        "OPENSSL_MODULES": str(prefix / "lib/ossl-modules"),
        "LD_LIBRARY_PATH": str(prefix / "lib"),
        "ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1" if IS_MACOS else "detect_leaks=1:halt_on_error=1",
        "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
    }
    try:
        proc = subprocess.run(
            [str(binary), *(args or [])],
            cwd=REPO_ROOT,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
            check=False,
        )
    except Exception as error:
        checks.check(gate, False, f"{binary.name} did not complete: {type(error).__name__}: {error}")
        return None
    checks.check(gate, proc.returncode == 0,
                 f"{binary.name} exits zero: {proc.stderr.decode('utf-8', errors='replace')[:300]}")
    try:
        lines = [line for line in proc.stdout.decode("utf-8", errors="strict").splitlines() if line.strip()]
        report = json.loads(lines[-1])
    except (UnicodeDecodeError, IndexError, json.JSONDecodeError) as error:
        checks.check(gate, False, f"{binary.name} emitted no parseable assertion report: {error}")
        return None
    if not isinstance(report, dict):
        checks.check(gate, False, f"{binary.name} assertion report is not a JSON object")
        return None
    checks.record_external_report(gate, report, binary.name)
    diagnostics = proc.stderr.decode("utf-8", errors="replace")
    checks.check(gate, "AddressSanitizer" not in diagnostics and "runtime error:" not in diagnostics,
                 f"{binary.name} has no ASan/UBSan diagnostics")
    return report


def verify_build_provenance(
    checks: GateChecks,
    gate: str,
    build_root: Path,
    binary_names: tuple[str, ...],
    sanitize: str,
) -> bool:
    provenance_path = build_root / "build-provenance.json"
    try:
        provenance = json.loads(provenance_path.read_bytes())
    except (OSError, json.JSONDecodeError) as error:
        checks.check(gate, False, f"prebuilt provenance is unavailable or invalid: {error}")
        return False
    sources_match = provenance.get("sources") == compile_sources()
    checks.check(gate, sources_match, f"{build_root.name} provenance matches current native/test C sources")
    checks.check(gate, provenance.get("sanitize") == sanitize,
                 f"{build_root.name} provenance records sanitize={sanitize}")
    binaries = provenance.get("binaries", {})
    valid = sources_match and provenance.get("sanitize") == sanitize
    for name in binary_names:
        path = build_root / name
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            digest = None
        matched = digest is not None and binaries.get(name) == digest
        checks.check(gate, matched, f"{name} SHA-256 matches its build provenance")
        valid = valid and matched
    return valid


def run_raw_in_workspace(
    checks: GateChecks,
    manifest: dict,
    task: dict,
    files: dict[str, bytes],
    *,
    expected_code: int = 2,
    expected_error: str | None = "NATIVE_INPUT_INVALID",
    binary: Path | None = None,
    env_overrides: dict[str, str] | None = None,
    special_setup=None,
    expected_absent_refs: list[str] | None = None,
    forbidden_bytes: list[bytes] | None = None,
) -> dict | None:
    # Keep each raw directory only for the subprocess duration; the main routine
    # validates the result while its private directory remains alive.
    actual_binary = binary or launcher.BINARY
    runtime_root = PARENT_RUNTIME_ROOT
    runtime_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p03-accept-", dir=runtime_root) as temp:
        workspace = Path(temp)
        os.chmod(workspace, 0o700)
        for ref, payload in files.items():
            write_private(workspace / ref, payload)
        if special_setup is not None:
            special_setup(workspace)
        task_ref = f"task-{uuid.uuid4()}.json"
        write_private(workspace / task_ref, json.dumps(task, separators=(",", ":")).encode("ascii"))
        child_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"}
        if env_overrides:
            child_env.update(env_overrides)
        started = time.monotonic()
        proc = subprocess.run(
            [str(actual_binary), "--task", str(workspace / task_ref), "--out", str(workspace)],
            cwd=workspace,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )
        elapsed = time.monotonic() - started
        result_path = workspace / "result.json"
        value = json.loads(result_path.read_bytes()) if result_path.is_file() else None
        stdout_lines = proc.stdout.splitlines()
        events = []
        try:
            events = [json.loads(line) for line in stdout_lines]
            for event in events:
                validate("native_event", event)
        except (json.JSONDecodeError, ContractError):
            events = []
        checks.check("P03-G04" if expected_code != 4 else "P03-G06", proc.returncode == expected_code,
                     f"native process exits {expected_code}, got {proc.returncode}; stderr={proc.stderr.decode(errors='replace')[:300]}")
        if expected_error is None:
            checks.check("P03-G04" if expected_code != 4 else "P03-G06", value is None,
                         "invalid task is rejected before a result or partial output is published")
        else:
            checks.check("P03-G04" if expected_code != 4 else "P03-G06", value is not None,
                         "native operation error publishes a complete result atom")
            if value is not None:
                checks.check("P03-G04" if expected_code != 4 else "P03-G06",
                             value["status"] == "ERROR" and value["exit_code"] == expected_code
                             and value["error"]["error_code"] == expected_error,
                             f"error result exactly maps to {expected_error}/{expected_code}")
                try:
                    validate("crypto_result", value, task=task)
                    checks.check("P03-G04" if expected_code != 4 else "P03-G06", True,
                                 "error result passes P02 schema and task identity validation")
                except ContractError as error:
                    checks.check("P03-G04" if expected_code != 4 else "P03-G06", False,
                                 f"error result fails P02 validation: {error.code}")
                checks.check("P03-G04" if expected_code != 4 else "P03-G06",
                             [event.get("event_type") for event in events] == ["STARTED", "ERROR"]
                             and [event.get("seq") for event in events] == [0, 1]
                             and all(event.get("task_id") == task["task_id"] for event in events),
                             "native error event stream is complete and matches this task")
                info = result_path.stat()
                checks.check("P03-G04" if expected_code != 4 else "P03-G06",
                             stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                             and info.st_mode & 0o777 == 0o600 and info.st_nlink == 1,
                             "result atom is owner-only regular file with a single link")
        rendered = proc.stdout + proc.stderr + (result_path.read_bytes() if result_path.is_file() else b"")
        for secret in forbidden_bytes or []:
            checks.check("P03-G04" if expected_code != 4 else "P03-G06",
                         bool(secret) and secret not in rendered,
                         "private key bytes do not appear in native output or result")
        for ref in expected_absent_refs or []:
            checks.check("P03-G04" if expected_code != 4 else "P03-G06",
                         not (workspace / ref).exists() and not (workspace / ref).is_symlink(),
                         f"failed task leaves no partial output {ref}")
        checks.check("P03-G04" if expected_code != 4 else "P03-G06", elapsed < 5,
                     f"controlled file rejection returns promptly ({elapsed:.3f}s)")
        return value


def run_g04(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    manifest = manifest_for(runner, "ecdsa")
    keys = new_keypair(runner, manifest, "g04")
    goldens = read_goldens()
    valid_task = task_value(manifest)
    files = {
        "private-key": keys["private"],
        "private-key.meta": keys["private_meta"],
        "message": goldens["ascii"],
    }

    raw = json.dumps(valid_task, separators=(",", ":"))
    duplicate = raw[:-1] + ',"iterations":null}'
    task_ref_name = "task-invalid.json"
    runtime_root = PARENT_RUNTIME_ROOT
    runtime_root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def syntax_rejected(raw_task: bytes, label: str) -> None:
        with tempfile.TemporaryDirectory(prefix="p03-accept-", dir=runtime_root) as temp:
            workspace = Path(temp)
            os.chmod(workspace, 0o700)
            for ref, payload in files.items():
                write_private(workspace / ref, payload)
            write_private(workspace / task_ref_name, raw_task)
            proc = subprocess.run(
                [str(launcher.BINARY), "--task", str(workspace / task_ref_name), "--out", str(workspace)],
                cwd=workspace,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
                check=False,
            )
            checks.check("P03-G04", proc.returncode == 2, f"{label} JSON is rejected with native input exit 2")
            checks.check("P03-G04", not (workspace / "result.json").exists(),
                         f"{label} parser rejection publishes no partial result")

    syntax_rejected(duplicate.encode("ascii"), "duplicate field")
    extra = dict(valid_task, binary_path="/bin/sh")
    syntax_rejected(json.dumps(extra, separators=(",", ":")).encode("ascii"), "arbitrary executable field")
    unknown_op = dict(valid_task, operation="shell_exec")
    syntax_rejected(json.dumps(unknown_op, separators=(",", ":")).encode("ascii"), "unknown operation")
    escaped_path = dict(valid_task, message_refs=["../outside"])
    syntax_rejected(json.dumps(escaped_path, separators=(",", ":")).encode("ascii"), "path traversal reference")
    overlong_task = b" " * (1024 * 1024 + 1)
    syntax_rejected(overlong_task, "overlength task JSON")

    with tempfile.TemporaryDirectory(prefix="p03-path-", dir=runtime_root) as temp:
        workspace = Path(temp)
        os.chmod(workspace, 0o700)
        proc = subprocess.run(
            [str(launcher.BINARY), "--task", "/etc/passwd", "--out", str(workspace)],
            cwd=workspace,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OPENSSL_CONF": "/dev/null"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        checks.check("P03-G04", proc.returncode == 2 and not (workspace / "result.json").exists(),
                     "external absolute task path is rejected before reading or publishing")

    wrong_algorithm = dict(valid_task, algorithm_id="ml-dsa")
    run_raw_in_workspace(
        checks,
        manifest,
        wrong_algorithm,
        files,
        expected_code=3,
        expected_error="NATIVE_UNAVAILABLE",
    )

    wrong_triple = dict(valid_task, parameter_set_id="p384-sha384")
    run_raw_in_workspace(
        checks, manifest, wrong_triple, files,
        expected_code=3, expected_error="NATIVE_UNAVAILABLE",
    )

    bad_metadata = keys["private_meta"].replace(b"ecdsa", b"ml-dsa", 1)
    metadata_files = dict(files, **{"private-key.meta": bad_metadata})
    run_raw_in_workspace(checks, manifest, valid_task, metadata_files, expected_code=2,
                         expected_error="NATIVE_INPUT_INVALID")

    def make_symlink(workspace: Path) -> None:
        write_private(workspace / "key-source", keys["private"])
        os.symlink("key-source", workspace / "private-key")

    run_raw_in_workspace(checks, manifest, valid_task,
                         {"private-key.meta": keys["private_meta"], "message": goldens["ascii"]},
                         special_setup=make_symlink)

    def make_hardlink(workspace: Path) -> None:
        write_private(workspace / "key-source", keys["private"])
        os.link(workspace / "key-source", workspace / "private-key")

    run_raw_in_workspace(checks, manifest, valid_task,
                         {"private-key.meta": keys["private_meta"], "message": goldens["ascii"]},
                         special_setup=make_hardlink)

    def make_fifo(workspace: Path) -> None:
        os.mkfifo(workspace / "message", 0o600)

    run_raw_in_workspace(checks, manifest, valid_task,
                         {"private-key": keys["private"], "private-key.meta": keys["private_meta"]},
                         special_setup=make_fifo)

    oversized_payload_task = dict(valid_task, message_refs=["message"])
    run_raw_in_workspace(
        checks,
        manifest,
        oversized_payload_task,
        {
            "private-key": keys["private"],
            "private-key.meta": keys["private_meta"],
            "message": b"x" * 4097,
        },
        expected_code=2,
        expected_error="LIMIT_EXCEEDED",
    )

    private_key_max = manifest["length_bounds"]["private_key_max_bytes"]
    actual_plus_one_key = keys["private"] + b"x"
    checks.require(
        "P03-G04",
        len(keys["private"]) < len(actual_plus_one_key) <= private_key_max,
        "one-byte private-key mutation is malformed but still inside the registered size bound",
    )
    actual_plus_one_files = dict(files, **{"private-key": actual_plus_one_key})
    run_raw_in_workspace(
        checks,
        manifest,
        valid_task,
        actual_plus_one_files,
        expected_code=2,
        expected_error="NATIVE_INPUT_INVALID",
    )

    oversized_key_files = dict(files, **{"private-key": b"x" * (private_key_max + 1)})
    run_raw_in_workspace(
        checks,
        manifest,
        valid_task,
        oversized_key_files,
        expected_code=2,
        expected_error="LIMIT_EXCEEDED",
    )

    oversized_signature_task = task_value(
        manifest,
        operation="verify_batch",
        key_ref="public-key",
        message_refs=["message"],
        signature_refs=["signature"],
        output_refs=[],
    )
    run_raw_in_workspace(
        checks,
        manifest,
        oversized_signature_task,
        {
            "public-key": keys["public"],
            "public-key.meta": keys["public_meta"],
            "message": goldens["ascii"],
            "signature": b"x" * 73,
        },
        expected_code=2,
        expected_error="LIMIT_EXCEEDED",
    )


def run_g05(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    manifest = manifest_for(runner, "ecdsa")
    for algorithm in ("ecdsa", "ml-dsa"):
        capability = next(
            item for item in runner._capabilities if item["algorithm_id"] == algorithm
        )
        checks.require(
            "P03-G05",
            capability["available"] is True
            and capability["selftest_passed"] is True
            and capability["runtime_compatible"] is True
            and capability["actual_implementation"] == "auto"
            and capability["requested_implementation"] == "auto",
            f"{algorithm} is available only after real keygen/sign/verify selftest and reports auto dispatch",
        )
    keys = new_keypair(runner, manifest, "g05")
    signed = runner.execute(
        triple(manifest),
        "sign_batch",
        key_ref="private-key",
        message_refs=["timed-message"],
        output_refs=["timed-signature"],
        inputs=sign_inputs(keys, {"timed-message": read_goldens()["ascii"]}),
    )
    item = signed.result["items"][0]
    checks.require("P03-G05", type(item["sign_compute_ns"]) is int and item["sign_compute_ns"] > 0
                   and item["timing_reasons"]["sign_compute_ns"] is None,
                   "sign compute time is measured and has no not-measured reason")
    verified = runner.execute(
        triple(manifest),
        "verify_batch",
        key_ref="public-key",
        message_refs=["timed-message"],
        signature_refs=["timed-signature"],
        inputs=verify_inputs(keys, {"timed-message": read_goldens()["ascii"]},
                             {"timed-signature": signed.read("timed-signature")}),
    )
    verify_item = verified.result["items"][0]
    checks.require("P03-G05", type(verify_item["verify_compute_ns"]) is int
                   and verify_item["verify_compute_ns"] > 0
                   and verify_item["timing_reasons"]["verify_compute_ns"] is None,
                   "verify compute time is measured from a real successful EVP call")
    try:
        runner.execute(triple(manifest), "benchmark", requested_implementation="avx2")
        checks.check("P03-G05", False, "explicit AVX2 request must be denied")
    except ContractError as error:
        checks.check("P03-G05", error.code == "IMPLEMENTATION_UNVERIFIED",
                     "explicit AVX2 request is denied without fallback")
    synthetic = dict(manifest, required_cpu_features=["avx2"])
    missing_cpu = runner.capability(synthetic, requested="auto", cpu_features=[])
    try:
        validate("effective_capabilities", missing_cpu, manifest=synthetic)
        valid_missing = True
    except ContractError:
        valid_missing = False
    checks.check("P03-G05", valid_missing and missing_cpu["available"] is False
                 and missing_cpu["runtime_compatible"] is False
                 and missing_cpu["reason_code"] == "CPU_INCOMPATIBLE",
                 "simulated missing required CPU feature reports unavailable without executing AVX2")
    fixed_message = b"PQFIN-BENCHMARK-V1"
    for algorithm in ("ecdsa", "ml-dsa"):
        bench_manifest = manifest_for(runner, algorithm)
        benchmark = runner.execute(triple(bench_manifest), "benchmark", iterations=7)
        result = benchmark.result
        checks.require(
            "P03-G05",
            result["status"] == "PROCESSED" and result["exit_code"] == 0 and len(result["items"]) == 1,
            f"{algorithm} executes seven measured benchmark iterations after warmup",
        )
        measured = result["items"][0]
        checks.require(
            "P03-G05",
            measured["valid"] is None and measured["message_ref"] is None
            and measured["signature_ref"] is None
            and 0 < measured["signature_actual_length"] <= measured["buffer_capacity"],
            f"{algorithm} benchmark reports its internal measured fixture and actual signature length",
        )
        checks.require(
            "P03-G05",
            type(measured["sign_compute_ns"]) is int and measured["sign_compute_ns"] > 0
            and type(measured["verify_compute_ns"]) is int and measured["verify_compute_ns"] > 0
            and measured["timing_reasons"]["sign_compute_ns"] is None
            and measured["timing_reasons"]["verify_compute_ns"] is None,
            f"{algorithm} benchmark reports measured sign and verify compute times",
        )
        checks.check(
            "P03-G05",
            "warmup=3 measured_iterations=7" in benchmark.stderr
            and f"message_bytes={len(fixed_message)}" in benchmark.stderr,
            f"{algorithm} benchmark identifies its three warmups, seven measured calls and fixed fixture length",
        )


def run_sanitized_task(
    checks: GateChecks,
    task: dict,
    files: dict[str, bytes],
    manifest: dict,
    label: str,
) -> dict | None:
    gate = "P03-G06"
    if not SANITIZED_BINARY.is_file() or SANITIZED_BINARY.is_symlink():
        checks.check(gate, False, f"prebuilt ASan/UBSan native binary is missing or symlinked: {SANITIZED_BINARY}")
        return None
    runtime_root = PARENT_RUNTIME_ROOT
    runtime_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    prefix = REPO_ROOT / ".runtime/crypto/install"
    with tempfile.TemporaryDirectory(prefix="p03-asan-", dir=runtime_root) as temp:
        workspace = Path(temp)
        os.chmod(workspace, 0o700)
        for ref, payload in files.items():
            write_private(workspace / ref, payload)
        task_ref = f"task-{uuid.uuid4()}.json"
        write_private(workspace / task_ref, json.dumps(task, separators=(",", ":")).encode("ascii"))
        try:
            proc = subprocess.run(
                [str(SANITIZED_BINARY), "--task", str(workspace / task_ref), "--out", str(workspace)],
                cwd=workspace,
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "OPENSSL_CONF": "/dev/null",
                    "OPENSSL_MODULES": str(prefix / "lib/ossl-modules"),
                    "LD_LIBRARY_PATH": str(prefix / "lib"),
                    "ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1" if IS_MACOS else "detect_leaks=1:halt_on_error=1",
                    "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        except Exception as error:
            checks.check(gate, False, f"{label} failed to launch: {type(error).__name__}: {error}")
            return None
        diagnostic = proc.stderr.decode("utf-8", errors="replace")
        result_path = workspace / "result.json"
        checks.check(gate, proc.returncode == 0 and result_path.is_file(),
                     f"{label} completes successfully: {diagnostic[:300]}")
        checks.check(gate, "AddressSanitizer" not in diagnostic and "runtime error:" not in diagnostic,
                     f"{label} has no ASan/UBSan diagnostics")
        if not result_path.is_file():
            return None
        try:
            value = json.loads(result_path.read_bytes())
            validate("crypto_result", value, manifest=manifest, task=task)
            events = [json.loads(line) for line in proc.stdout.splitlines()]
            for event in events:
                validate("native_event", event)
        except (ContractError, json.JSONDecodeError, UnicodeDecodeError) as error:
            checks.check(gate, False, f"{label} result/event validation failed: {error}")
            return None
        checks.check(gate, value["status"] == "PROCESSED" and value["exit_code"] == 0
                     and proc.returncode == value["exit_code"], f"{label} result matches native process status")
        checks.check(
            gate,
            [event["event_type"] for event in events] == ["STARTED", "RESULT_WRITTEN"]
            and [event["seq"] for event in events] == [0, 1]
            and all(event["task_id"] == task["task_id"] for event in events),
            f"{label} publishes a complete event stream bound to this task",
        )
        artifacts = {}
        for ref in task["output_refs"]:
            path = workspace / ref
            artifacts[ref] = path.read_bytes() if path.is_file() else None
        return {"result": value, **artifacts}


def run_g06(checks: GateChecks, runner: launcher.NativeRunner) -> None:
    normal_build_root = Path(launcher.BUILD_ROOT)
    asan_build_root = normal_build_root.parent / "native-asan"
    verify_build_provenance(
        checks,
        "P03-G06",
        normal_build_root,
        ("pqfin-native", "pqfin-native-fault"),
        "OFF",
    )
    verify_build_provenance(
        checks,
        "P03-G06",
        asan_build_root,
        ("pqfin-native", "pqfin-parser-test", "pqfin-openssl-test", "pqfin-liboqs-test"),
        "ON",
    )
    manifest = manifest_for(runner, "ml-dsa")
    keys = new_keypair(runner, manifest, "g06")
    task = task_value(
        manifest,
        key_ref="private-key",
        message_refs=["first-message", "second-message"],
        output_refs=["first-signature", "second-signature"],
    )
    files = {
        "private-key": keys["private"],
        "private-key.meta": keys["private_meta"],
        "first-message": b"fault-injection-first",
        "second-message": b"fault-injection-second",
    }
    before = time.monotonic()
    value = run_raw_in_workspace(
        checks,
        manifest,
        task,
        files,
        expected_code=4,
        expected_error="NATIVE_FAILURE",
        binary=FAULT_BINARY,
        env_overrides={"PQFIN_TEST_FAIL_RAND_AT": "2"},
        expected_absent_refs=["first-signature", "second-signature"],
        forbidden_bytes=[keys["private"]],
    )
    checks.check("P03-G06", time.monotonic() - before < 15,
                 "native RNG failure is bounded and does not hang")
    if value is not None:
        checks.check("P03-G06", value["status"] == "ERROR" and value["error"]["error_code"] == "NATIVE_FAILURE",
                     "RNG failure maps to the exact native internal error result")

    sanitized_manifest = manifest
    golden = read_goldens()["ascii"]
    sign_task = task_value(
        sanitized_manifest,
        operation="sign_batch",
        key_ref="san-private-key",
        message_refs=["san-golden-message"],
        output_refs=["san-golden-signature"],
    )
    sign_files = {
        "san-private-key": keys["private"],
        "san-private-key.meta": keys["private_meta"],
        "san-golden-message": golden,
    }
    signed = run_sanitized_task(checks, sign_task, sign_files, sanitized_manifest, "ASan/UBSan ML-DSA golden sign")
    signature = signed.get("san-golden-signature") if signed else None
    checks.check("P03-G06", bool(signature), "sanitized native sign publishes an actual golden-payload signature")
    verify_task = task_value(
        sanitized_manifest,
        operation="verify_batch",
        key_ref="san-public-key",
        message_refs=["san-golden-message"],
        signature_refs=["san-golden-signature"],
        output_refs=[],
    )
    verified = run_sanitized_task(
        checks,
        verify_task,
        {
            "san-public-key": keys["public"],
            "san-public-key.meta": keys["public_meta"],
            "san-golden-message": golden,
            "san-golden-signature": signature or b"",
        },
        sanitized_manifest,
        "ASan/UBSan ML-DSA golden verify",
    )
    checks.check("P03-G06", verified is not None and len(verified["result"]["items"]) == 1
                 and verified["result"]["items"][0]["valid"] is True,
                 "sanitized native verify validates the exact original P02 payload")

    run_assertion_report(checks, "P03-G06", asan_build_root / "pqfin-parser-test")
    run_assertion_report(
        checks,
        "P03-G06",
        asan_build_root / "pqfin-openssl-test",
        [str(GOLDENS["ascii"]), str(GOLDENS["chinese"])],
    )
    run_assertion_report(checks, "P03-G06", asan_build_root / "pqfin-liboqs-test")


def run_case(gate: str, checks: GateChecks, runner: launcher.NativeRunner) -> None:
    functions = {
        "P03-G01": run_g01,
        "P03-G02": run_g02,
        "P03-G03": run_g03,
        "P03-G04": run_g04,
        "P03-G05": run_g05,
        "P03-G06": run_g06,
    }
    functions[gate](checks, runner)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=(*GATE_IDS, "all"), required=True)
    args = parser.parse_args()
    selected = GATE_IDS if args.case == "all" else (args.case,)
    checks = GateChecks()

    if not launcher.BINARY.is_file() or launcher.BINARY.is_symlink():
        for gate in selected:
            checks.check(gate, False, f"prebuilt native binary missing or symlinked: {launcher.BINARY}")
        print(json.dumps({"gate_id": args.case, "status": "FAIL", "assertions": sum(checks.counts.values()),
                          "counts": checks.counts, "skipped": 0, "failures": checks.failures}))
        return 1

    original_private_root = launcher.PRIVATE_ROOT
    if original_private_root != PARENT_RUNTIME_ROOT:
        checks.check(selected[0], False, "launcher private root drifted from frozen P01 path mapping")
        print(json.dumps({"gate_id": args.case, "status": "FAIL", "assertions": sum(checks.counts.values()),
                          "counts": checks.counts, "skipped": 0, "failures": checks.failures}))
        return 1
    run_root = original_private_root / f"acceptance-{uuid.uuid4().hex}"
    if run_root.exists() or run_root.is_symlink():
        checks.check(selected[0], False, "unique P03 acceptance workspace already exists")
        assertions = checks.counts[selected[0]] if len(selected) == 1 else sum(checks.counts.values())
        print(json.dumps({"gate_id": args.case, "status": "FAIL", "assertions": assertions,
                          "counts": checks.counts, "skipped": 0, "failures": checks.failures},
                         separators=(",", ":")))
        return 1
    os.mkdir(run_root, 0o700)
    launcher.PRIVATE_ROOT = run_root
    try:
        try:
            runner = launcher.NativeRunner()
        except Exception as error:
            for gate in selected:
                checks.check(gate, False, f"NativeRunner selftest/contract validation failed: {type(error).__name__}: {error}")
            runner = None
        if runner is not None:
            for gate in selected:
                try:
                    run_case(gate, checks, runner)
                except Exception as error:
                    checks.check(gate, False, f"uncaught gate error: {type(error).__name__}: {error}")
    finally:
        launcher.PRIVATE_ROOT = original_private_root
        if run_root.resolve() == run_root and run_root.parent == original_private_root:
            shutil.rmtree(run_root)

    zero = [gate for gate in selected if checks.counts[gate] == 0]
    for gate in zero:
        checks.check(gate, False, "gate executed zero assertions")
    status = "PASS" if not checks.failures else "FAIL"
    assertions = checks.counts[selected[0]] if len(selected) == 1 else sum(checks.counts.values())
    print(json.dumps({"gate_id": args.case, "status": status, "assertions": assertions,
                      "counts": checks.counts, "skipped": 0, "failures": checks.failures},
                     separators=(",", ":")))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
