"""Build isolated NGCC message-signature runners using the existing task ABI."""

from __future__ import annotations

import json
import platform
import re
import zipfile
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import environment_lock, library_name, require_native_host

from .registry import PILOT, ROOT, RUNTIME, algorithms, digest

NATIVE = RUNTIME / "native"
ENTRYPOINT = "ngcc-native-signature-runner"
CORE_SOURCES = ("main.c", "files.c", "task.c", "common.c")


def signatures() -> list[dict]:
    return [row for row in algorithms() if row["kind"] == "signature" and row.get("primitive_status") == "pass"]


def identifier(value: str) -> str:
    value = re.sub(r"[^a-z0-9._-]+", "-", value.lower()).strip("-")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", value):
        raise ValueError("NGCC identity does not fit the existing task contract")
    return value


def manifest(row: dict) -> dict:
    identity, size = row["descriptor_identity"], row["sizes"]
    triple = {"algorithm_id": identifier("ngcc-" + row["family"]), "parameter_set_id": identifier(identity["parameter_id"]), "implementation_id": identifier(identity["implementation_id"])}
    return {
        "schema_version": "1.0.0",
        **triple,
        "registration_id": ":".join(triple.values()),
        "kind": "signature",
        "upstream": "Official NGCC submission: " + row["family"],
        "source_commit": row["archive_sha256"],
        "license": "See original official NGCC submission; no additional license inferred",
        "backend": "external_executable",
        "operations": ["keygen", "sign_batch", "verify_batch", "benchmark"],
        "key_format": {"public_key": "ngcc-raw-v1", "private_key": "ngcc-raw-v1", "signature": "ngcc-raw-v1", "ciphertext": None},
        "length_bounds": {
            "public_key_max_bytes": size["public_key_bytes"],
            "private_key_max_bytes": size["secret_key_bytes"],
            "signature_max_bytes": size["signature_bytes_max"],
            "ciphertext_max_bytes": None,
        },
        "signature_length_mode": row.get("signature_length_mode", "variable"),
        "length_reason_code": None,
        "required_cpu_features": [],
        "entrypoint_id": ENTRYPOINT,
        "security_claim": None,
    }


def binary_path(row: dict) -> Path:
    return NATIVE / identifier(row["id"]) / "pqfin-ngcc"


def source_snapshot(row: dict) -> dict[str, str]:
    """Bind the same source archive, module, glue and headers used by TLS."""
    paths = [ROOT / "native/core" / name for name in CORE_SOURCES]
    paths.extend((ROOT / "native/core/include").glob("*.h"))
    paths.extend((ROOT / "native/compat").glob("*.h"))
    paths += [
        ROOT / "native/core/files.h",
        ROOT / "native/ngcc/native_adapter.c",
        PILOT / "include/ngcc_adapter.h",
        PILOT / row["archive"],
        PILOT / row["module"],
        PILOT / row["build_recipe"],
        PILOT / row["build_evidence"],
    ]
    wrapper = (PILOT / row["build_recipe"]).parent
    paths.extend(wrapper.glob("*.c"))
    paths.extend(wrapper.glob("*.h"))
    reference = PILOT / row["upstream_root"] / row["reference_path"]
    paths.extend(path for path in reference.rglob("*") if path.suffix in {".c", ".h"} and path.is_file())
    return {str(path.relative_to(ROOT)): digest(path) for path in sorted(set(paths))}


def verify_module(row: dict) -> None:
    from native.platform_support import assert_native_binary

    assert_native_binary(PILOT / row["module"])
    if digest(PILOT / row["archive"]) != row["archive_sha256"] or digest(PILOT / row["module"]) != row["module_sha256"]:
        raise RuntimeError("NGCC source archive or module differs from the reviewed registry")
    reference = PILOT / row["upstream_root"]
    with zipfile.ZipFile(PILOT / row["archive"]) as archive:
        prefix = row["reference_path"].rstrip("/") + "/"
        for member in archive.infolist():
            if member.filename.startswith(prefix) and Path(member.filename).suffix in {".c", ".h"}:
                if (reference / member.filename).read_bytes() != archive.read(member):
                    raise RuntimeError("NGCC official source was modified: " + member.filename)
    evidence = json.loads((PILOT / row["build_evidence"]).read_text())
    wrapper = (PILOT / row["build_recipe"]).parent
    for name, checksum in evidence.get("wrapper_sha256", {}).items():
        if digest(wrapper / name) != checksum:
            raise RuntimeError("NGCC wrapper differs from module build evidence: " + name)


def build() -> dict:
    require_native_host()
    if platform.system() not in {"Linux", "Darwin"}:
        raise RuntimeError("NGCC native C runners must be built in WSL/Linux")
    from native.core.launcher import PRIVATE_ROOT
    from tools.contracts.validate import validate

    prefix = ROOT / ".runtime/crypto/install"
    library = prefix / "lib/" / library_name("crypto", 3)
    lock = json.loads(environment_lock().read_text())
    if digest(library) != lock["native_artifact_sha256"].get(str(library)):
        raise RuntimeError("The existing frozen libcrypto changed")
    built = []
    for row in signatures():
        declaration = manifest(row)
        validate("algorithm_manifest", declaration)
        verify_module(row)
        source = source_snapshot(row)
        target = binary_path(row)
        target.parent.mkdir(parents=True, exist_ok=True)
        values = {
            "NGCC_MODULE_PATH": str(PILOT / row["module"]),
            "NGCC_GETTER_NAME": row["getter"],
            "NGCC_ALGORITHM_ID": declaration["algorithm_id"],
            "NGCC_PARAMETER_ID": declaration["parameter_set_id"],
            "NGCC_IMPLEMENTATION_ID": declaration["implementation_id"],
            "NGCC_DESCRIPTOR_ALGORITHM": row["descriptor_identity"]["algorithm_id"],
            "NGCC_DESCRIPTOR_PARAMETER": row["descriptor_identity"]["parameter_id"],
            "NGCC_DESCRIPTOR_IMPLEMENTATION": row["descriptor_identity"]["implementation_id"],
            "NGCC_PUBLIC_BYTES": row["sizes"]["public_key_bytes"],
            "NGCC_PRIVATE_BYTES": row["sizes"]["secret_key_bytes"],
            "NGCC_SIGNATURE_BYTES": row["sizes"]["signature_bytes_max"],
        }
        header = target.parent / "config.h"
        header.write_text("\n".join(f"#define {name} {json.dumps(value)}" for name, value in values.items()) + "\n")
        command = [
            "gcc",
            "-std=c11",
            "-O3",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fomit-frame-pointer",
            "-I" + str(ROOT / "native/core/include"),
            "-I" + str(PILOT / "include"),
            "-I" + str(prefix / "include"),
            "-I" + str(target.parent),
            '-DPQFIN_RUNTIME_ROOT="' + str(PRIVATE_ROOT) + '"',
            *[str(ROOT / "native/core" / name) for name in CORE_SOURCES],
            str(ROOT / "native/ngcc/native_adapter.c"),
            "-L" + str(prefix / "lib"),
            "-Wl,-rpath," + str(prefix / "lib"),
            "-lcrypto",
            "-ldl",
            "-o",
            str(target),
        ]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
        (target.parent / "build.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError("NGCC native runner build failed; see " + str(target.parent / "build.log"))
        if source != source_snapshot(row):
            raise RuntimeError("NGCC source changed during native build")
        report = {
            "schema_version": 1,
            "id": row["id"],
            "manifest": declaration,
            "sources": source,
            "binary_sha256": digest(target),
            "config_sha256": digest(header),
            "libcrypto_sha256": digest(library),
            "module_sha256": row["module_sha256"],
            "archive_sha256": row["archive_sha256"],
            "command": command,
            "exit_code": result.returncode,
            "compiler": subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0],
        }
        (target.parent / "provenance.json").write_text(json.dumps(report, indent=2) + "\n")
        built.append(row["id"])
    return {"built_native_signatures": built}


if __name__ == "__main__":
    print(json.dumps(build()))
