"""Preparation: one explicit offline release build and closed asset manifest."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

from profiles.tls import gateway
from deploy.phase1 import lifecycle as life

ROOT = gateway.ROOT
DATA = gateway.RUNTIME.parent
ASSETS = gateway.RUNTIME / "p10-assets"
STAGE = DATA / "framework/p08-stage"
PROJECT = STAGE / "project"
WEB = PROJECT / "web"
ICONS = ("ant-design", "carbon", "heroicons", "ic", "line-md", "majesticons", "material-symbols", "mdi", "ph")


def _tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for directory, folders, names in os.walk(root, followlinks=False):
        folders.sort()
        base = Path(directory)
        if base.is_symlink() or any((base / name).is_symlink() for name in folders):
            raise RuntimeError("Release assets contain a symlinked directory")
        for name in sorted(names):
            item = base / name
            if item.is_symlink() or not stat.S_ISREG(item.lstat().st_mode):
                raise RuntimeError("Release assets contain a non-regular file")
            digest.update(item.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(item.read_bytes()).hexdigest().encode() + b"\n")
    return digest.hexdigest()


def _read_manifest() -> dict:
    value = json.loads(life._private_file(ASSETS / "manifest.json", maximum=1024 * 1024))
    if value.get("schema_version") != "1.0.0" or value.get("project_id") != life.PROJECT_ID:
        raise RuntimeError("Release manifest belongs to another project")
    if value.get("dist_sha256") != _tree_hash(ASSETS / "dist") or value.get("iconify_sha256") != _tree_hash(ASSETS / "iconify"):
        raise RuntimeError("Prepared release assets changed after the explicit build")
    return value


def prepare() -> dict:
    """Build once through the unchanged project Just entry; never called by start."""
    if (ROOT / ".plan/claims/measurement.lock").exists():
        owner = json.loads((ROOT / ".plan/claims/measurement.lock/owner.json").read_text())
        if owner["plan_id"] != "P10":
            raise RuntimeError("Release build cannot overlap another Plan measurement")
    from tests.ui.pqc import runtime
    runtime.preflight()
    runtime.sync_sources()
    if ASSETS.exists() or ASSETS.is_symlink():
        return {"status": "PREPARED", "manifest": _read_manifest()}
    life._private_tree(ASSETS, boundary=gateway.RUNTIME)
    env = runtime.environment()
    env.update(VITE_SERVICE_BASE_URL="/api/v1", VITE_HTTP_PROXY="N",
               VITE_ICONIFY_URL="http://127.0.0.1:19528/iconify", VITE_STORAGE_PREFIX="SOY_P10_")
    log = ASSETS / "build.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        result = subprocess.run([str(runtime.TOOLS / "just"), "build", "frontend"], cwd=PROJECT, env=env,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, timeout=900)
    if result.returncode:
        raise RuntimeError("The original locked frontend build failed; inspect private build.log")
    dist = ASSETS / "dist"
    shutil.copytree(WEB / "dist", dist)
    for directory, folders, files in os.walk(dist, followlinks=False):
        os.chmod(directory, 0o700)
        for filename in files:
            os.chmod(Path(directory) / filename, 0o600)
    icons = ASSETS / "iconify"
    life._private_tree(icons, boundary=ASSETS)
    node_script = (
        "const fs=require('node:fs'),p=require('node:path');"
        "const prefixes=" + json.dumps(list(ICONS)) + ";"
        "const base=p.dirname(require.resolve('@iconify/json/package.json'));"
        "for(const prefix of prefixes){const value=JSON.parse(fs.readFileSync(p.join(base,'json',prefix+'.json'),'utf8'));"
        "if(value.prefix!==prefix||!value.icons)throw Error('invalid locked icon collection');"
        "fs.writeFileSync(p.join(process.argv[1],prefix+'.json'),JSON.stringify(value),{mode:0o600,flag:'wx'});}" 
    )
    subprocess.run([str(runtime.NODE), "-e", node_script, str(icons)], cwd=WEB, env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
    lock = json.loads((ROOT / ".plan/environment.lock.json").read_text())
    value = {"schema_version": "1.0.0", "project_id": life.PROJECT_ID,
             "dist_sha256": _tree_hash(dist), "iconify_sha256": _tree_hash(icons), "iconify_prefixes": list(ICONS),
             "frontend_lock_sha256": hashlib.sha256((ROOT / "web/pnpm-lock.yaml").read_bytes()).hexdigest(),
             "environment_lock_sha256": hashlib.sha256((ROOT / ".plan/environment.lock.json").read_bytes()).hexdigest(),
             "node_sha256": lock["installed_tool_sha256"][".runtime/tools/node-v24.16.0-linux-x64/bin/node"],
             "frontend_build": {"entry": "just build frontend", "base": "/api/v1", "iconify": "http://127.0.0.1:19528/iconify"},
             "offline_from_scratch_compilation": "NOT_VERIFIED", "runtime_platform": "BOUND_UBUNTU_24_04_WSL"}
    life._write_new_private(ASSETS / "manifest.json", value)
    return {"status": "PREPARED", "manifest": value}


def instance_config(profile: str) -> life.InstanceConfig:
    if profile not in {"main", "clean"}:
        raise RuntimeError("Release profile must be main or clean")
    manifest = _read_manifest()
    lock = json.loads((ROOT / ".plan/environment.lock.json").read_text())
    nginx = ROOT / ".runtime/crypto/install/nginx/sbin/nginx"
    config = life.InstanceConfig(repo_root=ROOT, data_root=DATA, runtime_root=gateway.RUNTIME, profile=profile,
        instance_root=gateway.RUNTIME / f"p10-{profile}", dist_sha256=manifest["dist_sha256"],
        iconify_collections=ICONS, nginx_binary=nginx, nginx_sha256=lock["native_artifact_sha256"][str(nginx)],
        python_binary=DATA / "framework/venv/bin/python")
    life._private_tree(config.instance_root, boundary=gateway.RUNTIME)
    life._private_tree(config.service_root, boundary=config.instance_root)
    life._private_tree(config.nginx_root, boundary=config.instance_root)
    if not config.iconify_root.exists():
        shutil.copytree(ASSETS / "iconify", config.iconify_root)
        os.chmod(config.iconify_root, 0o700)
    if _tree_hash(config.iconify_root) != manifest["iconify_sha256"]:
        raise RuntimeError("Profile-local icon assets differ from the release manifest")
    template = (ROOT / "deploy/phase1/web.conf.template").read_text()
    mapping = "\n".join(f'        /iconify/{prefix}.json "{config.iconify_root}/{prefix}.json";' for prefix in ICONS)
    content = template.replace("@NGINX_ROOT@", str(config.nginx_root)).replace("@DIST_ROOT@", str(config.dist_root)).replace("@ICONIFY_MAP@", mapping).encode()
    if config.nginx_conf.exists():
        if life._private_file(config.nginx_conf) != content:
            raise RuntimeError("The fixed profile static-host config changed")
    else:
        descriptor = os.open(config.nginx_conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
    return config
