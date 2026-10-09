"""Pure helper tests for the P07 CLI; these tests never open a network socket."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest

from tools.contracts.errors import ContractError
from worker.pqc import cli

DATASET_ID = "97dbbd02-f0c7-48e6-995f-4a3ad64dd416"
RUN_ID = "0f593b60-a18a-4df8-8988-42c5725f54b3"


def _private_root(path: Path) -> Path:
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def test_create_payload_has_only_fixed_contract_fields() -> None:
    body = cli.build_create_payload(
        DATASET_ID,
        "ml_dsa",
        "65",
        "liboqs-ml-dsa-65",
        "tls-hybrid-v1",
        100,
        "first-amount-plus-one",
    )
    assert set(body) == {"datasetId", "algorithm", "tlsProfileId", "packetSize", "faultPlan"}
    assert body["algorithm"] == {
        "algorithmId": "ml_dsa",
        "parameterSetId": "65",
        "implementationId": "liboqs-ml-dsa-65",
    }
    assert body["faultPlan"] == "first-amount-plus-one"


@pytest.mark.parametrize("packet_size", [0, 101, True, 1.5])
def test_create_payload_rejects_invalid_packet_size(packet_size: object) -> None:
    with pytest.raises(ContractError):
        cli.build_create_payload(DATASET_ID, "ml_dsa", "65", "impl", "tls-hybrid-v1", packet_size)  # type: ignore[arg-type]


def test_create_payload_rejects_noncanonical_id_profile_and_fault() -> None:
    with pytest.raises(ContractError):
        cli.build_create_payload(DATASET_ID.upper(), "ml_dsa", "65", "impl", "tls-hybrid-v1")
    with pytest.raises(ContractError):
        cli.build_create_payload(DATASET_ID, "ml_dsa", "65", "impl", "other-profile")
    with pytest.raises(ContractError):
        cli.build_create_payload(DATASET_ID, "ml_dsa", "65", "impl", "tls-hybrid-v1", fault_plan="arbitrary")


def test_control_wrapper_requires_http_200_code_and_unique_members() -> None:
    wrapper = b'{"code":"0000","msg":"ok","data":{"runId":"' + RUN_ID.encode() + b'"}}'
    assert cli.normalize_control_response(200, wrapper) == {"run_id": RUN_ID}
    with pytest.raises(ContractError):
        cli.normalize_control_response(201, wrapper)
    with pytest.raises(ContractError):
        cli.normalize_control_response(200, b'{"code":"4400","msg":"denied","data":null}')
    with pytest.raises(ContractError):
        cli.normalize_control_response(200, b'{"code":"0000","code":"4400","msg":"ok","data":null}')


def test_control_normalizer_rejects_camel_snake_alias_collision() -> None:
    payload = b'{"code":"0000","msg":"ok","data":{"runId":"a","run_id":"b"}}'
    with pytest.raises(ContractError):
        cli.normalize_control_response(200, payload)


def test_control_request_uses_fixed_host_and_rejects_free_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    response = BytesIO(b'{"code":"0000","msg":"ok","data":{"demoMode":false}}')
    response.status = 200  # type: ignore[attr-defined]
    captured = []

    def open_fixed(request):
        captured.append(request)
        return response

    monkeypatch.setattr(cli, "_open_control", open_fixed)
    assert cli.control_request("GET", "/capabilities", "never-print-this") == {"demo_mode": False}
    assert captured[0].full_url == f"{cli.CONTROL_ORIGIN}/capabilities"
    assert captured[0].get_method() == "GET"
    assert captured[0].get_header("Authorization") == "Bearer never-print-this"
    with pytest.raises(ContractError):
        cli.control_request("GET", "http://example.invalid/", "never-print-this")


def test_token_file_accepts_only_owned_private_file_below_root(tmp_path: Path) -> None:
    root = _private_root(tmp_path / "private")
    token = root / "cli.jwt"
    token.write_bytes(b"header.payload.signature")
    token.chmod(0o600)
    assert cli.read_token_file(token, private_root=root) == "header.payload.signature"


@pytest.mark.parametrize(
    "contents,mode",
    [(b"not-a-jwt", 0o600), (b"header.payload.signature", 0o644), (b"header.payload.signature\nextra", 0o600)],
)
def test_token_file_rejects_bad_content_or_permissions(tmp_path: Path, contents: bytes, mode: int) -> None:
    root = _private_root(tmp_path / "private")
    token = root / "cli.jwt"
    token.write_bytes(contents)
    token.chmod(mode)
    with pytest.raises(ContractError):
        cli.read_token_file(token, private_root=root)


def test_token_file_rejects_symlink_and_path_outside_root(tmp_path: Path) -> None:
    root = _private_root(tmp_path / "private")
    target = root / "target.jwt"
    target.write_bytes(b"header.payload.signature")
    target.chmod(0o600)
    link = root / "link.jwt"
    link.symlink_to(target)
    outside = _private_root(tmp_path / "outside") / "token.jwt"
    outside.write_bytes(b"header.payload.signature")
    outside.chmod(0o600)
    with pytest.raises(ContractError):
        cli.read_token_file(link, private_root=root)
    with pytest.raises(ContractError):
        cli.read_token_file(outside, private_root=root)


def test_token_file_rejects_multiple_hard_links(tmp_path: Path) -> None:
    root = _private_root(tmp_path / "private")
    token = root / "cli.jwt"
    token.write_bytes(b"header.payload.signature")
    token.chmod(0o600)
    (root / "second-name.jwt").hardlink_to(token)
    with pytest.raises(ContractError):
        cli.read_token_file(token, private_root=root)


def test_worker_argv_is_fixed_and_has_no_user_command() -> None:
    original = cli.sys.executable
    assert cli.worker_argv() == [original, "-B", "-m", "worker.pqc.engine", "--once"]
    assert cli.worker_argv(serve=True) == [original, "-B", "-m", "worker.pqc.engine", "--serve"]


def test_parser_rejects_actor_id_url_and_shell_options() -> None:
    parser = cli.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["status", RUN_ID, "--token-file", "/private/token", "--actor-id", "9"])
    with pytest.raises(SystemExit):
        parser.parse_args(["create", "--url", "http://example.invalid"])
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--", "sh", "-c", "id"])
