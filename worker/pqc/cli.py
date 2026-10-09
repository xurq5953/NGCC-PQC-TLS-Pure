"""Authenticated command-line access to the fixed P07 control API."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from tools.contracts.boundary import normalize_control
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

ROOT = Path(__file__).resolve().parents[2]
CONTROL_ORIGIN = "http://127.0.0.1:20999/api/v1/business/pqc/v1"
MAX_TOKEN_BYTES = 8192
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CONTROL_TIMEOUT_SECONDS = 20
_JWT = re.compile(rb"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\n?")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_RUN_STATES = {
    "QUEUED",
    "PREFLIGHT",
    "PREPARING",
    "RUNNING",
    "FINALIZING",
    "COMPLETED",
    "COMPLETED_WITH_REJECTIONS",
    "FAILED",
    "CANCELLED",
    "RECOVERY_REQUIRED",
}
_COUNT_FIELDS = {"total", "accepted", "rejected", "not_sent", "unknown", "pending", "duplicate_attempts"}


def _error(code: str, message: str) -> ContractError:
    return ContractError(code, message)


def canonical_uuid(value: str, field: str) -> str:
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise _error("INVALID_ID", f"{field} must be a UUID") from exc
    if str(parsed) != value:
        raise _error("INVALID_ID", f"{field} must be a canonical lowercase UUID")
    return value


def build_create_payload(
    dataset_id: str,
    algorithm_id: str,
    parameter_set_id: str,
    implementation_id: str,
    tls_profile_id: str,
    packet_size: int = 100,
    fault_plan: str | None = None,
) -> dict[str, Any]:
    """Build only the frozen P07 create request; no path or command is accepted."""
    dataset_uuid = canonical_uuid(dataset_id, "dataset_id")
    algorithm = {
        "algorithm_id": algorithm_id,
        "parameter_set_id": parameter_set_id,
        "implementation_id": implementation_id,
    }
    validate("algorithm_selection", algorithm)
    if tls_profile_id not in {"tls-classical-v1", "tls-hybrid-v1"}:
        raise _error("SCHEMA_INVALID", "tls_profile_id is not a registered P02 profile")
    if type(packet_size) is not int or not 1 <= packet_size <= 100:
        raise _error("LIMIT_EXCEEDED", "packet_size must be an integer in 1..100")
    if fault_plan not in {None, "first-amount-plus-one"}:
        raise _error("UNAUTHORIZED", "only the fixed demonstration fault plan is supported")
    return {
        "datasetId": dataset_uuid,
        "algorithm": {
            "algorithmId": algorithm_id,
            "parameterSetId": parameter_set_id,
            "implementationId": implementation_id,
        },
        "tlsProfileId": tls_profile_id,
        "packetSize": packet_size,
        "faultPlan": fault_plan,
    }


def normalize_control_response(http_status: int, body: bytes) -> Any:
    """Parse a bounded JSON body and require the exact HTTP 200/code 0000 wrapper."""
    if type(http_status) is not int or http_status != 200:
        raise _error("CONTROL_API_ERROR", "control API requires HTTP 200")

    def unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON member")
            result[key] = value
        return result

    def reject_nonfinite(value: str) -> None:
        raise ValueError("non-finite JSON number")

    try:
        decoded = body.decode("utf-8", errors="strict")
        document = json.loads(decoded, object_pairs_hook=unique_members, parse_constant=reject_nonfinite)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise _error("CONTROL_API_ERROR", "control API response is not strict JSON") from exc
    return normalize_control(http_status, document)


def _read_small_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file():
            raise OSError("not a regular file")
        content = path.read_bytes()
        if len(content) > 65536:
            raise OSError("file exceeds bound")
        value = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _error("CONTROL_API_ERROR", "frozen local runtime binding is unavailable") from exc
    if not isinstance(value, dict):
        raise _error("CONTROL_API_ERROR", "frozen local runtime binding is invalid")
    return value


def runtime_data_root(repo_root: Path = ROOT) -> Path:
    """Read the frozen P01 binding and require the private Linux runtime root."""
    repo = repo_root.resolve()
    binding = _read_small_json(repo / ".plan/repo_binding.local.json")
    lock = _read_small_json(repo / ".plan/environment.lock.json")
    runtime_repo = binding.get("runtime_repo_root")
    root_value = binding.get("runtime_data_root")
    if (
        binding.get("runtime_kind") != "wsl"
        or binding.get("wsl_distro") != "Ubuntu-24.04"
        or runtime_repo != str(repo)
        or lock.get("runtime_repo_root") != runtime_repo
        or lock.get("runtime_data_root") != root_value
        or not isinstance(root_value, str)
        or not root_value.startswith("/")
        or root_value.startswith("/mnt/")
    ):
        raise _error("CONTROL_API_ERROR", "frozen Linux runtime binding does not match this repository")
    root = Path(root_value)
    try:
        info = root.lstat()
    except OSError as exc:
        raise _error("UNAUTHORIZED", "private Linux runtime root is unavailable") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or root.resolve() != root or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise _error("UNAUTHORIZED", "private Linux runtime root must be owned mode 0700")
    return root


def read_token_file(token_file: str | Path, *, private_root: Path) -> str:
    """Read a private JWT without following symlinks or exposing its value."""
    path = Path(token_file)
    root = private_root
    if not path.is_absolute() or any(part == ".." for part in path.parts):
        raise _error("UNAUTHORIZED", "token file must be an absolute path inside the private Linux root")
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise _error("UNAUTHORIZED", "token file must be inside the private Linux root") from exc
    if not relative.parts:
        raise _error("UNAUTHORIZED", "token file must name a file below the private Linux root")

    root_descriptor: int | None = None
    directory_descriptors: list[int] = []
    file_descriptor: int | None = None
    try:
        if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
            raise OSError("safe Linux open flags are unavailable")
        root_info = root.lstat()
        if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode) or root.resolve() != root or root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) != 0o700:
            raise OSError("private root permissions invalid")
        root_descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
        opened_root = os.fstat(root_descriptor)
        if (opened_root.st_dev, opened_root.st_ino) != (root_info.st_dev, root_info.st_ino):
            raise OSError("private root changed during open")
        parent_descriptor = root_descriptor
        for part in relative.parts[:-1]:
            directory_descriptor = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                dir_fd=parent_descriptor,
            )
            directory_descriptors.append(directory_descriptor)
            parent_descriptor = directory_descriptor
            info = os.fstat(directory_descriptor)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise OSError("token parent permissions invalid")
        file_descriptor = os.open(
            relative.parts[-1],
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=parent_descriptor,
        )
        opened = os.fstat(file_descriptor)
        if not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid() or opened.st_nlink != 1 or stat.S_IMODE(opened.st_mode) != 0o600 or opened.st_size > MAX_TOKEN_BYTES:
            raise OSError("token file permissions invalid")
        with os.fdopen(file_descriptor, "rb") as source:
            file_descriptor = None
            content = source.read(MAX_TOKEN_BYTES + 1)
        if len(content) > MAX_TOKEN_BYTES or not _JWT.fullmatch(content):
            raise OSError("token contents invalid")
        return content.rstrip(b"\n").decode("ascii")
    except (OSError, UnicodeError, ValueError) as exc:
        raise _error("UNAUTHORIZED", "token file must be an owned mode 0600 regular file with one link") from exc
    finally:
        if file_descriptor is not None:
            os.close(file_descriptor)
        for descriptor in reversed(directory_descriptors):
            os.close(descriptor)
        if root_descriptor is not None:
            os.close(root_descriptor)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_CONTROL_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


def _open_control(request: Request) -> Any:
    return _CONTROL_OPENER.open(request, timeout=CONTROL_TIMEOUT_SECONDS)


def control_request(method: str, route: str, token: str, body: dict[str, Any] | None = None) -> Any:
    """Send one bounded request to a fixed localhost path using stdlib urllib."""
    fixed_routes = {
        ("GET", "/capabilities"),
        ("POST", "/datasets/generate"),
        ("POST", "/runs"),
    }
    route_allowed = (method, route) in fixed_routes
    uuid_path = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    route_allowed = route_allowed or bool(method == "POST" and re.fullmatch(rf"/datasets/{uuid_path}/freeze", route))
    route_allowed = route_allowed or bool(method == "GET" and re.fullmatch(rf"/runs/{uuid_path}(?:/result)?", route))
    route_allowed = route_allowed or bool(method == "POST" and re.fullmatch(rf"/runs/{uuid_path}/cancel", route))
    if not route_allowed:
        raise _error("CONTROL_API_ERROR", "control route is invalid")
    payload = None if body is None else json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    request = Request(
        CONTROL_ORIGIN + route,
        data=payload,
        headers={"Accept": "application/json", "Authorization": "Bearer " + token, **({"Content-Type": "application/json"} if payload is not None else {})},
        method=method,
    )
    try:
        with _open_control(request) as response:
            status = response.status
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except (HTTPError, URLError, OSError, TimeoutError) as exc:
        raise _error("CONTROL_API_ERROR", "control API request failed") from exc
    if status != 200:
        raise _error("CONTROL_API_ERROR", "control API requires HTTP 200")
    if len(data) > MAX_RESPONSE_BYTES:
        raise _error("CONTROL_API_ERROR", "control API response exceeds its bound")
    return normalize_control_response(status, data)


def _validate_dataset(value: Any, expected_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _error("SCHEMA_INVALID", "Dataset response must be an object")
    validate("dataset", value)
    if expected_id is not None and value["dataset_id"] != expected_id:
        raise _error("RUN_CONTEXT_MISMATCH", "Dataset response differs from the requested Dataset")
    return value


def validate_run_summary(value: Any, expected_run_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _error("SCHEMA_INVALID", "Run status response must be an object")
    required = {"run_id", "dataset_id", "dataset_digest", "state", "config", "created_at", "updated_at", "counts"}
    if set(value) != required:
        raise _error("SCHEMA_INVALID", "Run status response has an invalid shape")
    run_id = canonical_uuid(value["run_id"], "run_id")
    if expected_run_id is not None and run_id != expected_run_id:
        raise _error("RUN_CONTEXT_MISMATCH", "Run status differs from the requested Run")
    validate("run_config", value["config"])
    if (
        value["config"]["run_id"] != run_id
        or value["config"]["dataset_id"] != value["dataset_id"]
        or value["config"]["dataset_digest"] != value["dataset_digest"]
        or not isinstance(value["state"], str)
        or value["state"] not in _RUN_STATES
    ):
        raise _error("RUN_CONTEXT_MISMATCH", "Run status differs from its validated P02 configuration")
    counts = value["counts"]
    if (
        not isinstance(counts, dict)
        or set(counts) != _COUNT_FIELDS
        or any(type(counts[field]) is not int or counts[field] < 0 for field in _COUNT_FIELDS)
        or sum(counts[field] for field in ("accepted", "rejected", "not_sent", "unknown", "pending")) != counts["total"]
    ):
        raise _error("RESULT_INCOMPLETE", "Run status counters do not form a complete partition")
    canonical_uuid(value["dataset_id"], "dataset_id")
    if not isinstance(value["dataset_digest"], str) or not _SHA256.fullmatch(value["dataset_digest"]):
        raise _error("SCHEMA_INVALID", "Run status Dataset identity is invalid")
    return value


def validate_run_result(value: Any, expected_run_id: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _error("SCHEMA_INVALID", "Run result response must be an object or null")
    validate("run_result", value)
    if value["run_id"] != expected_run_id:
        raise _error("RUN_CONTEXT_MISMATCH", "Run result differs from the requested Run")
    return value


def worker_argv(*, serve: bool = False) -> list[str]:
    """Return the only permitted worker invocation; user input never adds argv."""
    return [sys.executable, "-B", "-m", "worker.pqc.engine", "--serve" if serve else "--once"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pqc", description="Authenticated P07 run control")
    commands = parser.add_subparsers(dest="command", required=True)

    capabilities = commands.add_parser("capabilities", help="show registered algorithms and TLS profiles")
    capabilities.add_argument("--token-file", required=True, type=Path, help="absolute JWT file below the private Linux runtime root")

    generate = commands.add_parser("dataset-generate", help="generate a synthetic Dataset")
    generate.add_argument("--count", type=int, required=True)
    generate.add_argument("--seed", type=int, required=True)
    generate.add_argument("--token-file", required=True, type=Path)

    freeze = commands.add_parser("dataset-freeze", help="freeze an existing DRAFT Dataset")
    freeze.add_argument("dataset_id")
    freeze.add_argument("--token-file", required=True, type=Path)

    create = commands.add_parser("create", help="create and queue an authenticated Run")
    create.add_argument("--dataset-id", required=True)
    create.add_argument("--algorithm-id", required=True)
    create.add_argument("--parameter-set-id", required=True)
    create.add_argument("--implementation-id", required=True)
    create.add_argument("--tls-profile-id", required=True, choices=("tls-classical-v1", "tls-hybrid-v1"))
    create.add_argument("--packet-size", type=int, default=100)
    create.add_argument("--fault-plan", choices=("first-amount-plus-one",))
    create.add_argument("--token-file", required=True, type=Path)

    run = commands.add_parser("run", help="process the next queued Run in the fixed worker")
    run.add_argument("--serve", action="store_true", help="run the serial worker queue continuously")

    status = commands.add_parser("status", help="show an owned Run status")
    status.add_argument("run_id")
    status.add_argument("--token-file", required=True, type=Path)

    result = commands.add_parser("result", help="show an owned Run result")
    result.add_argument("run_id")
    result.add_argument("--token-file", required=True, type=Path)

    cancel = commands.add_parser("cancel", help="request cancellation of an owned Run")
    cancel.add_argument("run_id")
    cancel.add_argument("--token-file", required=True, type=Path)
    return parser


def _auth_token(args: argparse.Namespace) -> str:
    return read_token_file(args.token_file, private_root=runtime_data_root())


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")))


def execute(args: argparse.Namespace) -> int:
    if args.command == "run":
        return subprocess.run(worker_argv(serve=args.serve), cwd=ROOT, check=False).returncode

    token = _auth_token(args)
    if args.command == "capabilities":
        data = control_request("GET", "/capabilities", token)
        if not isinstance(data, dict) or set(data) != {"algorithms", "tls_profiles", "demo_mode"}:
            raise _error("SCHEMA_INVALID", "capabilities response has an invalid shape")
        if type(data["demo_mode"]) is not bool or not isinstance(data["algorithms"], list) or not isinstance(data["tls_profiles"], list):
            raise _error("SCHEMA_INVALID", "capabilities response has invalid members")
        for record in data["algorithms"]:
            if not isinstance(record, dict) or set(record) != {"manifest", "capability"}:
                raise _error("SCHEMA_INVALID", "algorithm capability record has an invalid shape")
            validate("algorithm_manifest", record["manifest"])
            validate("effective_capabilities", record["capability"])
        for profile in data["tls_profiles"]:
            validate("tls_profile", profile)
        _print_json(data)
        return 0

    if args.command == "dataset-generate":
        if not 1 <= args.count <= 1000 or not 0 <= args.seed <= 0xFFFFFFFF:
            raise _error("LIMIT_EXCEEDED", "count must be 1..1000 and seed must be an unsigned 32-bit integer")
        data = control_request("POST", "/datasets/generate", token, {"n": args.count, "seed": args.seed})
        _print_json(_validate_dataset(data))
        return 0

    if args.command == "dataset-freeze":
        dataset_id = canonical_uuid(args.dataset_id, "dataset_id")
        data = control_request("POST", f"/datasets/{dataset_id}/freeze", token)
        _print_json(_validate_dataset(data, dataset_id))
        return 0

    if args.command == "create":
        body = build_create_payload(
            args.dataset_id,
            args.algorithm_id,
            args.parameter_set_id,
            args.implementation_id,
            args.tls_profile_id,
            args.packet_size,
            args.fault_plan,
        )
        data = control_request("POST", "/runs", token, body)
        _print_json(validate_run_summary(data))
        return 0

    run_id = canonical_uuid(args.run_id, "run_id")
    if args.command == "status":
        data = control_request("GET", f"/runs/{run_id}", token)
        _print_json(validate_run_summary(data, run_id))
        return 0
    if args.command == "result":
        data = control_request("GET", f"/runs/{run_id}/result", token)
        _print_json(validate_run_result(data, run_id))
        return 0
    if args.command == "cancel":
        data = control_request("POST", f"/runs/{run_id}/cancel", token)
        _print_json(validate_run_summary(data, run_id))
        return 0
    raise _error("SCHEMA_INVALID", "unsupported CLI command")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return execute(args)
    except ContractError as exc:
        _print_json({"error_code": exc.code, "message": str(exc)})
        return 2
    except (OSError, URLError, TimeoutError):
        # Keep operating-system and transport details out of normal CLI output.
        _print_json({"error_code": "CONTROL_API_ERROR", "message": "command failed"})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
