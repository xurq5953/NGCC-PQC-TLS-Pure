"""Generate a private liboqs extension and the existing oqs-provider registry.

Only exported copies are edited. Algorithm implementations remain in separately
scoped adapters; this bridge only maps the byte ABI and success conventions.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import yaml

from .registry import PILOT, ROOT, RUNTIME, digest, enabled


def run(args: list[str], log: str, *, cwd: Path = ROOT, env: dict | None = None) -> None:
    logs = RUNTIME / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / (log + ".log")).open("w") as stream:
        result = subprocess.run(args, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
    if result.returncode:
        raise RuntimeError(f"{log} failed ({result.returncode}); see {logs / (log + '.log')}")


def export(name: str) -> Path:
    lock = json.loads((ROOT / ".plan/environment.lock.json").read_text())
    dep = next(row for row in lock["dependencies"] if row["id"] == name)
    archive = subprocess.check_output(["git", "-c", "core.autocrlf=false", "-C", str(ROOT / ".runtime/upstream" / name), "archive", dep["commit"]])
    import hashlib

    if hashlib.sha256(archive).hexdigest() != dep["source_archive_sha256"]:
        raise RuntimeError(f"{name} source does not match environment lock")
    target = RUNTIME / "sources" / name
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(target, filter="data")
    return target


def bridge(row: dict) -> str:
    name = row["tls_name"]
    size = row["sizes"]
    sig = row["kind"] == "signature"
    typ = "SIG" if sig else "KEM"
    identity = row["descriptor_identity"]
    checks = " || ".join(f"a->{key} != {int(value)}" for key, value in size.items())
    checks += " || " + " || ".join(f"strcmp(a->{key}, {json.dumps(value)})" for key, value in identity.items())
    code = f'''
static const ngcc_algorithm_v1 *{name}_a;
static pthread_once_t {name}_once = PTHREAD_ONCE_INIT;
static void {name}_load(void) {{
    void *handle = dlopen({json.dumps(str(PILOT / row["module"]))}, RTLD_NOW | RTLD_LOCAL);
    if (!handle) return;
    ngcc_get_v1_fn get = (ngcc_get_v1_fn)dlsym(handle, "{row["getter"]}");
    const ngcc_algorithm_v1 *a = get ? get() : NULL;
    if (!a || a->abi_version != 1 || a->kind != {1 if sig else 2} || {checks}) {{ dlclose(handle); return; }}
    /* Retain handle for the process lifetime: OQS objects contain callbacks. */
    {name}_a = a;
}}
static OQS_STATUS {name}_keypair(uint8_t *pk, uint8_t *sk) {{
    const ngcc_algorithm_v1 *a = {name}_a;
    return a && a->keypair(pk, a->public_key_bytes, sk, a->secret_key_bytes) == NGCC_OK ? OQS_SUCCESS : OQS_ERROR;
}}
'''
    if sig:
        code += f"""
static OQS_STATUS {name}_sign(uint8_t *s, size_t *n, const uint8_t *m, size_t ml, const uint8_t *sk) {{
    const ngcc_algorithm_v1 *a = {name}_a;
    return a && a->sign(s, a->signature_bytes_max, n, m, ml, sk, a->secret_key_bytes) == NGCC_OK ? OQS_SUCCESS : OQS_ERROR;
}}
static OQS_STATUS {name}_verify(const uint8_t *m, size_t ml, const uint8_t *s, size_t n, const uint8_t *pk) {{
    const ngcc_algorithm_v1 *a = {name}_a;
    return a && a->verify(s, n, m, ml, pk, a->public_key_bytes) == NGCC_OK ? OQS_SUCCESS : OQS_ERROR;
}}
static OQS_STATUS {name}_sign_ctx(uint8_t *s, size_t *n, const uint8_t *m, size_t ml, const uint8_t *ctx, size_t cl, const uint8_t *sk) {{
    (void)ctx;
    return cl ? OQS_ERROR : {name}_sign(s, n, m, ml, sk);
}}
static OQS_STATUS {name}_verify_ctx(const uint8_t *m, size_t ml, const uint8_t *s, size_t n, const uint8_t *ctx, size_t cl, const uint8_t *pk) {{
    (void)ctx;
    return cl ? OQS_ERROR : {name}_verify(m, ml, s, n, pk);
}}
"""
        assign = (
            "o->length_signature = a->signature_bytes_max; "
            f"o->euf_cma = {'true' if row.get('euf_cma', True) else 'false'}; o->sig_with_ctx_support = false; "
            f"o->sign = {name}_sign; o->verify = {name}_verify; "
            f"o->sign_with_ctx_str = {name}_sign_ctx; o->verify_with_ctx_str = {name}_verify_ctx;"
        )
    else:
        code += f"""
static OQS_STATUS {name}_encaps(uint8_t *ct, uint8_t *ss, const uint8_t *pk) {{
    const ngcc_algorithm_v1 *a = {name}_a;
    return a && a->encaps(ct, a->ciphertext_bytes, ss, a->shared_secret_bytes, pk, a->public_key_bytes) == NGCC_OK ? OQS_SUCCESS : OQS_ERROR;
}}
static OQS_STATUS {name}_decaps(uint8_t *ss, const uint8_t *ct, const uint8_t *sk) {{
    const ngcc_algorithm_v1 *a = {name}_a;
    return a && a->decaps(ss, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == NGCC_OK ? OQS_SUCCESS : OQS_ERROR;
}}
"""
        assign = (
            "o->length_ciphertext = a->ciphertext_bytes; o->length_shared_secret = a->shared_secret_bytes; "
            f"o->ind_cca = {'true' if row.get('ind_cca', True) else 'false'}; o->encaps = {name}_encaps; o->decaps = {name}_decaps;"
        )
    code += f'''
static OQS_{typ} *{name}_new(void) {{
    pthread_once(&{name}_once, {name}_load);
    const ngcc_algorithm_v1 *a = {name}_a;
    if (!a) return NULL;
    OQS_{typ} *o = calloc(1, sizeof(*o));
    if (!o) return NULL;
    o->method_name = "{name}"; o->alg_version = a->implementation_id;
    o->claimed_nist_level = {row["oqs_level"]};
    o->length_public_key = a->public_key_bytes; o->length_secret_key = a->secret_key_bytes;
    o->keypair = {name}_keypair;
    {assign}
    return o;
}}
'''
    return code


def extend_liboqs(source: Path, rows: list[dict]) -> None:
    for kind, typ in (("signature", "SIG"), ("kem", "KEM")):
        chosen = [row for row in rows if row["kind"] == kind]
        stem = typ.lower()
        path = source / "src" / stem / (stem + ".c")
        text = path.read_text()
        code = "#include <dlfcn.h>\n#include <pthread.h>\n#include <string.h>\n" + f'#include "{PILOT / "include/ngcc_adapter.h"}"\n'
        code += "\n".join(bridge(row) for row in chosen)
        text = text.replace("#include <oqs/oqs.h>", "#include <oqs/oqs.h>\n" + code)
        array = f"const char *a[OQS_{typ}_algs_length] = {{"
        text = text.replace(array, array + "\n" + "".join(f'        "{row["tls_name"]}",\n' for row in chosen))
        for func, result in (("alg_is_enabled", "1"), ("new", None)):
            pattern = rf"(OQS_API [^\n]*OQS_{typ}_{func}\(const char \*method_name\) {{)"
            lines = "\n".join(f'    if (method_name && !strcasecmp(method_name, "{row["tls_name"]}")) return {result or row["tls_name"] + "_new()"};' for row in chosen)
            text, count = re.subn(pattern, lambda m: m[1] + "\n" + lines, text)
            if count != 1:
                raise RuntimeError("Unexpected liboqs registration source")
        path.write_text(text)
        header = source / "src" / stem / (stem + ".h")
        text = header.read_text()
        text, count = re.subn(rf"(#define OQS_{typ}_algs_length )([^\n]+)", lambda m: m[1] + f"({m[2]} + {len(chosen)})", text)
        if count != 1:
            raise RuntimeError("Unexpected liboqs count declaration")
        text += "\n" + "\n".join(f'#define OQS_{typ}_alg_{r["tls_name"]} "{r["tls_name"]}"\n#define OQS_ENABLE_{typ}_{r["tls_name"]} 1' for r in chosen) + "\n"
        header.write_text(text)
    cmake = source / "src/CMakeLists.txt"
    cmake.write_text(cmake.read_text() + "\ntarget_link_libraries(oqs PRIVATE ${CMAKE_DL_LIBS} pthread)\n")


def configure_provider(provider: Path, oqs: Path, rows: list[dict]) -> None:
    config_path = provider / "oqs-template/generate.yml"
    original = yaml.safe_load(config_path.read_text())
    config = {"kems": [], "sigs": []}
    # Retain the project's baseline algorithms in the extension provider.
    config["kems"] = [r for r in original["kems"] if r["oqs_alg"] == "OQS_KEM_alg_ml_kem_768"]
    config["sigs"] = [
        {**family, "variants": [v for v in family["variants"] if v["oqs_meth"] == "OQS_SIG_alg_ml_dsa_65"]}
        for family in original["sigs"]
        if any(v["oqs_meth"] == "OQS_SIG_alg_ml_dsa_65" for v in family["variants"])
    ]
    for row in rows:
        name, sig = row["tls_name"], row["kind"] == "signature"
        doc = {"name": name, "spec-version": row["archive_sha256"], "nist-round": "NGCC Round 1 (not NIST)", "parameter-sets": [{"name": name, "claimed-nist-level": row["oqs_level"]}]}
        (oqs / "docs/algorithms" / ("sig" if sig else "kem") / (name + ".yml")).write_text(yaml.safe_dump(doc))
        if sig:
            config["sigs"].append({
                "family": name,
                "variants": [
                    {
                        "name": name,
                        "pretty_name": row["family"],
                        "oqs_meth": "OQS_SIG_alg_" + name,
                        "oid": row["experimental_oid"],
                        "code_point": hex(row["code_point"]),
                        "enable": True,
                        "enable_tls": True,
                        "mix_with": [],
                    }
                ],
            })
        else:
            config["kems"].append({
                "family": name,
                "name_group": name,
                "oqs_alg": "OQS_KEM_alg_" + name,
                "oid": row["experimental_oid"],
                "nid": str(row["code_point"]),
                "nid_hybrid": str(0xFEC0 + row["official_rank"]),
                "enable_kem": True,
                "enable_tls": True,
            })
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    env = dict(os.environ, LIBOQS_SRC_DIR=str(oqs))
    run([sys.executable, "oqs-template/generate.py"], "provider-generate", cwd=provider, env=env)
    (RUNTIME / "generated-registry.sha256").write_text(digest(PILOT / "registry.json") + "\n")


def finish_provider() -> dict:
    """Build the generated provider; also permits retrying this last build stage."""
    rows = enabled()
    if (RUNTIME / "generated-registry.sha256").read_text().strip() != digest(PILOT / "registry.json"):
        raise RuntimeError("Registry changed since source generation; run the complete build")
    provider = RUNTIME / "sources/oqs-provider"
    prefix = RUNTIME / "install"
    base = ROOT / ".runtime/crypto/install"
    cmake = provider / "CMakeLists.txt"
    marker = "# NGCC private liboqs header precedence"
    text = cmake.read_text().split(marker)[0]
    text += f'\n{marker}\ntarget_include_directories(oqsprovider BEFORE PRIVATE "{prefix}/include")\nset_property(TARGET oqsprovider PROPERTY NO_SYSTEM_FROM_IMPORTED TRUE)\n'
    cmake.write_text(text)
    run(
        [
            "cmake",
            "-S",
            str(provider),
            "-B",
            str(RUNTIME / "build/provider"),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={prefix}",
            f"-DOPENSSL_ROOT_DIR={base}",
            f"-Dliboqs_DIR={prefix}/lib/cmake/liboqs",
            f"-DCMAKE_PREFIX_PATH={prefix};{base}",
            f"-DCMAKE_INSTALL_RPATH={prefix}/lib;{base}/lib",
            "-DBUILD_TESTING=OFF",
            "-DOQS_KEM_ENCODERS=ON",
        ],
        "provider-configure",
    )
    run(["cmake", "--build", str(RUNTIME / "build/provider"), "-j4"], "provider-build")
    modules = prefix / "lib/ossl-modules"
    modules.mkdir(parents=True, exist_ok=True)
    import shutil

    shutil.copy2(RUNTIME / "build/provider/lib/oqsprovider.so", modules / "oqsprovider.so")
    (RUNTIME / "openssl.cnf").write_text(
        "openssl_conf = ngcc_init\nconfig_diagnostics = 1\n[ngcc_init]\nproviders = provider_sect\n"
        "[provider_sect]\ndefault = default_sect\noqsprovider = oqs_sect\n[default_sect]\nactivate = 1\n"
        f"[oqs_sect]\nmodule = {modules}/oqsprovider.so\nactivate = 1\n"
    )
    artifacts = [RUNTIME / "openssl.cnf", modules / "oqsprovider.so", *(prefix / "lib").glob("liboqs.so.*")]
    report = {
        "schema_version": 1,
        "registry_sha256": digest(PILOT / "registry.json"),
        "algorithms": [r["id"] for r in rows],
        "artifacts": {str(p.relative_to(ROOT)): digest(p) for p in artifacts},
        "baseline_openssl": str(base),
        "algorithm_sources_modified": False,
    }
    (RUNTIME / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def build() -> dict:
    if sys.platform != "linux":
        raise RuntimeError("C builds must run in WSL/Linux")
    rows = enabled()
    if not rows:
        raise RuntimeError("No primitive-verified eligible NGCC adapters")
    for row in rows:
        if digest(PILOT / row["archive"]) != row["archive_sha256"] or digest(PILOT / row["module"]) != row["module_sha256"]:
            raise RuntimeError(f"Source/module drift: {row['id']}")
    oqs, provider = export("liboqs"), export("oqs-provider")
    extend_liboqs(oqs, rows)
    configure_provider(provider, oqs, rows)
    prefix = RUNTIME / "install"
    base = ROOT / ".runtime/crypto/install"
    run(
        [
            "cmake",
            "-S",
            str(oqs),
            "-B",
            str(RUNTIME / "build/liboqs"),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={prefix}",
            "-DCMAKE_INSTALL_LIBDIR=lib",
            f"-DOPENSSL_ROOT_DIR={base}",
            "-DOQS_USE_OPENSSL=ON",
            "-DBUILD_SHARED_LIBS=ON",
            "-DOQS_BUILD_ONLY_LIB=ON",
            "-DOQS_MINIMAL_BUILD=SIG_ml_dsa_65;KEM_ml_kem_768",
            f"-DCMAKE_INSTALL_RPATH={base}/lib",
        ],
        "liboqs-configure",
    )
    run(["cmake", "--build", str(RUNTIME / "build/liboqs"), "-j4"], "liboqs-build")
    run(["cmake", "--install", str(RUNTIME / "build/liboqs")], "liboqs-install")
    return finish_provider()
