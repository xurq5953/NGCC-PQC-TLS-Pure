"""Apple Silicon source migration, build and explicit target-machine acceptance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from native.platform_support import LOCAL, PROJECT_ID, ROOT, cache_root, data_root, environment_lock, library_name, require_native_host, save_json


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_revision() -> str:
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, text=True).splitlines()
    selected = sorted(set(name for name in names if not name.startswith((".plan/", "ngcc-pilot/reports/")) and not name.endswith(("result.json", "registry.json"))))
    return hashlib.sha256("\n".join(name + ":" + digest(ROOT / name) for name in selected if (ROOT / name).is_file()).encode()).hexdigest()


def prepare() -> None:
    require_native_host()
    if sys.platform != "darwin":
        raise RuntimeError("Prepare the independent binding on the target Apple Silicon Mac")
    os.umask(0o077)
    for path in (LOCAL, data_root(), cache_root(), data_root() / "native"):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.resolve() != path or path.is_symlink() or path.stat().st_uid != os.getuid():
            raise RuntimeError(f"Noncanonical local runtime directory: {path}")
        path.chmod(0o700)
    path = environment_lock()
    if path.exists():
        lock = json.loads(path.read_text())
        if lock["runtime_repo_root"] != str(ROOT) or lock["runtime_data_root"] != str(data_root()):
            raise RuntimeError("Existing Mac binding belongs to another checkout or user")
    else:
        frozen = json.loads((ROOT / ".plan/environment.lock.json").read_text())
        # Carry only source identity. No old binary hashes, PID records, TLS
        # proofs or runtime qualification may become a target-machine fact.
        lock = {
            "project_id": PROJECT_ID,
            "status": "SOURCE_LOCKED",
            "runtime_kind": "macos-arm64",
            "runtime_repo_root": str(ROOT),
            "runtime_data_root": str(data_root()),
            "runtime_build_root": str(cache_root()),
            "dependencies": [row for row in frozen["dependencies"] if row["id"] in {"openssl", "liboqs", "oqs-provider", "curl", "nginx", "pqmagic"}],
            "source_lock_sha256": digest(ROOT / ".plan/environment.lock.json"),
            "native_artifact_sha256": {},
        }
        save_json(path, lock)
    save_json(LOCAL / "repo_binding.local.json", {key: lock[key] for key in ("project_id", "runtime_kind", "runtime_repo_root", "runtime_data_root", "runtime_build_root")})
    save_json(LOCAL / "source-manifest.json", {"source_sha256": source_revision()})
    expected = LOCAL / "expected-inventory.json"
    if not expected.exists():
        save_json(
            expected,
            {
                "meaning": "Source-machine requirements, not target-machine qualification",
                "registries": {name: json.loads((ROOT / name).read_text())["algorithms"] for name in ("ngcc-pilot/registry.json", "ngcc-pilot/parameter-registry.json", "native/nist/registry.json")},
            },
        )
    print("Prepared native macOS binding:", path)


def environment() -> dict[str, str]:
    env = dict(os.environ, PYTHONPATH=str(ROOT), NGCC_PARAMETER_REBUILD="1", NGCC_PARAMETER_FORCE="1", NGCC_REDIS_BINARY=shutil.which("redis-server") or "redis-server")
    coreutils = Path("/opt/homebrew/opt/coreutils/libexec/gnubin")
    if coreutils.exists():
        env["PATH"] = str(coreutils) + os.pathsep + env.get("PATH", os.defpath)
    return env


def run(argv: list[str], *, cwd: Path = ROOT, env: dict | None = None) -> None:
    subprocess.run(argv, cwd=cwd, env=environment() if env is None else env, check=True)


def fetch_dependencies() -> None:
    lock = json.loads(environment_lock().read_text())
    for row in lock["dependencies"]:
        if row["id"] not in {"openssl", "liboqs", "oqs-provider", "curl", "nginx", "pqmagic"}:
            continue
        checkout = ROOT / row["source_directory"]
        if not (checkout / ".git").exists():
            checkout.mkdir(parents=True, exist_ok=True)
            if any(checkout.iterdir()):
                raise RuntimeError(f"Source checkout is not an empty Git repository: {checkout}")
            run(["git", "init", str(checkout)])
            run(["git", "-C", str(checkout), "fetch", "--depth=1", row["url"], row["commit"]])
            run(["git", "-C", str(checkout), "checkout", "--detach", "FETCH_HEAD"])
        archive = subprocess.check_output(["git", "-c", "core.autocrlf=false", "-C", str(checkout), "archive", row["commit"]])
        if hashlib.sha256(archive).hexdigest() != row["source_archive_sha256"]:
            raise RuntimeError("Pinned source archive differs: " + row["id"])


def baseline_dependencies() -> None:
    from native.ngcc.build import configure_provider
    from native.tls_reference.build import run as execute
    from native.tls_reference.transport_build import build_transport, export

    prefix = ROOT / ".runtime/crypto/install"
    runtime = prefix.parent
    runtime.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ngcc-macos-base-") as temporary:
        stage = Path(temporary)
        source = export("openssl", runtime, stage)
        execute(
            ["perl", "Configure", "darwin64-arm64-cc", "shared", "no-tests", "--prefix=" + str(prefix), "--openssldir=" + str(prefix / "ssl"), "--libdir=lib"],
            "openssl-configure",
            source,
            runtime=runtime,
        )
        execute(["make", "-j4"], "openssl-build", source, runtime=runtime)
        execute(["make", "install_sw"], "openssl-install", source, runtime=runtime)
        oqs, provider = export("liboqs", runtime, stage), export("oqs-provider", runtime, stage)
        configure_provider(provider, oqs, [])
        for name, src, flags in (
            ("liboqs", oqs, ["-DOQS_USE_OPENSSL=ON", "-DOQS_BUILD_ONLY_LIB=ON", "-DOQS_DIST_BUILD=ON", "-DOQS_MINIMAL_BUILD=SIG_ml_dsa_65;KEM_ml_kem_768"]),
            ("oqs-provider", provider, ["-DBUILD_TESTING=OFF", "-Dliboqs_DIR=" + str(prefix / "lib/cmake/liboqs")]),
        ):
            build = stage / (name + "-build")
            execute(
                [
                    "cmake",
                    "-S",
                    str(src),
                    "-B",
                    str(build),
                    "-G",
                    "Ninja",
                    "-DCMAKE_BUILD_TYPE=Release",
                    "-DCMAKE_INSTALL_PREFIX=" + str(prefix),
                    "-DCMAKE_INSTALL_LIBDIR=lib",
                    "-DCMAKE_PREFIX_PATH=" + str(prefix),
                    "-DOPENSSL_ROOT_DIR=" + str(prefix),
                    "-DBUILD_SHARED_LIBS=ON",
                    "-DCMAKE_INSTALL_RPATH=" + str(prefix / "lib"),
                    *flags,
                ],
                name + "-configure",
                ROOT,
                runtime=runtime,
            )
            execute(["cmake", "--build", str(build), "-j4"], name + "-build", ROOT, runtime=runtime)
            execute(["cmake", "--install", str(build)], name + "-install", ROOT, runtime=runtime)
        config = prefix / "ssl/oqs-provider.cnf"
        config.write_text(
            "openssl_conf = init\n[init]\nproviders = providers\n[providers]\ndefault = default_config\noqsprovider = oqs_config\n[default_config]\nactivate = 1\n[oqs_config]\nactivate = 1\n"
        )
        save_json(
            runtime / "build-report.json",
            {"platform": "macos-arm64", "artifacts": {str(path): digest(path) for path in (prefix / "lib" / library_name("crypto", 3), prefix / "lib" / library_name("ssl", 3))}},
        )
        build_transport("baseline", prefix, stage / "transport")
    lock = json.loads(environment_lock().read_text())
    binaries = [prefix / "bin/openssl", prefix / "bin/curl", prefix / "nginx/sbin/nginx"]
    from native.platform_support import assert_native_binary

    for path in [*binaries, *(prefix / "lib").rglob("*.dylib")]:
        assert_native_binary(path)
    lock.update(
        status="FROZEN",
        native_artifact_sha256={str(path): digest(path) for path in [*binaries, *(prefix / "lib").rglob("*.dylib"), config]},
        native_build={"install_prefix": str(prefix), "nginx": {"path": str(binaries[2])}},
        platform="macos-arm64",
    )
    save_json(environment_lock(), lock)
    certificates()


def certificates() -> None:
    root = data_root() / "tls-base"
    root.mkdir(mode=0o700, exist_ok=True)
    lock = json.loads(environment_lock().read_text())
    if lock.get("local_certificates"):
        if any(digest(root / name) != value for name, value in lock["local_certificates"].items()):
            raise RuntimeError("Local certificate changed; refusing implicit regeneration")
        return
    if any(root.iterdir()):
        raise RuntimeError("Partial local certificate state; preserve it for inspection")
    binary = ROOT / ".runtime/crypto/install/bin/openssl"
    run([
        str(binary),
        "req",
        "-x509",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:P-256",
        "-nodes",
        "-keyout",
        str(root / "ca.key"),
        "-out",
        str(root / "ca.pem"),
        "-subj",
        "/CN=NGCC macOS Local CA",
        "-days",
        "3650",
    ])
    run([str(binary), "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", str(root / "server.key"), "-out", str(root / "server.csr"), "-subj", "/CN=localhost"])
    extensions = root / "server.ext"
    extensions.write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n")
    run([
        str(binary),
        "x509",
        "-req",
        "-in",
        str(root / "server.csr"),
        "-CA",
        str(root / "ca.pem"),
        "-CAkey",
        str(root / "ca.key"),
        "-CAcreateserial",
        "-out",
        str(root / "server.pem"),
        "-days",
        "3650",
        "-extfile",
        str(extensions),
    ])
    for path in root.iterdir():
        path.chmod(0o600)
    lock["local_certificates"] = {name: digest(root / name) for name in ("ca.pem", "server.pem")}
    save_json(environment_lock(), lock)


def build_steps() -> list[list[str]]:
    py = sys.executable
    registry = json.loads((ROOT / "ngcc-pilot/registry.json").read_text())["algorithms"]
    recipes = list(dict.fromkeys(row["build_recipe"] for row in registry if row.get("build_recipe")))
    return [
        ["bash", "ngcc-pilot/adapters/more_signatures/gmp.sh"],
        ["bash", "native/nist/acquire.sh"],
        [py, "native/nist/build.py"],
        *[[py, "ngcc-pilot/" + recipe] for recipe in recipes],
        [py, "-m", "native.ngcc.manage", "collect"],
        [py, "-m", "native.ngcc.parameters", "build"],
        [py, "-m", "native.core.build"],
        [py, "-m", "native.ngcc.build_native"],
        *[[py, "-m", "native.tls_reference.nist_runtime", backend, action] for backend in ("oqs-reference", "tongsuo") for action in ("build", "provider", "transport")],
        *[[py, "-m", "native.tls_hitls.build", action] for action in ("library", "provider")],
        [py, "-m", "native.tls_hitls.transport_build"],
    ]


def verify_steps() -> list[list[str]]:
    py = sys.executable
    return [
        *[[str(cache_root() / build / name)] for build in ("native", "native-asan") for name in ("pqfin-parser-test", "pqfin-openssl-test", "pqfin-liboqs-test", "pqfin-aigis-test", "pqfin-kem-test")],
        [py, "tests/native/core/gates.py", "--case", "all"],
        *[[py, "-m", "native.tls_reference.nist_runtime", backend, "verify"] for backend in ("oqs-reference", "tongsuo")],
        [py, "-m", "native.tls_hitls.verify"],
        [py, "-m", "tests.benchmark.tls_backend_matrix"],
        [py, "-m", "pytest", "tests/", "native/tls_reference/test_reference.py", "-q"],
        ["pnpm", "--dir", "web", "typecheck"],
        ["pnpm", "--dir", "web", "test"],
        ["pnpm", "--dir", "web", "build"],
    ]


def audit_inventory() -> None:
    from native.platform_support import assert_native_binary

    expected = json.loads((LOCAL / "expected-inventory.json").read_text())["registries"]
    observations, failures = [], []
    for name, required in expected.items():
        current = {row["id"]: row for row in json.loads((ROOT / name).read_text())["algorithms"]}
        for declaration in required:
            needed = declaration.get("native_available") or declaration.get("tls_eligible") or declaration.get("primitive_status") == "pass" or declaration.get("adaptation_status") == "pass"
            if not needed:
                continue
            row = current.get(declaration["id"], {})
            module = Path(row.get("module", "missing"))
            if not module.is_absolute():
                module = ROOT / "ngcc-pilot" / module
            try:
                if digest(module) != row.get("module_sha256"):
                    raise RuntimeError("Module is missing or differs from current build evidence")
                assert_native_binary(module)
                if row.get("primitive_status") != "pass" and row.get("adaptation_status") != "pass" and not row.get("native_available"):
                    raise RuntimeError("Adapter has not passed its declared build/primitive qualification")
                observations.append({"registry": name, "id": row["id"], "status": "native-module-built", "module_sha256": row["module_sha256"]})
            except (OSError, RuntimeError) as error:
                failures.append({"registry": name, "id": declaration["id"], "error": str(error)})
    save_json(LOCAL / "inventory-coverage.json", {"platform": "macos-arm64", "observations": observations, "failures": failures})
    if failures:
        raise RuntimeError(f"{len(failures)} previously available records lack a native Mac module; see {LOCAL / 'inventory-coverage.json'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "prepare", "build", "verify", "network", "init", "serve"))
    args = parser.parse_args()
    if args.action == "plan":
        print(
            json.dumps(
                {"platform": "macos-arm64", "hardware_validation": "pending", "build_includes_adapter_selfchecks": True, "build": build_steps(), "verify": verify_steps()}, ensure_ascii=False, indent=2
            )
        )
        return
    require_native_host()
    if sys.platform != "darwin":
        raise RuntimeError("Execute this action on the target Apple Silicon Mac")
    os.umask(0o077)
    if args.action == "prepare":
        prepare()
    elif args.action == "build":
        prepare()
        fetch_dependencies()
        baseline_dependencies()
        run([sys.executable, "-m", "native.ngcc.manage", "fetch"])
        outcomes = []
        for command in build_steps():
            try:
                run(command)
                outcomes.append({"command": command, "status": "pass"})
            except subprocess.CalledProcessError as error:
                outcomes.append({"command": command, "status": "failed", "exit_code": error.returncode})
                save_json(LOCAL / "build-results.json", {"platform": "macos-arm64", "steps": outcomes})
                raise
        save_json(LOCAL / "build-results.json", {"platform": "macos-arm64", "steps": outcomes})
        audit_inventory()
        save_json(LOCAL / "source-manifest.json", {"source_sha256": source_revision()})
    elif args.action == "verify":
        from deploy.portable import runtime

        runtime.initialize_files()
        runtime.configure()
        outcomes = []
        for command in verify_steps():
            result = subprocess.run(command, cwd=ROOT, env=environment(), check=False)
            outcomes.append({"command": command, "exit_code": result.returncode})
        save_json(LOCAL / "test-results.json", {"platform": "macos-arm64", "steps": outcomes})
        raise SystemExit(int(any(row["exit_code"] for row in outcomes)))
    elif args.action == "network":
        run(["sudo", sys.executable, str(ROOT / "scripts/macos/network_broker.py"), "--uid", str(os.getuid()), "--socket", str(data_root() / "network.sock")])
    else:
        import resource

        from deploy.portable import runtime

        os.environ.update(environment())
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        requested = max(soft, 4096)
        if hard != resource.RLIM_INFINITY and requested > hard:
            raise RuntimeError("The native demo needs a file-descriptor limit of at least 4096")
        resource.setrlimit(resource.RLIMIT_NOFILE, (requested, hard))
        runtime.initialize_files()
        if args.action == "init":
            print("Prepared private settings. The first serve creates the fresh ORM schema after starting Redis.")
        else:
            runtime.serve()


if __name__ == "__main__":
    main()
