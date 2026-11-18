import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from deploy.portable import bundle
from deploy.portable.render_helper import render


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".plan/repo_binding.local.json",
        "web/.env.local",
        "app/private.key",
        "ngcc-pilot/downloads/a.zip",
        "ngcc-pilot/adapters/parameters/iccs/evidence/cs-cs-512-build.json",
        "deploy/phase1/public-runtime/a.so",
        "web/node_modules/package/index.js",
        "other/app.sqlite3",
        "docs/financial-business/README.md",
        "app/business/pqc/bank_transport/router.py",
    ],
)
def test_private_and_rebuild_material_is_not_source(name: str) -> None:
    assert not bundle.source_allowed(name)


@pytest.mark.parametrize(
    "name",
    [
        "app/business/pqc/models.py",
        "web/build/plugins/router.ts",
        "web/.env.prod",
        "native/ngcc/parameters.py",
        "ngcc-pilot/parameter-registry.json",
        ".plan/environment.lock.json",
        "uv.lock",
        "install.sh",
        "experiment-portable.sh",
        "tests/benchmark/test_transfer_workloads.py",
        ".env.example",
    ],
)
def test_deployment_sources_are_retained(name: str) -> None:
    assert bundle.source_allowed(name)


def context_at(root: Path) -> Path:
    root.mkdir()
    (root / "app").mkdir()
    (root / "app/module.so").write_bytes(b"\x7fELFpublic-runtime")
    (root / "manifest.json").write_text(json.dumps({"schema": bundle.SCHEMA, "platform": "linux/amd64", "files": {"app/module.so": bundle.sha256(root / "app/module.so")}}))
    return root


def test_inventory_detects_missing_corrupt_and_extra_artifacts(tmp_path: Path) -> None:
    root = context_at(tmp_path / "context")
    bundle.verify(root)
    (root / "app/module.so").write_bytes(b"corrupted")
    with pytest.raises(RuntimeError, match="checksum"):
        bundle.verify(root)
    bundle.verify(root, checksums=False)
    (root / "credentials.json").write_text("never distribute")
    with pytest.raises(RuntimeError, match="inventory"):
        bundle.verify(root)


def test_extracted_bundle_preserves_executable_and_verifies_bytes(tmp_path: Path) -> None:
    root = context_at(tmp_path / "source")
    (root / "app/module.so").chmod(0o755)
    archive = tmp_path / "runtime.tar.gz"
    with tarfile.open(archive, "w:gz") as target:
        for path in root.rglob("*"):
            if path.is_file():
                target.add(path, arcname=path.relative_to(root).as_posix())
    bundle.extract(archive, tmp_path / "destination")
    assert (tmp_path / "destination/app/module.so").stat().st_mode & 0o111


@pytest.mark.parametrize("name,kind", [("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE), ("symlink", tarfile.SYMTYPE), ("hardlink", tarfile.LNKTYPE)])
def test_archive_rejects_escaping_paths_and_links(tmp_path: Path, name: str, kind: bytes) -> None:
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as target:
        member = tarfile.TarInfo(name)
        member.type = kind
        member.linkname = "/etc/passwd"
        target.addfile(member, io.BytesIO())
    with pytest.raises(RuntimeError, match="Unsafe"):
        bundle.extract(archive, tmp_path / "destination")


def test_kernel_adaptation_keeps_existing_network_operations() -> None:
    source = (bundle.ROOT / "scripts/network_lab/helper.sh").read_text()
    result = render(source)
    assert "5.15.167.4-microsoft" not in result
    assert "tc qdisc add dev lo root netem delay 1ms" in result
    # Preserve the entire existing implementation after its kernel preparation.
    boundary = '    [[ ! -L "$STATE" ]]'
    assert result[result.index(boundary) :] == source[source.index(boundary) :]


def test_new_config_and_credentials_are_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deploy.portable import runtime

    state = tmp_path / "state"
    monkeypatch.setattr(runtime, "STATE", state)
    monkeypatch.setattr(runtime, "PRIVATE", state / "portable")
    monkeypatch.setattr(runtime, "ROOT", bundle.ROOT)
    monkeypatch.setattr(runtime.os, "getuid", lambda: 1000)
    # Exercise the first-run writes without touching the checkout binding.
    real_once = runtime.write_once
    monkeypatch.setattr(runtime, "write_once", lambda path, data: None if path.name == "repo_binding.local.json" else real_once(path, data))
    runtime.initialize_files()
    files = {path.relative_to(state): hashlib.sha256(path.read_bytes()).hexdigest() for path in state.rglob("*") if path.is_file()}
    runtime.initialize_files()
    assert files == {path.relative_to(state): hashlib.sha256(path.read_bytes()).hexdigest() for path in state.rglob("*") if path.is_file()}
    assert len(files) == 3
    assert all(path.stat().st_mode & 0o077 == 0 for path in state.rglob("*") if path.is_file())


def test_existing_database_never_gets_replacement_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deploy.portable import runtime

    state = tmp_path / "state"
    private = state / "portable"
    private.mkdir(parents=True)
    (private / "app.sqlite3").write_bytes(b"existing database")
    monkeypatch.setattr(runtime, "STATE", state)
    monkeypatch.setattr(runtime, "PRIVATE", private)
    monkeypatch.setattr(runtime, "ROOT", bundle.ROOT)
    monkeypatch.setattr(runtime.os, "getuid", lambda: 1000)
    with pytest.raises(RuntimeError, match="original settings"):
        runtime.initialize_files()
    assert not (private / "settings.json").exists()


def test_official_notices_are_retained_with_source_checksums(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle, "ROOT", tmp_path)
    archive = tmp_path / "ngcc-pilot/downloads/official.zip"
    archive.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("Reference/LICENSE.txt", "Original third-party license")
        target.writestr("Reference/test-vectors/private.key", "public test vector, not runtime license material")
    rows = [{"module": "adapter.so", "archive": "downloads/official.zip", "archive_sha256": bundle.sha256(archive), "source_url": "https://example.org/official.zip"}]
    bundle.collect_notices(rows, tmp_path / "notices", tmp_path)
    inventory = json.loads((tmp_path / "notices/origins.json").read_text())
    assert len(inventory[0]["notices"]) == 1
    notice = tmp_path / "notices" / inventory[0]["notices"][0]["notice_file"]
    assert notice.read_text() == "Original third-party license"
    archive.write_bytes(b"changed official archive")
    with pytest.raises(RuntimeError, match="archive changed"):
        bundle.collect_notices(rows, tmp_path / "other-notices", tmp_path)


def test_separate_build_probes_do_not_invalidate_the_baseline_runner() -> None:
    compiled = {"native/core/main.c", "native/CMakeLists.txt"}
    assert bundle.source_member("native/core/main.c", compiled) == "app/native/core/main.c"
    assert bundle.source_member("native/CMakeLists.txt", compiled) == "app/native/CMakeLists.txt"
    assert bundle.source_member("native/nist/probe.c", compiled) == "development-sources/native/nist/probe.c"
    assert bundle.source_member("native/nist/build.py", compiled) == "app/native/nist/build.py"
    assert bundle.source_member("native/ngcc/bridge.c", compiled) == "app/native/ngcc/bridge.c"
    assert bundle.source_member("native/tls_reference/persistent_client.c", compiled) == "development-sources/native/tls_reference/persistent_client.c"
    assert bundle.source_member("tests/native/probe.c", compiled) == "development-sources/tests/native/probe.c"


def test_portable_client_source_preserves_baseline_proof(tmp_path: Path) -> None:
    from tools.runtime_sources import source_file

    relative = "native/tls_reference/persistent_client.c"
    expected = tmp_path / "development-sources" / relative
    expected.parent.mkdir(parents=True)
    expected.write_text("int main(void) { return 0; }")
    assert source_file(tmp_path, relative) == tmp_path / relative
    (tmp_path / "portable-manifest.json").write_text("{}")
    assert source_file(tmp_path, relative) == expected
    original = tmp_path / relative
    original.parent.mkdir(parents=True)
    original.write_text("checkout")
    assert source_file(tmp_path, relative) == original
