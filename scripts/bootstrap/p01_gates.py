#!/usr/bin/env python3
"""P01 registered checks against the bound, installed runtime (no installs)."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("plan_controller", ROOT / "tools/planctl.py")
ctl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctl)
spec = importlib.util.spec_from_file_location("tls_base", ROOT / "scripts/bootstrap/tls_base.py")
tls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tls)


class Checks:
    def __init__(self):
        self.count = 0
        self.details = {}
        self.artifacts = []
        self.lock = ctl.router.read_json(ROOT / ".plan/environment.lock.json")
        self.binding = ctl.router.read_json(ROOT / ".plan/repo_binding.local.json")
        self.env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "WSL_DISTRO_NAME") if key in os.environ}
        self.env["PATH"] = str(ROOT / ".runtime/tools") + ":" + str(ROOT / ".runtime/tools/node-v24.16.0-linux-x64/bin") + ":/usr/local/bin:/usr/bin:/bin"
        self.env["GIT_CONFIG_NOSYSTEM"] = "1"
        self.env.update(UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never", PYTHONDONTWRITEBYTECODE="1",
                        OPENSSL_CONF=str(ROOT / ".runtime/crypto/install/ssl/oqs-provider.cnf"),
                        OPENSSL_MODULES=str(ROOT / ".runtime/crypto/install/lib/ossl-modules"))

    def check(self, value, message):
        if not value:
            raise AssertionError(message)
        self.count += 1

    def run(self, argv, timeout=120):
        result = subprocess.run([str(arg) for arg in argv], cwd=ROOT, env=self.env,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding="utf-8", timeout=timeout)
        # Framework logs stay private. Its stdout contains no tokens or passwords.
        if result.returncode:
            raise RuntimeError(f"{Path(str(argv[0])).name} exit {result.returncode}: " + result.stderr[-2000:])
        return result

    def save_report(self, label, report):
        run_id = os.environ.get("PLAN_GATE_RUN_ID")
        gate_id = os.environ.get("PLAN_GATE_ID")
        if not run_id or not re.fullmatch(r"[A-Za-z0-9-]+", run_id) or not re.fullmatch(r"P01-G\d\d", gate_id or ""):
            raise RuntimeError("registered controller invocation is required for immutable report storage")
        relative = f".plan/evidence/raw/P01/{run_id}/{gate_id}-{label}.json"
        file = ctl.router.safe_path(ROOT, relative)
        ctl.atomic_json(file, report)
        self.artifacts.append(relative)

    def bound(self):
        self.check(os.name == "posix", "checks require the bound WSL Linux runtime")
        self.check(str(ROOT) == self.binding["runtime_repo_root"] == self.lock["runtime_repo_root"], "runtime repository binding differs")
        self.check(self.run(["wslpath", "-u", self.binding["host_repo_root"]]).stdout.strip() == str(ROOT), "Windows and WSL roots do not identify the same repository")
        self.check(Path(self.run(["git", "rev-parse", "--show-toplevel"]).stdout.strip()).resolve() == ROOT, "Git root differs from bound root")
        self.check(self.lock["project_id"] == ctl.router.read_json(ROOT / ".plan/project.json")["project_id"], "project identity differs")

    def framework_ready(self):
        private = Path(self.binding["runtime_data_root"]) / "framework"
        redis = next(dep for dep in self.lock["dependencies"] if dep["id"] == "redis")
        for path in (ROOT / ".runtime/tools/uv", ROOT / ".runtime/tools/just", ROOT / ".runtime/tools/pnpm",
                     ROOT / ".runtime/tools/node-v24.16.0-linux-x64/bin/node", private / "venv/bin/python",
                     private / f"redis-{redis['tag']}/bin/redis-server"):
            self.check(path.is_file() and os.access(path, os.X_OK), "installed framework executable missing: " + str(path))
        for path in (private / "frontend/node_modules/.modules.yaml", private / "project/.env",
                     private / "data/fastsoyadmin.sqlite3", private / "project/migrations/app_system"):
            self.check(path.exists(), "installed framework state missing; verification cannot install or initialize: " + str(path))
        return private

    def framework(self):
        self.framework_ready()
        self.run([ROOT / ".runtime/tools/just", "--justfile", "scripts/bootstrap/framework/Justfile", "selftest"], timeout=180)
        report = ctl.router.read_json(ROOT / ".runtime/framework/diagnostics.json")
        self.check(report["status"] == "SELFTEST_PASS" and report["startup_selftest"]["exit_code"] == 0, "framework selftest did not pass")
        actual = report["startup_selftest"]["assertions_passed"]
        self.check(type(actual) is int and actual > 0, "framework has no executed assertions")
        self.count += actual
        self.check(report["install"]["lockfiles_unchanged"] is True, "framework changed lockfiles")
        self.details["framework"] = report
        self.save_report("framework", report)

    def native(self):
        report = ctl.router.read_json(ROOT / ".runtime/crypto/build-report.json")
        required = {str(ROOT / path) for path in (
            ".runtime/crypto/install/bin/openssl", ".runtime/crypto/install/lib/libcrypto.so.3",
            ".runtime/crypto/install/lib/libssl.so.3", ".runtime/crypto/install/lib/liboqs.so",
            ".runtime/crypto/install/lib/ossl-modules/oqsprovider.so", ".runtime/crypto/install/bin/curl",
            ".runtime/crypto/install/nginx/sbin/nginx", ".runtime/crypto/examples/oqs-signature-example",
            ".runtime/crypto/install/ssl/oqs-provider.cnf")}
        self.check(required.issubset(report["artifact_sha256"]), "native build report omits a required artifact")
        expected_artifacts = self.lock["native_artifact_sha256"]
        self.check(required.issubset(expected_artifacts) and report["artifact_sha256"] == expected_artifacts, "native artifact report differs from independent environment lock")
        locked = {dep["id"]: dep for dep in self.lock["dependencies"]}
        selection = {dep["id"]: dep for dep in report["source_selection"]}
        for name in ("oqs-demos", "openssl", "liboqs", "oqs-provider", "curl", "nginx"):
            self.check(all(selection[name][field] == locked[name][field] for field in ("url", "commit", "source_archive_sha256", "patch_sha256"))
                       and selection[name].get("tag") == locked[name].get("tag"), "native build source provenance differs from lock: " + name)
            self.check(selection[name]["license_files"] == [entry for entry in locked[name]["license_files"] if entry.get("location") != "project-deliverable"], "native source license provenance differs: " + name)
        for name, digest in expected_artifacts.items():
            path = Path(name)
            path.relative_to(ROOT / ".runtime/crypto")
            self.check(bool(re.fullmatch(r"[0-9a-f]{64}", digest)), "invalid frozen native artifact digest")
            self.check(ctl.router.sha_file(path) == digest, "built crypto artifact digest differs: " + str(path))
        prefix = ROOT / ".runtime/crypto/install"
        example = self.run([ROOT / ".runtime/crypto/examples/oqs-signature-example"])
        current = json.loads(example.stdout)
        for field in ("keygen", "sign", "verify", "negative_verify", "provider_load"):
            self.check(current[field] == "PASS", "real liboqs example failed: " + field)
        self.check(current["algorithm"] == "ML-DSA-65" and current["liboqs_version"] == "0.16.0", "unexpected liboqs algorithm/version")
        self.check(type(current["assertions"]) is int and current["assertions"] > 0, "native example has no executed assertions")
        self.count += current["assertions"]
        openssl = self.run([prefix / "bin/openssl", "version"]).stdout.strip()
        self.check(openssl.startswith("OpenSSL 3.5.9"), "OpenSSL runtime version differs")
        providers = self.run([prefix / "bin/openssl", "list", "-providers", "-verbose"]).stdout
        self.check("oqsprovider" in providers and "0.11.0" in providers and "active" in providers, "project provider did not load")
        linkage = {}
        for binary in (prefix / "bin/curl", prefix / "nginx/sbin/nginx"):
            text = self.run(["ldd", binary]).stdout
            self.check("not found" not in text and str(prefix / "lib/libssl.so.3") in text
                       and str(prefix / "lib/libcrypto.so.3") in text, "TLS executable loaded another OpenSSL")
            linkage[str(binary.relative_to(ROOT))] = text
        self.details["native"] = {"fresh_example": current, "openssl": openssl, "providers": providers, "linkage": linkage}
        self.save_report("native-build", report)

    def tls_guard_checks(self):
        with tempfile.TemporaryDirectory(prefix="pqfin-tls-guards-") as directory:
            boundary = Path(directory).resolve()
            target = boundary / "normal.txt"
            tls.TLSBase.guard_output(target, boundary)
            self.check(not target.exists(), "output guard wrote a file")
            target.symlink_to(boundary / "missing-secret-target")
            try:
                tls.TLSBase.guard_output(target, boundary)
            except RuntimeError:
                self.check(not (boundary / "missing-secret-target").exists(), "dangling symlink target was written")
            else:
                raise AssertionError("dangling output symlink accepted")
            parent = boundary / "linked-parent"
            parent.symlink_to(boundary / "missing-directory", target_is_directory=True)
            try:
                tls.TLSBase.guard_output(parent / "key.pem", boundary)
            except RuntimeError:
                self.check(not (boundary / "missing-directory").exists(), "dangling ancestor target was written")
            else:
                raise AssertionError("dangling output ancestor accepted")
            original = boundary / "original.txt"
            original.write_text("unchanged", encoding="ascii")
            hardlink = boundary / "hardlink.txt"
            os.link(original, hardlink)
            try:
                tls.TLSBase.guard_output(hardlink, boundary)
            except RuntimeError:
                self.check(original.read_text() == "unchanged", "hardlink inode was modified")
            else:
                raise AssertionError("hardlinked output accepted")
        inherited = {key: os.environ.get(key) for key in ("LD_PRELOAD", "LD_AUDIT", "SSLKEYLOGFILE", "https_proxy")}
        try:
            for key in inherited:
                os.environ[key] = "/must-not-be-inherited"
            instance = tls.TLSBase()
            self.check(all(key not in instance.env for key in inherited), "inherited library/proxy/keylog settings escaped cleanup")
        finally:
            for key, value in inherited.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def tls_smoke(self, action="smoke"):
        result = self.run([sys.executable, "-B", "scripts/bootstrap/tls_base.py", action], timeout=120)
        report = json.loads(result.stdout.splitlines()[-1])
        self.check(report["status"] == "PASS" and type(report["skipped"]) is int and report["skipped"] == 0
                   and type(report["assertions"]) is int and report["assertions"] > 0, "TLS smoke lacks executed checks")
        for profile, group in tls.PROFILES.values():
            events = [event for event in report["connections"] if event["profile"] == profile]
            success = [event for event in events if "actual" in event]
            self.check(len(success) == 2 and all(event["actual"]["group"].lower() == group.lower() for event in success), "TLS report omits actual profile/group coverage")
            self.check({event.get("negative") for event in events if event.get("exit_code") == 60} == {"wrong_ca", "wrong_hostname"}, "TLS report omits certificate negative checks")
        self.count += report["assertions"]
        self.details["tls"] = report
        self.save_report("tls", report)
        self.artifacts.extend([".plan/evidence/raw/P01/certificates/ca.pem", ".plan/evidence/raw/P01/certificates/server.pem"])

    def frozen_sources(self):
        self.check(self.lock["status"] == "FROZEN", "environment lock is not finalized")
        self.check(self.lock["container_digest"] is None and self.lock["runtime_kind"] == "wsl", "unexpected container/runtime selection")
        for dependency in self.lock["dependencies"]:
            source = dependency.get("source_directory")
            if source:
                path = ctl.router.safe_path(ROOT, source)
                current = self.run(["git", "-C", path, "rev-parse", "HEAD"]).stdout.strip()
                self.check(current == dependency["commit"] and re.fullmatch(r"[0-9a-f]{40}", current), "dependency commit changed: " + dependency["id"])
                if dependency.get("tag"):
                    peeled = self.run(["git", "-C", path, "rev-parse", "refs/tags/" + dependency["tag"] + "^{commit}"]).stdout.strip()
                    self.check(peeled == current, "dependency tag resolves to another commit")
                if dependency.get("tag_object"):
                    tag_object = self.run(["git", "-C", path, "rev-parse", "refs/tags/" + dependency["tag"]]).stdout.strip()
                    self.check(tag_object == dependency["tag_object"], "dependency annotated tag object differs")
                with tempfile.TemporaryFile() as archive:
                    result = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-C", str(path),
                                             "archive", "--format=tar", current], stdout=archive, stderr=subprocess.PIPE, env=self.env)
                    self.check(result.returncode == 0, "cannot export fixed dependency")
                    archive.seek(0)
                    self.check(hashlib.file_digest(archive, "sha256").hexdigest() == dependency["source_archive_sha256"], "canonical source digest differs: " + dependency["id"])
            else:
                self.check(bool(dependency.get("version") or dependency.get("tag"))
                           and bool(dependency.get("asset_sha256") or dependency.get("asset_integrity")), "tool asset is not frozen: " + dependency["id"])
            for license_record in dependency.get("license_files", []):
                if license_record.get("location") == "project-deliverable":
                    file = ctl.router.safe_path(ROOT, license_record["path"])
                    self.check(ctl.router.sha_file(file) == license_record["sha256"], "license digest differs")
            if dependency.get("patch_path"):
                self.check(ctl.router.sha_file(ctl.router.safe_path(ROOT, dependency["patch_path"])) == dependency["patch_sha256"], "source patch digest differs")
        for name, digest in self.lock["framework_lockfiles"].items():
            self.check(ctl.router.sha_file(ctl.router.safe_path(ROOT, name)) == digest, "framework transitive lockfile changed")
        for name, digest in self.lock["installed_tool_sha256"].items():
            path = Path(name) if name.startswith("/") else ctl.router.safe_path(ROOT, name)
            if name.startswith("/"):
                path.relative_to(Path(self.binding["runtime_data_root"]))
            self.check(ctl.router.sha_file(path) == digest, "installed tool executable differs")
        self.details["frozen_dependencies"] = [dep["id"] for dep in self.lock["dependencies"]]

    def restart(self):
        self.framework_ready()
        service = tls.TLSBase()
        service.check_private(service.key, 0o600)
        before = Path("/proc/1/stat").read_text().rpartition(")")[2].split()[19]
        # Independent listener/session: project stop must leave its PID and socket alive.
        code = "import socket,time; s=socket.socket();s.bind(('127.0.0.1',0));s.listen();print(s.getsockname()[1],flush=True);time.sleep(300)"
        sentinel = subprocess.Popen([sys.executable, "-c", code], cwd="/", env=self.env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, start_new_session=True)
        try:
            port = int(sentinel.stdout.readline())
            identity = tls.TLSBase.process_info(sentinel.pid)
            self.run([ROOT / ".runtime/tools/just", "--justfile", "scripts/bootstrap/framework/Justfile", "stop"])
            service.stop()
            self.check(sentinel.poll() is None and tls.TLSBase.process_info(sentinel.pid) == identity, "independent service was signalled by project stop")
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                self.check(True, "independent service listener survived")
            self.check(Path("/proc/1/stat").read_text().rpartition(")")[2].split()[19] == before, "WSL init identity changed")
            self.framework()
            self.tls_smoke()
            self.check(sentinel.poll() is None and tls.TLSBase.process_info(sentinel.pid) == identity, "independent service was changed by project restart")
            self.details["restart"] = {"independent_listener_preserved": True, "init_preserved": True,
                                       "sentinel_pid": sentinel.pid, "listener_port": port}
        finally:
            # This is our own child process, never a PID read from a port scan.
            if sentinel.poll() is None:
                sentinel.terminate()
            sentinel.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", choices=("P01-G01", "P01-G02", "P01-G03", "P01-G04", "P01-G06"))
    gate = parser.parse_args().gate
    checks = Checks()
    checks.bound()
    if gate == "P01-G01":
        scopes = ctl.router.load_map(ROOT, ctl.INDEX)
        registered = set(scopes["bootstrap"])
        checks.check({"app/__init__.py", "app/core/init_app.py", "pyproject.toml", "uv.lock", "justfile", "web/package.json", "web/pnpm-lock.yaml", "web/src/main.ts"}.issubset(registered), "baseline executable sources/lockfiles omitted from snapshot")
        for paths in scopes.values():
            checks.check(all(ctl.router.safe_path(ROOT, path) != ROOT / "Plan" for path in paths), "Plan was bound as source")
        preflight = ctl.router.read_json(ROOT / ".plan/evidence/raw/P01/preflight.json")
        checks.check(preflight["starting_status_short"] == "", "initial user changes require preservation audit")
        checks.check(checks.run(["git", "diff", "--exit-code", preflight["starting_head"], "--", "Plan"]).returncode == 0, "protected Plan source changed")
        for line in (ROOT / "Plan/SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
            digest, name = line.split(maxsplit=1)
            checks.check(ctl.router.sha_file(ROOT / "Plan" / name.strip()) == digest, "Plan-pack digest differs")
        checks.details["binding"] = {"repo": str(ROOT), "scope_count": len(scopes), "initial_user_changes": []}
        checks.artifacts.extend([".plan/evidence/raw/P01/preflight.json", ".plan/evidence/raw/P01/framework-import-review.json"])
    elif gate == "P01-G02":
        checks.framework()
    elif gate == "P01-G03":
        checks.native()
    elif gate == "P01-G04":
        checks.tls_guard_checks()
        checks.tls_smoke()
    elif gate == "P01-G06":
        checks.frozen_sources()
        checks.restart()
    print(json.dumps({"gate_id": gate, "status": "PASS", "assertions": checks.count, "skipped": 0,
                      "artifacts": sorted(set(checks.artifacts)), "details": checks.details,
                      "known_limits": checks.lock["known_limits"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
