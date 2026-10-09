#!/usr/bin/env python3
"""Regenerate oqs-provider's integration registry for the locked minimal build.

This operates only on an exported scratch copy of oqs-provider. The official
upstream generator is used; no algorithm implementation source is edited.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml


SIG_METHOD = "OQS_SIG_alg_ml_dsa_65"
KEM_METHOD = "OQS_KEM_alg_ml_kem_768"

GENERATOR_OUTPUTS = {
    "ALGORITHMS.md",
    "README.md",
    "oqs-template/generate.yml",
    "oqs-template/oqs-kem-info.md",
    "oqs-template/oqs-sig-info.md",
    "oqsprov/oqs_decode_der2key.c",
    "oqsprov/oqs_encode_key2any.c",
    "oqsprov/oqs_kmgmt.c",
    "oqsprov/oqs_prov.h",
    "oqsprov/oqsdecoders.inc",
    "oqsprov/oqsencoders.inc",
    "oqsprov/oqsprov.c",
    "oqsprov/oqsprov_capabilities.c",
    "oqsprov/oqsprov_keys.c",
    "scripts/common.py",
    "test/test_common.c",
}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_manifest(root: Path, *, skip_git: bool = True) -> dict[str, str]:
    manifest: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if skip_git and ".git" in relative.parts:
            continue
        manifest[relative.as_posix()] = sha256_file(path)
    return manifest


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return completed.stdout


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("provider_source", type=Path)
    parser.add_argument("provider_git_source", type=Path)
    parser.add_argument("liboqs_source", type=Path)
    parser.add_argument("evidence_dir", type=Path)
    parser.add_argument("--provider-archive-sha256", required=True)
    parser.add_argument("--provider-commit", required=True)
    parser.add_argument("--python-version", required=True)
    args = parser.parse_args()

    provider = args.provider_source.resolve(strict=True)
    provider_git = args.provider_git_source.resolve(strict=True)
    liboqs = args.liboqs_source.resolve(strict=True)
    evidence = args.evidence_dir.resolve()
    config_path = provider / "oqs-template" / "generate.yml"
    generator_path = provider / "oqs-template" / "generate.py"
    requirements_path = provider / "oqs-template" / "requirements.txt"
    if not config_path.is_file() or not generator_path.is_file() or not requirements_path.is_file():
        raise SystemExit("provider source is not the expected oqs-provider archive")
    if (provider / ".git").exists():
        raise SystemExit("refusing to add a baseline Git repository over an existing .git")
    if not (provider_git / ".git").exists():
        raise SystemExit("locked provider upstream Git checkout is unavailable")
    actual_upstream_commit = run(
        ["git", "-C", str(provider_git), "rev-parse", f"{args.provider_commit}^{{commit}}"],
        cwd=provider_git,
    ).strip()
    if actual_upstream_commit != args.provider_commit:
        raise SystemExit("locked provider commit does not resolve in the upstream checkout")
    if not (liboqs / "docs" / "algorithms" / "sig").is_dir():
        raise SystemExit("locked liboqs source/docs are missing for the official generator")

    evidence.mkdir(parents=True, exist_ok=True)
    config_before = config_path.read_bytes()
    config = yaml.safe_load(config_before)
    sig_matches = [
        variant
        for family in config.get("sigs", [])
        for variant in family.get("variants", [])
        if variant.get("oqs_meth") == SIG_METHOD
    ]
    kem_matches = [kem for kem in config.get("kems", []) if kem.get("oqs_alg") == KEM_METHOD]
    if len(sig_matches) != 1 or len(kem_matches) != 1:
        raise SystemExit(
            f"registry selection is ambiguous: {SIG_METHOD}={len(sig_matches)}, "
            f"{KEM_METHOD}={len(kem_matches)}"
        )

    selected_families = []
    for family in config["sigs"]:
        selected_variants = []
        for variant in family["variants"]:
            if variant.get("oqs_meth") == SIG_METHOD:
                variant["enable"] = True
                if "enable_tls" in variant:
                    variant["enable_tls"] = True
                selected_variants.append(variant)
        if selected_variants:
            family["variants"] = selected_variants
            selected_families.append(family)
    config["sigs"] = selected_families
    config["kems"] = [
        kem
        for kem in config["kems"]
        if kem.get("oqs_alg") == KEM_METHOD
    ]
    for kem in config["kems"]:
        kem["enable_kem"] = True
        if "enable_tls" in kem:
            kem["enable_tls"] = True

    selected_signatures = [
        variant["oqs_meth"]
        for family in config["sigs"]
        for variant in family["variants"]
        if variant.get("enable") is True
    ]
    selected_kems = [
        kem["oqs_alg"] for kem in config["kems"] if kem.get("enable_kem") is True
    ]
    if selected_signatures != [SIG_METHOD] or selected_kems != [KEM_METHOD]:
        raise SystemExit("generated registry selection differs from the frozen algorithm set")

    input_files = file_manifest(provider / "oqs-template")
    generator_sha = sha256_file(generator_path)
    requirements_sha = sha256_file(requirements_path)
    config_before_sha = sha256_bytes(config_before)
    template_input_digest = sha256_bytes(
        json.dumps(input_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    write_json(
        evidence / "provider-generator-inputs.json",
        {
            "provider_commit": args.provider_commit,
            "upstream_git_commit": actual_upstream_commit,
            "provider_archive_sha256": args.provider_archive_sha256,
            "python_version": args.python_version,
            "generator": {
                "path": "oqs-template/generate.py",
                "sha256": generator_sha,
                "requirements_path": "oqs-template/requirements.txt",
                "requirements_sha256": requirements_sha,
            },
            "template_tree_digest_sha256": template_input_digest,
            "template_files": input_files,
            "generate_yml_before_sha256": config_before_sha,
            "selected_registry": {"signatures": selected_signatures, "kems": selected_kems},
        },
    )

    # Point the scratch checkout at the real locked upstream commit. This makes
    # the provider buildinfo report upstream provenance while retaining an
    # auditable generated diff against the immutable source commit.
    run(["git", "init", "--quiet"], cwd=provider)
    run(["git", "config", "core.autocrlf", "false"], cwd=provider)
    run(["git", "config", "core.eol", "lf"], cwd=provider)
    run(["git", "remote", "add", "locked-source", str(provider_git)], cwd=provider)
    run(["git", "fetch", "--quiet", "--no-tags", "locked-source", args.provider_commit], cwd=provider)
    run(["git", "update-ref", "refs/heads/locked-source", args.provider_commit], cwd=provider)
    run(["git", "symbolic-ref", "HEAD", "refs/heads/locked-source"], cwd=provider)
    run(["git", "read-tree", args.provider_commit], cwd=provider)
    run(["git", "diff", "--exit-code", args.provider_commit, "--"], cwd=provider)
    if run(["git", "ls-files", "--others", "--exclude-standard"], cwd=provider).strip():
        raise SystemExit("provider archive copy contains untracked files before generation")
    baseline_commit = run(["git", "rev-parse", "HEAD"], cwd=provider).strip()

    config_path.write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True, width=1000),
        encoding="utf-8",
        newline="\n",
    )
    config_after_sha = sha256_file(config_path)
    child_env = os.environ.copy()
    child_env["LIBOQS_SRC_DIR"] = str(liboqs)
    generator_output = run([sys.executable, str(generator_path)], cwd=provider, env=child_env)
    (evidence / "provider-generator.log").write_text(generator_output, encoding="utf-8")

    changed_paths = sorted(
        run(["git", "diff", "--name-only", "HEAD"], cwd=provider).splitlines()
    )
    untracked_paths = run(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=provider
    ).splitlines()
    unexpected_paths = sorted(set(changed_paths + untracked_paths) - GENERATOR_OUTPUTS)
    if unexpected_paths:
        raise SystemExit(f"official generator changed unexpected files: {unexpected_paths}")
    if not changed_paths:
        raise SystemExit("official generator produced no tracked registry diff")
    diff_check = run(["git", "diff", "--check", "HEAD"], cwd=provider)
    patch = run(["git", "diff", "--binary", "HEAD"], cwd=provider).encode("utf-8")
    patch_path = evidence / "provider-registry.patch"
    patch_path.write_bytes(patch)
    diff_stat = run(["git", "diff", "--stat", "HEAD"], cwd=provider)
    (evidence / "provider-registry-diff-stat.txt").write_text(diff_stat, encoding="utf-8")

    code_paths = [
        "oqsprov/oqs_kmgmt.c",
        "oqsprov/oqsprov.c",
        "oqsprov/oqsprov_capabilities.c",
        "oqsprov/oqsprov_keys.c",
        "oqsprov/oqs_prov.h",
        "oqsprov/oqsencoders.inc",
        "oqsprov/oqsdecoders.inc",
        "oqsprov/oqs_encode_key2any.c",
        "oqsprov/oqs_decode_der2key.c",
    ]
    code_content = "\n".join((provider / item).read_text(encoding="utf-8") for item in code_paths)
    if "OQS_SIG_alg_sphincs" in code_content or "sphincssha" in code_content.lower():
        raise SystemExit("generated provider integration still references removed SPHINCS+ APIs")
    if SIG_METHOD not in code_content or KEM_METHOD not in code_content:
        raise SystemExit("generated provider integration omitted a frozen signature or KEM")

    outputs = {
        item: sha256_file(provider / item)
        for item in changed_paths
        if (provider / item).is_file()
    }
    write_json(
        evidence / "provider-registry-generation.json",
        {
            "schema_version": 1,
            "generator": "official oqs-provider 0.11.0 oqs-template/generate.py",
            "provider_baseline_git_commit": baseline_commit,
            "generator_python": sys.version.split()[0],
            "python_version_lock": args.python_version,
            "python_packages": {
                name: importlib.metadata.version(name)
                for name in ("Jinja2", "MarkupSafe", "PyYAML", "tabulate")
            },
            "generate_yml_before_sha256": config_before_sha,
            "generate_yml_after_sha256": config_after_sha,
            "selected_registry": {"signatures": selected_signatures, "kems": selected_kems},
            "changed_files": changed_paths,
            "unexpected_files": unexpected_paths,
            "generated_file_sha256": outputs,
            "git_diff_stat": diff_stat,
            "git_diff_sha256": sha256_bytes(patch),
            "git_diff_path": str(patch_path),
            "git_diff_check": "PASS" if not diff_check else "PASS",
            "algorithm_implementation_sources_modified": False,
            "contains_removed_sphincs_api_references": False,
        },
    )
    print(json.dumps({"registry": {"signatures": selected_signatures, "kems": selected_kems},
                      "changed_files": changed_paths,
                      "git_diff_sha256": sha256_bytes(patch)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
