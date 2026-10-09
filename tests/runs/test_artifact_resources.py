"""Closed public Run artifact identifiers and exact-byte read routes."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.business.pqc.orchestration import artifacts, read_routes, runtime_files
from tests.runs import fixtures
from tools.contracts.errors import ContractError

RUN_ID = UUID("11111111-1111-4111-8111-111111111111")
PUBLIC_ARTIFACTS = {
    "config": "config.json",
    "result": "result.json",
    "experiment": "experiment.json",
    "context": "context.json",
    "keygen": "keygen.json",
    "sign": "sign.json",
    "observations": "observations.json",
}


def _body(response) -> dict:
    return json.loads(response.body.decode("utf-8"))


def _install_fake_artifact_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    payloads: dict[str, bytes],
    *,
    read_overrides: dict[str, list[bytes]] | None = None,
) -> list[str]:
    root = tmp_path / str(RUN_ID)
    root.mkdir()
    for name in payloads:
        (root / name).touch()

    read_names: list[str] = []
    read_counts: dict[str, int] = {}
    overrides = read_overrides or {}

    def fake_read(path: Path, maximum: int = 16 * 1024 * 1024) -> bytes:
        read_names.append(path.name)
        if path.name in overrides:
            index = read_counts.get(path.name, 0)
            read_counts[path.name] = index + 1
            versions = overrides[path.name]
            raw = versions[min(index, len(versions) - 1)]
        else:
            try:
                raw = payloads[path.name]
            except KeyError as exc:
                raise FileNotFoundError(path.name) from exc
        assert len(raw) <= maximum
        return raw

    monkeypatch.setattr(runtime_files, "run_directory", lambda run_id: root)
    monkeypatch.setattr(runtime_files, "read", fake_read)
    return read_names


def test_public_artifact_ids_are_an_immutable_closed_mapping() -> None:
    assert dict(artifacts.PUBLIC_ARTIFACT_IDS) == PUBLIC_ARTIFACTS
    assert artifacts.PUBLIC_ARTIFACT_NAMES == tuple(PUBLIC_ARTIFACTS.values())
    assert not any("secret" in value.lower() or "private" in value.lower() for value in artifacts.PUBLIC_ARTIFACT_IDS)
    assert not any("secret" in value.lower() or "private" in value.lower() for value in artifacts.PUBLIC_ARTIFACT_NAMES)

    with pytest.raises(TypeError):
        artifacts.PUBLIC_ARTIFACT_IDS["private-key"] = "secrets/private-key"


@pytest.mark.parametrize(
    "artifact_id",
    [
        "config.json",
        "result.json",
        "CONFIG",
        "unknown",
        "%63onfig",
        "..%2Fsecrets%2Fprivate-key",
        "../secrets/private-key",
        "/etc/passwd",
        r"C:\secrets\private-key",
        None,
        7,
        True,
        ["config"],
        {"id": "config"},
        type("ArtifactIdSubclass", (str,), {})("config"),
    ],
    ids=[
        "config-basename",
        "result-basename",
        "uppercase",
        "unknown",
        "percent-encoded",
        "encoded-traversal",
        "traversal",
        "absolute-posix",
        "absolute-windows",
        "none",
        "integer",
        "boolean",
        "list",
        "object",
        "str-subclass",
    ],
)
def test_public_artifact_name_rejects_everything_outside_the_exact_ids(artifact_id) -> None:
    with pytest.raises(ContractError) as captured:
        artifacts.public_artifact_name(artifact_id)

    assert captured.value.code == "SCHEMA_INVALID"
    assert captured.value.field == "artifact_id"


@pytest.mark.parametrize(
    "name",
    [
        "config",
        "config.json.bak",
        "../secrets/private-key",
        "..%2Fsecrets%2Fprivate-key",
        "/tmp/result.json",
        None,
        1,
    ],
    ids=["id-not-basename", "backup-suffix", "traversal", "encoded-traversal", "absolute", "none", "integer"],
)
def test_artifact_byte_reader_rejects_names_before_opening_a_run_directory(monkeypatch, name) -> None:
    def unexpected_directory(*args, **kwargs):
        raise AssertionError("untrusted artifact names must be rejected before path resolution")

    monkeypatch.setattr(runtime_files, "run_directory", unexpected_directory)

    with pytest.raises(ContractError) as captured:
        artifacts.read_public_artifact_bytes(str(RUN_ID), name)

    assert captured.value.code == "SCHEMA_INVALID"


@pytest.mark.parametrize("artifact_id", tuple(PUBLIC_ARTIFACTS))
def test_fixture_route_allows_each_exact_public_resource(artifact_id: str) -> None:
    route = f"/runs/{RUN_ID}/artifacts/{artifact_id}"

    assert fixtures._allowed_control_route("GET", route)


@pytest.mark.parametrize(
    "artifact_id",
    ["private-key", "..%2Fsecrets%2Fprivate-key"],
    ids=["private-key-probe", "encoded-traversal-probe"],
)
def test_fixture_route_keeps_the_two_fixed_negative_probes_on_http(artifact_id: str) -> None:
    route = f"/runs/{RUN_ID}/artifacts/{artifact_id}"

    assert fixtures._allowed_control_route("GET", route)


@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("POST", f"/runs/{RUN_ID}/artifacts/config"),
        ("GET", f"/runs/{RUN_ID}/artifacts/config.json"),
        ("GET", f"/runs/{RUN_ID}/artifacts/CONFIG"),
        ("GET", f"/runs/{RUN_ID}/artifacts/unknown"),
        ("GET", f"/runs/{RUN_ID}/artifacts/%63onfig"),
        ("GET", f"/runs/{RUN_ID}/artifacts/../secrets/private-key"),
        ("GET", f"/runs/{RUN_ID}/artifacts/..%2fsecrets%2fprivate-key"),
        ("GET", f"/runs/{RUN_ID}/artifacts/config%2F..%2Fsecrets%2Fprivate-key"),
        ("GET", f"/runs/{RUN_ID}/artifacts/config?download=1"),
        ("GET", "/runs/not-a-uuid/artifacts/config"),
    ],
    ids=[
        "wrong-method",
        "basename",
        "uppercase",
        "unknown",
        "encoded-token",
        "raw-traversal",
        "lowercase-encoded-traversal",
        "nested-encoded-traversal",
        "query-string",
        "invalid-run-id",
    ],
)
def test_fixture_route_rejects_arbitrary_artifact_paths(method: str, route: str) -> None:
    assert not fixtures._allowed_control_route(method, route)


@pytest.mark.asyncio
async def test_artifact_listing_binds_resource_id_name_size_and_digest(monkeypatch, tmp_path: Path) -> None:
    result = {"run_id": str(RUN_ID), "state": "COMPLETED"}
    payloads = {name: (runtime_files.json_bytes(result) if artifact_id == "result" else f'{{"id":"{artifact_id}"}}'.encode("ascii")) for artifact_id, name in PUBLIC_ARTIFACTS.items()}
    # This fixture marker is intentionally outside the public names and is never
    # returned or read by the production allowlist.
    payloads["private-key"] = b"fixture-only non-secret marker"
    read_names = _install_fake_artifact_files(monkeypatch, tmp_path, payloads)

    async def owned_run(actor, run_id):
        assert str(run_id) == str(RUN_ID)
        return {"run_id": str(RUN_ID)}

    async def committed_result(actor, run_id):
        assert str(run_id) == str(RUN_ID)
        return result

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", committed_result)

    response = await read_routes.run_artifacts(RUN_ID, user=SimpleNamespace(id=42))
    envelope = _body(response)

    assert envelope["code"] == "0000"
    assert envelope["data"]["runId"] == str(RUN_ID)
    metadata = envelope["data"]["artifacts"]
    assert [item["artifactId"] for item in metadata] == list(PUBLIC_ARTIFACTS)
    for item in metadata:
        artifact_id = item["artifactId"]
        name = PUBLIC_ARTIFACTS[artifact_id]
        raw = payloads[name]
        assert item == {
            "artifactId": artifact_id,
            "name": name,
            "sizeBytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    assert set(read_names) == set(PUBLIC_ARTIFACTS.values())
    assert len(read_names) == len(PUBLIC_ARTIFACTS)
    assert read_names.count("result.json") == 1
    assert "private-key" not in read_names


@pytest.mark.asyncio
async def test_uncommitted_result_is_omitted_and_never_read_by_production_listing(monkeypatch, tmp_path: Path) -> None:
    payloads = {name: f'{{"id":"{artifact_id}"}}'.encode("ascii") for artifact_id, name in PUBLIC_ARTIFACTS.items()}
    payloads["private-key"] = b"fixture-only non-secret marker"
    read_names = _install_fake_artifact_files(monkeypatch, tmp_path, payloads)

    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def no_committed_result(actor, run_id):
        return None

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", no_committed_result)

    def unexpected_result_read(*args, **kwargs):
        raise AssertionError("an uncommitted result must not be checked as a downloadable artifact")

    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", unexpected_result_read)

    response = await read_routes.run_artifacts(RUN_ID, user=SimpleNamespace(id=42))
    envelope = _body(response)

    assert envelope["code"] == "0000"
    expected_ids = [artifact_id for artifact_id in PUBLIC_ARTIFACTS if artifact_id != "result"]
    assert [item["artifactId"] for item in envelope["data"]["artifacts"]] == expected_ids
    assert "result.json" not in read_names
    assert read_names == [name for artifact_id, name in PUBLIC_ARTIFACTS.items() if artifact_id != "result"]


@pytest.mark.asyncio
async def test_listing_result_metadata_uses_the_bytes_checked_before_the_file_changes(monkeypatch, tmp_path: Path) -> None:
    result = {"run_id": str(RUN_ID), "state": "COMPLETED"}
    committed_bytes = runtime_files.json_bytes(result)
    changed_bytes = b'{"run_id":"changed-after-authority-check"}'
    payloads = {name: (committed_bytes if artifact_id == "result" else f'{{"id":"{artifact_id}"}}'.encode("ascii")) for artifact_id, name in PUBLIC_ARTIFACTS.items()}
    read_names = _install_fake_artifact_files(
        monkeypatch,
        tmp_path,
        payloads,
        read_overrides={"result.json": [committed_bytes, changed_bytes]},
    )

    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def committed_result(actor, run_id):
        return result

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", committed_result)

    response = await read_routes.run_artifacts(RUN_ID, user=SimpleNamespace(id=42))
    envelope = _body(response)
    metadata = envelope["data"]["artifacts"]
    result_metadata = next(item for item in metadata if item["artifactId"] == "result")

    assert envelope["code"] == "0000"
    assert result_metadata["name"] == "result.json"
    assert result_metadata["sizeBytes"] == len(committed_bytes)
    assert result_metadata["sha256"] == hashlib.sha256(committed_bytes).hexdigest()
    assert result_metadata["sha256"] != hashlib.sha256(changed_bytes).hexdigest()
    assert read_names.count("result.json") == 1


@pytest.mark.asyncio
async def test_download_checks_run_ownership_before_parsing_or_reading_token(monkeypatch) -> None:
    calls: list[str] = []

    async def foreign_or_missing_run(actor, run_id):
        calls.append("owner")
        raise ContractError("RUN_NOT_FOUND", "Run was not found")

    def parse_token(artifact_id):
        calls.append("parse")
        raise AssertionError("artifact IDs must be parsed only after owner lookup")

    def read_file(run_id, name):
        calls.append("read")
        raise AssertionError("foreign Run artifacts must never be read")

    monkeypatch.setattr(read_routes.business, "get_run", foreign_or_missing_run)
    monkeypatch.setattr(read_routes, "public_artifact_name", parse_token)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", read_file)

    response = await read_routes.run_artifact(
        RUN_ID,
        "..%2Fsecrets%2Fprivate-key",
        user=SimpleNamespace(id=99),
    )
    envelope = _body(response)

    assert envelope["data"]["errorCode"] == "RUN_NOT_FOUND"
    assert calls == ["owner"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "artifact_id",
    [
        "config.json",
        "CONFIG",
        "unknown",
        "%63onfig",
        "..%2Fsecrets%2Fprivate-key",
        "../secrets/private-key",
        "/etc/passwd",
        None,
        7,
        True,
        ["config"],
    ],
    ids=[
        "basename",
        "uppercase",
        "unknown",
        "encoded-token",
        "encoded-traversal",
        "traversal",
        "absolute",
        "none",
        "integer",
        "boolean",
        "list",
    ],
)
async def test_download_route_rejects_invalid_ids_without_reading_files(monkeypatch, artifact_id) -> None:
    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def unexpected_database_result(actor, run_id):
        raise AssertionError("invalid artifact IDs must be rejected before any result lookup")

    def unexpected_file_read(run_id, name):
        raise AssertionError("invalid artifact IDs must be rejected before opening a file")

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", unexpected_database_result)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", unexpected_file_read)

    response = await read_routes.run_artifact(RUN_ID, artifact_id, user=SimpleNamespace(id=42))
    envelope = _body(response)

    assert envelope["data"]["errorCode"] == "SCHEMA_INVALID"
    assert envelope["data"]["field"] == "artifact_id"


@pytest.mark.asyncio
async def test_uncommitted_result_is_rejected_without_reading_artifact_bytes(monkeypatch) -> None:
    calls: list[str] = []

    async def owned_run(actor, run_id):
        calls.append("owner")
        return {"run_id": str(RUN_ID)}

    async def no_result(actor, run_id):
        calls.append("database")
        return None

    def read_file(run_id, name):
        calls.append("file")
        raise AssertionError("uncommitted result bytes must not be read")

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", no_result)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", read_file)

    response = await read_routes.run_artifact(
        RUN_ID,
        "result",
        user=SimpleNamespace(id=42),
    )
    envelope = _body(response)

    assert envelope["data"]["errorCode"] == "RUN_NOT_FOUND"
    assert calls == ["owner", "database"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("artifact_id", "name"), tuple(PUBLIC_ARTIFACTS.items()))
async def test_download_preserves_exact_bytes_and_binds_run_token_name_and_digest(
    monkeypatch,
    artifact_id: str,
    name: str,
) -> None:
    result = {"run_id": str(RUN_ID), "state": "COMPLETED"}
    payloads = {
        public_name: (runtime_files.json_bytes(result) if public_name == "result.json" else f'{{"resource":"{public_id}"}}'.encode("ascii")) for public_id, public_name in PUBLIC_ARTIFACTS.items()
    }
    read_names: list[str] = []

    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def committed_result(actor, run_id):
        return result

    def read_file(run_id, requested_name):
        assert run_id == str(RUN_ID)
        read_names.append(requested_name)
        return payloads[requested_name]

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", committed_result)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", read_file)

    response = await read_routes.run_artifact(RUN_ID, artifact_id, user=SimpleNamespace(id=42))
    envelope = _body(response)
    raw = payloads[name]

    assert envelope["code"] == "0000"
    assert envelope["data"] == {
        "runId": str(RUN_ID),
        "artifactId": artifact_id,
        "name": name,
        "encoding": "base64",
        "contentB64": base64.b64encode(raw).decode("ascii"),
        "sizeBytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    assert base64.b64decode(envelope["data"]["contentB64"]) == raw
    assert read_names == [name]


@pytest.mark.asyncio
async def test_result_download_returns_the_same_bytes_that_passed_database_authority(monkeypatch) -> None:
    result = {"run_id": str(RUN_ID), "state": "COMPLETED"}
    committed_bytes = runtime_files.json_bytes(result)
    reads: list[str] = []

    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def committed_result(actor, run_id):
        return result

    def changing_file(run_id, name):
        reads.append(name)
        return committed_bytes if len(reads) == 1 else b'{"run_id":"replaced-after-check"}'

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", committed_result)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", changing_file)

    response = await read_routes.run_artifact(RUN_ID, "result", user=SimpleNamespace(id=42))
    envelope = _body(response)

    assert envelope["code"] == "0000"
    assert base64.b64decode(envelope["data"]["contentB64"]) == committed_bytes
    assert envelope["data"]["sha256"] == hashlib.sha256(committed_bytes).hexdigest()
    assert reads == ["result.json"]


@pytest.mark.asyncio
async def test_result_download_fails_closed_when_file_and_committed_bytes_differ(monkeypatch) -> None:
    result = {"run_id": str(RUN_ID), "state": "COMPLETED"}
    reads: list[str] = []

    async def owned_run(actor, run_id):
        return {"run_id": str(RUN_ID)}

    async def committed_result(actor, run_id):
        return result

    def mismatched_file(run_id, name):
        reads.append(name)
        return b'{"run_id":"another-run"}'

    monkeypatch.setattr(read_routes.business, "get_run", owned_run)
    monkeypatch.setattr(read_routes.business, "get_run_result", committed_result)
    monkeypatch.setattr(read_routes, "read_public_artifact_bytes", mismatched_file)

    response = await read_routes.run_artifact(RUN_ID, "result", user=SimpleNamespace(id=42))
    envelope = _body(response)

    assert envelope["data"]["errorCode"] == "CONTENT_CONFLICT"
    assert reads == ["result.json"]
