"""Build and publish the frontend for the native WSL instance."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from native.platform_support import ROOT, WSL_DATA

FRONTEND = WSL_DATA / "frontend"
BUILD_LOG = WSL_DATA / "frontend-build.log"
REVISION_FILE = ".source-sha256"
ignore_build_inputs = shutil.ignore_patterns("node_modules", "dist", ".cache", ".git", "coverage", "test-results", "playwright-report")


def source_revision(source: Path) -> str:
    revision = hashlib.sha256()
    for directory, subdirs, files in os.walk(source):
        ignored = ignore_build_inputs(directory, subdirs + files)
        subdirs[:] = sorted(name for name in subdirs if name not in ignored)
        for name in sorted(set(files) - ignored):
            path = Path(directory) / name
            revision.update(path.relative_to(source).as_posix().encode() + b"\0")
            with path.open("rb") as contents:
                revision.update(hashlib.file_digest(contents, "sha256").digest())
    return revision.hexdigest()


@contextmanager
def stage_frontend() -> Iterator[Path | None]:
    source = ROOT / "web"
    revision = FRONTEND / REVISION_FILE
    if (FRONTEND / "index.html").is_file() and revision.is_file() and revision.read_text().strip() == source_revision(source):
        yield None
        return

    print("正在构建 TLS 实验工作台…", flush=True)
    with tempfile.TemporaryDirectory(dir=WSL_DATA, prefix="web-build-") as directory:
        work = Path(directory) / "web"
        shutil.copytree(source, work, ignore=ignore_build_inputs)
        staged_revision = source_revision(work)
        tools = ROOT / ".runtime/tools"
        bundled_node = next((path for path in sorted(tools.glob("node-v*-linux-x64/bin")) if (path / "node").is_file()), None)
        tool_paths = [str(tools), str(bundled_node)] if bundled_node else [str(tools)]
        env = dict(os.environ, CI="true", VITE_SERVICE_BASE_URL="/api/v1", PATH=os.pathsep.join([*tool_paths, os.environ.get("PATH", os.defpath)]))
        with BUILD_LOG.open("w") as log:
            try:
                subprocess.run(["pnpm", "install", "--frozen-lockfile"], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
                subprocess.run(["pnpm", "run", "build"], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
            except (OSError, subprocess.CalledProcessError) as error:
                raise RuntimeError(f"前端构建失败。详情见 {BUILD_LOG}") from error
        dist = work / "dist"
        if not (dist / "index.html").is_file():
            raise RuntimeError(f"前端构建未生成 index.html。详情见 {BUILD_LOG}")
        (dist / REVISION_FILE).write_text(staged_revision + "\n")
        yield dist


def publish_frontend(dist: Path) -> None:
    previous = dist.with_name("previous-frontend")
    if FRONTEND.exists():
        FRONTEND.replace(previous)
    try:
        dist.replace(FRONTEND)
    except OSError:
        if previous.exists():
            previous.replace(FRONTEND)
        raise
