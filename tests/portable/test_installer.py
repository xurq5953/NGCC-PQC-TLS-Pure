import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from deploy.portable import bundle


def executable(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -e\n" + body + "\n")
    path.chmod(0o755)


@pytest.mark.parametrize("system,backend", [("Darwin", "lima"), ("Linux", "docker")])
@pytest.mark.parametrize("checksum_input", ["none", "unrequested-file", "explicit"])
def test_install_and_control_with_spaces(tmp_path: Path, system: str, backend: str, checksum_input: str) -> None:
    # Real extraction and optional checksum verification; only hypervisor/
    # container commands are substituted. Includes fresh and cached installs.
    root = tmp_path / "checkout with spaces"
    (root / "deploy/portable").mkdir(parents=True)
    for name in ("install.sh", "control.sh", "lima.yaml", "bundle.py", "__init__.py"):
        shutil.copyfile(bundle.ROOT / "deploy/portable" / name, root / "deploy/portable" / name)
    source = tmp_path / "source"
    source.mkdir()
    (source / "compose.yaml").write_text("services: {}\n")
    file_digest = bundle.sha256(source / "compose.yaml") if checksum_input == "explicit" else "0" * 64
    (source / "manifest.json").write_text(json.dumps({"schema": bundle.SCHEMA, "platform": "linux/amd64", "files": {"compose.yaml": file_digest}}))
    archive = tmp_path / "runtime bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as target:
        for path in source.iterdir():
            target.add(path, arcname=path.name)
    binaries = tmp_path / "bin"
    binaries.mkdir()
    log = tmp_path / "commands"
    executable(binaries / "uname", f"if [[ $1 == -s ]]; then echo {system}; else echo x86_64; fi")
    executable(binaries / "uv", 'shift 5; exec "$TEST_PYTHON" "$@"')
    executable(binaries / "docker", 'echo "docker $*" >> "$TEST_LOG"; if [[ $1 == info ]]; then echo x86_64; fi')
    executable(binaries / "limactl", 'echo "lima $*" >> "$TEST_LOG"; if [[ $1 == shell && $3 == uname ]]; then echo x86_64; elif [[ $1 == shell && $3 == printenv ]]; then echo /home/lima; fi')
    environment = dict(os.environ, PATH=str(binaries) + ":" + os.environ["PATH"], TEST_PYTHON=sys.executable, TEST_LOG=str(log))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    arguments = ["bash", str(root / "deploy/portable/install.sh"), "--bundle", str(archive)]
    if checksum_input == "explicit":
        arguments.extend(["--sha256", digest])
    elif checksum_input == "unrequested-file":
        (archive.parent / "SHA256SUMS").write_text(f"{'0' * 64}  {archive.name}\n")
    for _ in range(2):
        subprocess.run(arguments, env=environment, check=True, capture_output=True, text=True)
    assert (root / ".runtime/portable/install/backend").read_text().strip() == backend
    for action in ("status", "stop", "start", "login"):
        subprocess.run(["bash", str(root / "deploy/portable/control.sh"), action], env=environment, check=True, capture_output=True, text=True)
    commands = log.read_text()
    assert "up --detach --wait" in commands and "login.json" in commands
    if backend == "lima":
        assert "--name=ngcc-pqc-pure" in commands and "copy --recursive" in commands and "modprobe sch_netem" in commands


def test_bad_bundle_hash_never_starts_a_service(tmp_path: Path) -> None:
    archive = tmp_path / "invalid.tar.gz"
    archive.write_bytes(b"bad bundle")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    executable(binaries / "uv", "exit 0")
    executable(binaries / "limactl", "echo 'unexpected hypervisor call'; exit 99")
    result = subprocess.run(
        ["bash", str(bundle.ROOT / "deploy/portable/install.sh"), "--backend", "lima", "--bundle", str(archive), "--sha256", "0" * 64],
        env=dict(os.environ, PATH=str(binaries) + ":" + os.environ["PATH"]),
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0 and "SHA-256 mismatch" in result.stderr
    assert "unexpected hypervisor call" not in result.stdout
