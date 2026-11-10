"""Bridge verified official Reference C modules through the OQS TLS provider."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
from functools import partial
from pathlib import Path

import yaml

from native import toolchain as subprocess
from native.ngcc import build as bridge
from native.ngcc import registry as ngcc
from native.ngcc.modules import reference_modules
from native.nist import catalog as nist
from native.platform_support import environment_lock, library_name, provider_filename, require_linkage
from profiles.tls.backends.provider import ProviderRuntime

from .build import ROOT, RUNTIME, build_lock, digest, oqs_versions, patch_provider
from .nist_runtime import NATIVE_FAMILIES, NATIVE_POLICY, native_algorithm


def export_dependency(name: str, stage: Path, runtime: Path = RUNTIME) -> Path:
    lock = json.loads(environment_lock().read_text())
    dependency = next(row for row in lock["dependencies"] if row["id"] == name)
    archive = runtime / (name + "-source.tar")
    if not archive.is_file() or digest(archive) != dependency["source_archive_sha256"]:
        bridge.run(
            ["git", "-c", "core.autocrlf=false", "archive", "--format=tar", "--output=" + str(archive), dependency["commit"]],
            name + "-archive",
            cwd=ROOT / dependency["source_directory"],
            runtime=runtime,
        )
    if digest(archive) != dependency["source_archive_sha256"]:
        raise RuntimeError("Locked source checksum mismatch: " + name)
    source = stage / "sources" / name
    source.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as package:
        package.extractall(source, filter="data")
    return source


def selected_algorithms(nist_only: bool = False) -> list[dict]:
    return reference_modules([*([] if nist_only else ngcc.algorithms()), *nist.algorithms()])


def patch_existing_oids(source: Path, rows: list[dict]) -> None:
    """Reuse OpenSSL's standard OID metadata without its removed algorithms."""
    known = [row for row in rows if row["family"] in {"ML-KEM", "ML-DSA", "SLH-DSA"}]
    names = {row["tls_name"]: row["tls_name"] for row in rows}
    object_names = dict(names)
    names.update({name: name for name in ("X25519MLKEM768", "SecP256r1MLKEM768", "SecP384r1MLKEM1024")})
    for row in known:
        standard = row["family"] + "-" + row["parameter_set"].upper()
        short = ("id-alg-" if row["family"] == "ML-KEM" else "id-") + standard.lower()
        object_names[row["tls_name"]] = short
        names[row["tls_name"]] += ":" + standard + ":" + short + ":" + row["experimental_oid"]
    header = "#pragma once\n#include <openssl/objects.h>\n#include <string.h>\n"
    header += "static inline int reference_sn2nid(const char *name) {\n"
    for row in known:
        header += f'    if (!strcmp(name, "{row["tls_name"]}")) return OBJ_txt2nid("{row["experimental_oid"]}");\n'
    header += "    return OBJ_sn2nid(name);\n}\n"
    header += "static inline const char *reference_nid2sn(int nid) {\n"
    for row in known:
        header += f'    if (nid == OBJ_txt2nid("{row["experimental_oid"]}")) return "{row["tls_name"]}";\n'
    header += "    return OBJ_nid2sn(nid);\n}\n#define OBJ_sn2nid reference_sn2nid\n#define OBJ_nid2sn reference_nid2sn\n"
    header += "\n".join(f'#define REF_NAMES_{name} "{aliases}"' for name, aliases in names.items()) + "\n"
    header += "\n".join(f'#define REF_OBJECT_{name} "{object_name}"' for name, object_name in object_names.items()) + "\n"
    (source / "oqsprov/reference_oid_aliases.h").write_text(header)
    for path in (source / "oqsprov").glob("*.c"):
        path.write_text('#include "reference_oid_aliases.h"\n' + path.read_text())
    path = source / "oqsprov/oqsprov.c"
    content = path.read_text().replace('"" #NAMES ""', "REF_NAMES_##NAMES")
    content = content.replace(
        'c_obj_add_sigid(handle, oqs_oid_alg_list[i + 1], "",\n                                 oqs_oid_alg_list[i + 1])',
        'c_obj_add_sigid(handle, oqs_oid_alg_list[i], "",\n                                 oqs_oid_alg_list[i])',
    )
    for name, aliases in names.items():
        content = content.replace(f'SIGALG("{name}",', f'SIGALG("{aliases}",')
    path.write_text(content)
    signature = source / "oqsprov/oqs_sig.c"
    signature.write_text(signature.read_text().replace("OBJ_txt2obj(tls_name, 0)", "OBJ_nid2obj(OBJ_sn2nid(tls_name))"))
    capabilities = source / "oqsprov/oqsprov_capabilities.c"
    capabilities.write_text(capabilities.read_text().replace("OSSL_CAPABILITY_TLS_SIGALG_NAME, #tlsname", "OSSL_CAPABILITY_TLS_SIGALG_NAME, REF_OBJECT_##tlsname"))
    for filename in ("oqsencoders.inc", "oqsdecoders.inc"):
        path = source / "oqsprov" / filename
        content = path.read_text()
        for name, aliases in names.items():
            content = content.replace('"' + name + '"', '"' + aliases + '"')
        path.write_text(content)


def configure_provider(source: Path, oqs: Path, rows: list[dict], runtime: Path = RUNTIME) -> None:
    path = source / "oqs-template/generate.yml"
    original = yaml.safe_load(path.read_text())
    original_kems = {row["name_group"]: row for row in original["kems"]}
    config = {"kems": [], "sigs": []}
    for index, row in enumerate(rows):
        name = row["tls_name"]
        kind = "sig" if row["kind"] == "signature" else "kem"
        native_bits = row.get("security_bits", row.get("claimed_security_bits")) if not row.get("canonical_id", "").startswith(("auth-nist-", "ke-nist-")) else None
        doc = {"name": name, "spec-version": row["archive_sha256"], "nist-round": "official Reference C", "parameter-sets": [{"name": name, "claimed-nist-level": row["oqs_level"]}]}
        (oqs / "docs/algorithms" / kind / (name.lower() + ".yml")).write_text(yaml.safe_dump(doc))
        if kind == "sig":
            config["sigs"].append({
                "family": name,
                "variants": [
                    {
                        "name": name,
                        "pretty_name": row["family"] + " " + row.get("parameter_set", ""),
                        "oqs_meth": "OQS_SIG_alg_" + name,
                        "oid": row["experimental_oid"],
                        "code_point": hex(row["code_point"]),
                        "enable": True,
                        "enable_tls": bool(row.get("tls_eligible", True)),
                        "mix_with": [],
                        **({"security": int(native_bits), "ngcc_native_strength": True} if native_bits is not None else {}),
                    }
                ],
            })
        else:
            definition = copy.deepcopy(original_kems[name]) if name in {"mlkem512", "mlkem768", "mlkem1024"} else {}
            definition.update({
                "family": name,
                "name_group": name,
                "oqs_alg": "OQS_KEM_alg_" + name,
                "oid": row["experimental_oid"],
                "nid": str(row["code_point"]),
                "nid_hybrid": str(0xFD00 + index),
                "enable_kem": True,
                "enable_tls": bool(row.get("tls_eligible", True)),
                **({"bit_security": int(native_bits), "ngcc_native_strength": True} if native_bits is not None else {}),
            })
            definition["extra_nids"] = {
                "current": [entry for entry in definition.get("extra_nids", {}).get("current", []) if entry.get("standard_name") in {"X25519MLKEM768", "SecP256r1MLKEM768", "SecP384r1MLKEM1024"}]
            }
            config["kems"].append(definition)
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    # OQS's generator adds historical default hybrids automatically. This backend
    # exposes only the three existing RFC 10024 wire groups from extra_nids.
    generator = source / "oqs-template/generate.py"
    content = generator.read_text()
    old = "      kem['hybrids'].insert(0, phyb)"
    if old not in content:
        raise RuntimeError("Locked OQS hybrid generation changed")
    generator.write_text(content.replace(old, "      # Reference backend retains only RFC 10024 extra_nids hybrids."))
    content = generator.read_text()
    content = content.replace("bits_level = nist_to_bits(get_kem_nistlevel(kem))", "bits_level = kem.get('bit_security', nist_to_bits(get_kem_nistlevel(kem)))")
    content = content.replace("sig['security'] = bits_level", "sig['security'] = sig.get('security', bits_level)")
    content = content.replace("      if (bits_level == 128):", "      if kem.get('ngcc_native_strength'):\n          phyb['hybrid_group'] = ''\n      elif (bits_level == 128):")
    generator.write_text(content)
    oid_table = source / "oqs-template/generate_oid_nid_table.py"
    content = oid_table.read_text()
    content = content.replace(
        "    if kem['bit_security'] == 128:", "    if kem.get('ngcc_native_strength'):\n        claimed_nist_level = ''\n        hybrid_elliptic_curve = ''\n    elif kem['bit_security'] == 128:"
    )
    content = content.replace(
        "        if variant['security'] == 128:", "        if variant.get('ngcc_native_strength'):\n            claimed_nist_level = ''\n        elif variant['security'] == 128:"
    )
    oid_table.write_text(content)
    bridge.run([sys.executable, "oqs-template/generate.py"], "provider-generate", cwd=source, env=dict(os.environ, LIBOQS_SRC_DIR=str(oqs)), runtime=runtime)
    patch_provider(source)
    patch_existing_oids(source, rows)


def build(nist_only: bool = False, *, runtime: Path = RUNTIME, backend_id: str = "oqs-reference") -> dict:
    with build_lock(runtime):
        stage = Path(tempfile.mkdtemp(prefix=f"ngcc-{backend_id}-provider-"))
        try:
            return _build(nist_only, runtime, backend_id, stage)
        except BaseException:
            shutil.rmtree(stage)
            raise


def _build(nist_only: bool, runtime: Path, backend_id: str, stage: Path) -> dict:
    prefix = runtime / "install"
    build_report = runtime / "build-report.json"
    if not build_report.is_file() or json.loads(build_report.read_text()).get("backend_id") != backend_id:
        raise RuntimeError(f"Build the {backend_id} TLS runtime first")
    build_info = json.loads(build_report.read_bytes())
    mixed = build_info["pqc_implementation_policy"] == NATIVE_POLICY
    native = []
    if mixed:
        candidates = [*([] if nist_only else ngcc.algorithms()), *(row for row in nist.algorithms() if row["family"] not in NATIVE_FAMILIES)]
        rows = reference_modules(candidates)
        missing = {row["id"] for row in nist.declarations() if row["family"] not in NATIVE_FAMILIES} - {row["id"] for row in rows}
        if missing:
            raise RuntimeError("Build the NIST shared modules before the native provider: " + ", ".join(sorted(missing)))
        version = build_info["version"].splitlines()[0].split(" (")[0].removeprefix("Tongsuo: ")
        native = [native_algorithm(row, version) for row in nist.declarations() if row["family"] in NATIVE_FAMILIES]
    else:
        rows = selected_algorithms(nist_only)
    if not rows:
        raise RuntimeError("No verified official Reference C modules")
    run = partial(bridge.run, runtime=runtime)
    oqs, provider = export_dependency("liboqs", stage, runtime), export_dependency("oqs-provider", stage, runtime)
    bridge.extend_liboqs(oqs, rows)
    configure_provider(provider, oqs, rows, runtime)
    flags = [
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_INSTALL_PREFIX=" + str(prefix),
        "-DCMAKE_INSTALL_LIBDIR=lib",
        "-DOPENSSL_ROOT_DIR=" + str(prefix),
        "-DOQS_USE_OPENSSL=ON",
        "-DOQS_USE_AES_OPENSSL=ON",
        "-DOQS_USE_SHA2_OPENSSL=ON",
        "-DOQS_USE_SHA3_OPENSSL=ON",
        "-DBUILD_SHARED_LIBS=ON",
        "-DOQS_BUILD_ONLY_LIB=ON",
        "-DOQS_MINIMAL_BUILD=KEM_REFERENCE_MODULES_ONLY",
        "-DOQS_DIST_BUILD=OFF",
        "-DOQS_OPT_TARGET=generic",
        "-DOQS_ENABLE_SHA3_xkcp_low=OFF",
        "-DCMAKE_INSTALL_RPATH=" + str(prefix / "lib"),
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    ]
    run(["cmake", "-S", str(oqs), "-B", str(stage / "build/liboqs"), "-G", "Ninja", *flags], "liboqs-configure")
    run(["cmake", "--build", str(stage / "build/liboqs"), "-j4"], "liboqs-build")
    commands = json.loads((stage / "build/liboqs/compile_commands.json").read_text())
    for entry in commands:
        command, file = entry["command"], entry["file"]
        if re.search(r"-m(?:avx|aes|pclmul|bmi|sse[34])|-march=native|/avx[25]?|\.s$|\.S$", command + " " + file):
            raise RuntimeError("Optimized source unexpectedly entered Reference liboqs")
        if any(part in file for part in ("/src/kem/", "/src/sig/")) and Path(file).name not in {"kem.c", "sig.c"}:
            raise RuntimeError("Bundled algorithm implementation unexpectedly entered Reference liboqs")
    (runtime / "provider-build-report.json").unlink(missing_ok=True)
    run(["cmake", "--install", str(stage / "build/liboqs")], "liboqs-install")
    cmake = provider / "CMakeLists.txt"
    cmake.write_text(cmake.read_text() + f'\ntarget_include_directories(oqsprovider BEFORE PRIVATE "{prefix}/include")\nset_property(TARGET oqsprovider PROPERTY NO_SYSTEM_FROM_IMPORTED TRUE)\n')
    run(
        [
            "cmake",
            "-S",
            str(provider),
            "-B",
            str(stage / "build/provider"),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_INSTALL_PREFIX=" + str(prefix),
            "-DOPENSSL_ROOT_DIR=" + str(prefix),
            "-Dliboqs_DIR=" + str(prefix / "lib/cmake/liboqs"),
            "-DCMAKE_PREFIX_PATH=" + str(prefix),
            "-DCMAKE_INSTALL_RPATH=" + str(prefix / "lib"),
            "-DBUILD_TESTING=OFF",
            "-DOQS_KEM_ENCODERS=ON",
        ],
        "provider-configure",
    )
    run(["cmake", "--build", str(stage / "build/provider"), "-j4"], "provider-build")
    modules = prefix / "lib/ossl-modules"
    modules.mkdir(parents=True, exist_ok=True)
    provider_so = stage / "build/provider/lib" / provider_filename()
    linkage = subprocess.check_output(["ldd", str(provider_so)], text=True, env={"PATH": os.defpath, "LD_LIBRARY_PATH": str(prefix / "lib")})
    require_linkage(linkage, prefix, ("liboqs.so", "libcrypto.so.3"))
    # Replacing the inode allows an existing provider mapping to remain readable.
    temporary_module = modules / (provider_filename() + ".tmp")
    try:
        shutil.copy2(provider_so, temporary_module)
        temporary_module.replace(modules / provider_filename())
    finally:
        temporary_module.unlink(missing_ok=True)
    conf = prefix / "ssl/oqs-provider.cnf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(
        "openssl_conf = openssl_init\n[openssl_init]\nproviders = providers\n[providers]\n"
        "default = default_section\noqsprovider = oqs_section\n[default_section]\nactivate = 1\n"
        "[oqs_section]\nactivate = 1\nmodule = " + str(modules / provider_filename()) + "\n"
    )
    paths = [conf, modules / provider_filename(), prefix / "lib/" / library_name("oqs"), *[Path(row["module"]) for row in rows]]
    implementations = [{**row, "implementation_source": "shared-module", "implementation_version": row.get("source_commit") or "archive " + row["archive_sha256"][:12]} for row in rows] + native
    report = {
        "schema": "tls-reference-provider-1",
        "backend_id": backend_id,
        **oqs_versions(ProviderRuntime(backend_id, prefix)),
        "tls_build_report_sha256": digest(build_report),
        "linkage": linkage,
        "pqc_implementation_policy": build_info["pqc_implementation_policy"],
        "bundled_pqc_algorithms": False,
        "liboqs_flags": flags,
        "build_directory": str(stage),
        "compile_commands_sha256": digest(stage / "build/liboqs/compile_commands.json"),
        "algorithm_ids": [row["id"] for row in implementations],
        "tls_available_ids": [],
        "tls_failures": [],
        "algorithms": implementations,
        "artifacts": {str(path.relative_to(ROOT)): digest(path) for path in paths},
    }
    (runtime / "provider-build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--nist-only", action="store_true")
    result = build(parser.parse_args().nist_only)
    print(json.dumps({"backend_id": result["backend_id"], "algorithm_ids": result["algorithm_ids"]}, indent=2))
