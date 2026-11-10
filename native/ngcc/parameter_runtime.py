"""Isolated, single-attempt EVP and TLS checks for the installed parameter provider."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from native import toolchain as subprocess
from native.tls_reference import handshake
from native.tls_reference.build import ROOT, RUNTIME, digest
from profiles.tls.backends import reference

OUTPUT = ROOT / ".runtime/ngcc-parameters/runtime"
BUDGET = 90
WORKERS = 4


def save(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for attempt in range(11):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 10:
                raise
            time.sleep(0.05)


def slug(identity: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", identity)[:80] + "-" + hashlib.sha256(identity.encode()).hexdigest()[:8]


def secure_directory(directory: Path) -> Path:
    """Use Linux storage when DrvFs silently ignores mkdir/chmod permissions."""
    directory.chmod(0o700)
    if stat.S_IMODE(directory.stat().st_mode) == 0o700:
        return directory.resolve()
    if directory.is_symlink() or directory.resolve().parent != OUTPUT.resolve():
        raise RuntimeError("Private storage relocation is limited to this probe's own output directory")
    if any(path.is_symlink() for path in directory.rglob("*")):
        raise RuntimeError("Unexpected symlink in this probe's private material directory")
    storage = Path(tempfile.mkdtemp(prefix="ngcc-parameter-runtime-"))
    storage.chmod(0o700)
    if stat.S_IMODE(storage.stat().st_mode) != 0o700:
        raise RuntimeError("Linux temporary storage does not enforce private permissions")
    destination = storage / "run"
    # Both absolute targets were checked above; only this run's generated test
    # materials are moved. Existing providers, services and other runs are untouched.
    shutil.move(str(directory), str(destination))
    destination.chmod(0o700)
    for path in destination.rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)
    directory.symlink_to(destination, target_is_directory=True)
    return destination


def tail(path: Path, limit: int = 2 * 1024 * 1024) -> bytes:
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - limit))
        return stream.read(limit)


class CommandFailure(RuntimeError):
    def __init__(self, reason: str, *, timed_out: bool = False) -> None:
        super().__init__(reason)
        self.timed_out = timed_out


class Recorder:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.journal = folder / "commands.jsonl"
        self.deadline = time.monotonic() + BUDGET
        self.sequence = 0

    def event(self, value: dict) -> None:
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False) + "\n")

    def start(self, args: list[str], role: str, **values: object) -> tuple[int, float]:
        self.sequence += 1
        self.event({"event": "start", "sequence": self.sequence, "argv": [str(arg) for arg in args], "role": role, **values})
        return self.sequence, time.monotonic()

    def finish(self, sequence: int, started: float, **values: object) -> None:
        self.event({"event": "end", "sequence": sequence, "elapsed_seconds": round(time.monotonic() - started, 6), **values})

    def run(self, args: list[str], data: bytes | None = None, *, timeout: int = 300, backend: handshake.Backend = handshake.LEGACY_OPENSSL) -> subprocess.CompletedProcess:
        command = [str(backend.prefix() / "bin/openssl"), *args]
        budget = max(0.01, min(float(timeout), self.deadline - time.monotonic()))
        sequence, started = self.start(command, "openssl", timeout_seconds=round(budget, 6))
        stdout = self.folder / f"command-{sequence:02d}.stdout.log"
        stderr = self.folder / f"command-{sequence:02d}.stderr.log"
        try:
            with stdout.open("wb") as out, stderr.open("wb") as err:
                result = subprocess.run(command, input=data, env=backend.environment(), stdout=out, stderr=err, timeout=budget, umask=0o077)
        except subprocess.TimeoutExpired:
            self.finish(sequence, started, exit_code=None, timed_out=True, status="timeout", stdout_log=str(stdout), stderr_log=str(stderr))
            raise CommandFailure("OpenSSL " + args[0] + " exceeded its time budget", timed_out=True) from None
        except OSError as error:
            self.finish(sequence, started, exit_code=None, timed_out=False, status="spawn_error", errno=error.errno)
            raise CommandFailure("OpenSSL " + args[0] + " could not start") from None
        self.finish(sequence, started, exit_code=result.returncode, timed_out=False, status="pass" if result.returncode == 0 else "fail", stdout_log=str(stdout), stderr_log=str(stderr))
        if result.returncode:
            raise CommandFailure(f"OpenSSL {args[0]} exited with code {result.returncode}")
        return subprocess.CompletedProcess(command, result.returncode, tail(stdout), tail(stderr))

    def server(self, args: list[str], **kwargs: object) -> TrackedServer:
        sequence, started = self.start(args, "tls_server", stderr_log=str(getattr(kwargs.get("stderr"), "name", "")))
        try:
            process = subprocess.Popen(args, **kwargs)
        except OSError as error:
            self.finish(sequence, started, exit_code=None, timed_out=False, status="spawn_error", errno=error.errno)
            raise
        return TrackedServer(process, self, sequence, started)


class TrackedServer:
    def __init__(self, process: subprocess.Popen, recorder: Recorder, sequence: int, started: float) -> None:
        self.process, self.recorder = process, recorder
        self.sequence, self.started = sequence, started
        self.finished = False
        self.expected_termination = False

    def poll(self) -> int | None:
        return self.process.poll()

    def terminate(self) -> None:
        self.expected_termination = True
        self.process.terminate()

    def kill(self) -> None:
        self.process.kill()

    def wait(self, timeout: int) -> int:
        result = self.process.wait(timeout=timeout)
        if not self.finished:
            self.recorder.finish(self.sequence, self.started, exit_code=result, timed_out=False, status="terminated_after_probe" if self.expected_termination else "exited")
            self.finished = True
        return result


def commands(folder: Path) -> list[dict]:
    rows: dict[int, dict] = {}
    journal = folder / "commands.jsonl"
    for line in journal.read_text(encoding="utf-8").splitlines() if journal.is_file() else []:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        row = rows.setdefault(event["sequence"], {"sequence": event["sequence"]})
        row.update({key: value for key, value in event.items() if key != "event"})
        row.setdefault("exit_code", None)
        row.setdefault("timed_out", False)
        row.setdefault("status", "running")
    return list(rows.values())


def certificate_copy(row: dict, source: Path, destination: Path) -> None:
    target = destination / row["tls_name"]
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for path in (source / row["tls_name"]).iterdir():
        if path.is_file() and not path.name.startswith("server-"):
            shutil.copy2(path, target / path.name)


def safe_reason(error: Exception) -> str:
    if isinstance(error, CommandFailure):
        return str(error)
    if isinstance(error, OSError):
        return "Probe file or process operation failed (errno " + str(error.errno) + ")"
    text = str(error)
    for prefix in ("Reference TLS probe server exited", "TLS verification or HTTP response missing", "Negotiated TLS group differs from the selected group"):
        if text.startswith(prefix):
            return prefix
    return "Probe failed with " + type(error).__name__ + "; inspect this task's private logs"


def worker(job_file: Path) -> int:
    os.umask(0o077)
    job = json.loads(job_file.read_text(encoding="utf-8"))
    folder, probe = Path(job["directory"]), Path(job["probe_directory"])
    row, baseline = job["row"], job["baseline"]
    recorder = Recorder(folder)
    handshake.run = recorder.run
    # Keep subprocess.run unchanged: only the existing pair() server launcher is
    # replaced so it remains in this worker's process group and is recorded.
    handshake.subprocess = SimpleNamespace(Popen=recorder.server, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired)
    result = {
        "id": row["id"],
        "kind": row["kind"],
        "tls_name": row["tls_name"],
        "evp_status": "not_run",
        "tls_status": "blocked" if row.get("tls_eligible") is False else "not_run",
        "attempts": 1,
        "attempted_handshakes": 0,
        "timed_out": False,
        "directory": str(folder),
        "module_sha256": row.get("module_sha256"),
        "stage": "evp",
    }
    if row.get("tls_eligible") is False:
        result.update(tls_skipped=True, tls_blocked_reason=row.get("blocked_reason") or "Parameter is not eligible for TLS in the installed provider")
    started = time.monotonic()

    def checkpoint() -> None:
        save(folder / "progress.json", result)

    checkpoint()
    try:
        cert_root = folder / "certificates"
        if row["kind"] == "signature":
            if row.get("tls_eligible") is False:
                key, public, message, signature = (folder / filename for filename in ("signature.key", "signature-public.pem", "message.bin", "signature.bin"))
                message.write_bytes(b"NGCC parameter EVP signature roundtrip\n")
                recorder.run(["genpkey", "-algorithm", row["tls_name"], "-out", str(key)])
                recorder.run(["pkey", "-in", str(key), "-pubout", "-out", str(public)])
                recorder.run(["pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(message), "-out", str(signature)])
                recorder.run(["pkeyutl", "-verify", "-pubin", "-rawin", "-inkey", str(public), "-in", str(message), "-sigfile", str(signature)])
                result["evp_checks"] = {"key_generation_and_encoding": True, "public_key_export": True, "message_sign_verify": True, "signature_bytes": signature.stat().st_size}
            else:
                certs = handshake.certificate(row, cert_root, probe if row["id"] == baseline["id"] and not job.get("baseline_prepare") else None)
                certificate_copy(row, cert_root, probe)
                result["evp_checks"] = {"key_generation_and_encoding": True, "pqc_ca_leaf": True, "certificate_signature_verification": True, "ca_hostname_verified": True}
            result["evp_status"] = "pass"
        elif row["kind"] == "kem":
            key, public, ciphertext, encapsulated, decapsulated = (folder / filename for filename in ("kem.key", "kem-public.pem", "ciphertext.bin", "encapsulated.secret", "decapsulated.secret"))
            recorder.run(["genpkey", "-algorithm", row["tls_name"], "-out", str(key)])
            recorder.run(["pkey", "-in", str(key), "-pubout", "-out", str(public)])
            recorder.run(["pkeyutl", "-encap", "-pubin", "-inkey", str(public), "-out", str(ciphertext), "-secret", str(encapsulated)])
            recorder.run(["pkeyutl", "-decap", "-inkey", str(key), "-in", str(ciphertext), "-secret", str(decapsulated)])
            secret = encapsulated.read_bytes()
            if not secret or not hmac.compare_digest(secret, decapsulated.read_bytes()):
                raise CommandFailure("EVP encapsulation and decapsulation secrets differ")
            result["evp_checks"] = {
                "key_generation_and_encoding": True,
                "public_key_export": True,
                "shared_secret_match": True,
                "shared_secret_bytes": len(secret),
                "ciphertext_bytes": ciphertext.stat().st_size,
            }
            result["evp_status"] = "pass"
        else:
            result["evp_status"] = "not_run"
        result["stage"] = "tls"
        checkpoint()
        if row.get("tls_eligible") is False:
            result.update(tls_status="blocked", reason=result["tls_blocked_reason"], stage="complete")
        elif job.get("certificate_only"):
            result["stage"] = "complete"
        else:
            signature = row if row["kind"] == "signature" else baseline
            if row["kind"] != "signature":
                expected = probe / baseline["tls_name"]
                if not all((expected / name).is_file() for name in ("ca.pem", "leaf.pem", "leaf.key")):
                    result["tls_status"] = "blocked"
                    raise CommandFailure("Baseline PQC certificate preparation did not pass")
                certs = handshake.certificate(baseline, cert_root, probe)
            group = "mlkem768" if row["kind"] == "signature" else row["tls_name"]
            result["attempted_handshakes"] = 1
            checkpoint()
            proof = handshake.pair(group, signature, certs, timeout=BUDGET)
            proof["attempted_handshakes"] = 1
            if row["kind"] == "kem":
                proof["kem_id"] = row["id"]
            elif row["kind"] == "hybrid":
                proof["standard"] = "RFC 10024"
            else:
                proof["baseline_kem_id"] = "mlkem768"
            result.update(tls_status="pass", proof=proof, stage="complete")
    except Exception as error:
        phase = result["stage"] if result["stage"] in {"evp", "tls"} else "tls"
        timed_out = isinstance(error, CommandFailure) and error.timed_out
        result["timed_out"] = timed_out
        if result[phase + "_status"] == "not_run":
            result[phase + "_status"] = "blocked" if timed_out else "fail"
        result.update(reason=safe_reason(error), error_type=type(error).__name__)
    result["elapsed_seconds"] = round(time.monotonic() - started, 6)
    result["commands"] = commands(folder)
    checkpoint()
    save(folder / "result.json", result)
    return 0


def kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def probe(ids: list[str] | None = None) -> dict:
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Run native EVP and TLS checks in WSL/Linux")
    os.umask(0o077)
    build_path = RUNTIME / "provider-build-report.json"
    build_hash = digest(build_path)
    rows = json.loads(build_path.read_text(encoding="utf-8"))["algorithms"]
    baseline = next(row for row in rows if row["id"] == "mldsa65")
    if not any(row["id"] == "mlkem768" for row in rows):
        raise RuntimeError("Installed provider does not register baseline mlkem768")
    requested = {identity for item in ids or [] for identity in item.split(",") if identity}
    selected = [row for row in rows if not requested or row["id"] in requested or row["tls_name"] in requested]
    unknown = requested - {value for row in selected for value in (row["id"], row["tls_name"])}
    if unknown:
        raise ValueError("Unknown installed parameter ids: " + ", ".join(sorted(unknown)))
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    OUTPUT.chmod(0o700)
    directory = Path(tempfile.mkdtemp(prefix="probe-", dir=OUTPUT))
    storage = secure_directory(directory)
    certificates = directory / "certificates"
    certificates.mkdir(mode=0o700)
    task_root = directory / "tasks"
    task_root.mkdir(mode=0o700)
    active: dict[int, subprocess.Popen] = {}
    lock = threading.Lock()
    stop = threading.Event()
    records: list[dict] = []
    report = {
        "schema": "ngcc-parameter-runtime-1",
        "handshake_schema": "tls-reference-handshake-1",
        "worker_script_sha256": digest(Path(__file__)),
        "provider_build_sha256": build_hash,
        "probe_directory": str(certificates),
        "runtime_directory": str(directory),
        "runtime_storage_directory": str(storage),
        "private_directory_mode": "0700",
        "workers": WORKERS,
        "timeout_seconds": BUDGET,
        "registered_algorithm_ids": [row["id"] for row in rows],
        "selected_algorithm_ids": [row["id"] for row in selected],
        "results": [],
        "failures": [],
        "parameters": records,
        "retry_failures": [],
        "status": "running",
    }

    def publish() -> None:
        unchanged = report.get("provider_build_unchanged", True)
        report["results"] = [row["proof"] for row in records if row.get("tls_status") == "pass"] if unchanged else []
        report["failures"] = [
            {key: row.get(key) for key in ("id", "kind", "evp_status", "tls_status", "reason", "tls_blocked_reason", "error_type", "timed_out", "exit_code", "directory")}
            for row in records
            if row.get("tls_status") != "pass"
        ]
        report["tls_available_ids"] = sorted(row["id"] for row in records if row["kind"] != "hybrid" and row.get("evp_status") == row.get("tls_status") == "pass") if unchanged else []
        save(directory / "report.json", report)
        save(OUTPUT / "report.json", report)

    def run_job(row: dict, *, baseline_prepare: bool = False, certificate_only: bool = False) -> dict:
        folder = task_root / slug(row["id"])
        folder.mkdir(mode=0o700)
        job = {"row": row, "baseline": baseline, "directory": str(folder), "probe_directory": str(certificates), "baseline_prepare": baseline_prepare, "certificate_only": certificate_only}
        save(folder / "job.json", job)
        result = {
            "id": row["id"],
            "kind": row["kind"],
            "tls_name": row["tls_name"],
            "evp_status": "not_run",
            "tls_status": "blocked" if row.get("tls_eligible") is False else "not_run",
            "directory": str(folder),
            "timed_out": False,
            "attempts": 1,
            "attempted_handshakes": 0,
        }
        process = None
        started = time.monotonic()
        try:
            if stop.is_set():
                raise RuntimeError("Probe run was interrupted")
            with (folder / "worker.stdout.log").open("wb") as stdout, (folder / "worker.stderr.log").open("wb") as stderr:
                with lock:
                    if stop.is_set():
                        raise RuntimeError("Probe run was interrupted")
                    process = subprocess.Popen(
                        [sys.executable, "-m", "native.ngcc.parameter_runtime", "--worker", str(folder / "job.json")], cwd=ROOT, stdout=stdout, stderr=stderr, start_new_session=True, umask=0o077
                    )
                    result.update(worker_pid=process.pid, process_group=process.pid)
                    active[process.pid] = process
                try:
                    process.wait(timeout=BUDGET)
                except subprocess.TimeoutExpired:
                    kill_group(process)
                    process.wait(timeout=5)
                    result.update(timed_out=True, reason="Parameter worker exceeded the 90-second overall budget", error_type="WorkerTimeout")
                evidence = folder / ("result.json" if (folder / "result.json").is_file() else "progress.json")
                if evidence.is_file():
                    result = {
                        **result,
                        **json.loads(evidence.read_text(encoding="utf-8")),
                        **({"timed_out": True, "reason": "Parameter worker exceeded the 90-second overall budget", "error_type": "WorkerTimeout"} if result["timed_out"] else {}),
                    }
                if result["timed_out"]:
                    phase = result.get("stage", "evp") if result.get("stage", "evp") in {"evp", "tls"} else "tls"
                    result[phase + "_status"] = "blocked"
                    result.pop("proof", None)
                elif process.returncode:
                    phase = result.get("stage", "evp") if result.get("stage", "evp") in {"evp", "tls"} else "tls"
                    result[phase + "_status"] = "fail"
                    result.update(reason="Parameter worker exited before completing its evidence", error_type="WorkerExit")
                result["exit_code"] = process.returncode
        except Exception as error:
            result.update(reason=safe_reason(error), error_type=type(error).__name__)
            result["evp_status"] = "fail"
        finally:
            if process is not None:
                kill_group(process)
                process.wait(timeout=5)
                with lock:
                    active.pop(process.pid, None)
        result["commands"] = commands(folder)
        for command in result["commands"]:
            if command["status"] == "running":
                command.update(status="terminated_with_worker", timed_out=result["timed_out"])
        result["worker_elapsed_seconds"] = round(time.monotonic() - started, 6)
        save(folder / "result.json", result)
        return result

    publish()
    executor = None
    try:
        baseline_selected = any(row["id"] == baseline["id"] for row in selected)
        preparation = run_job(baseline, baseline_prepare=True, certificate_only=not baseline_selected)
        report["baseline_certificate"] = preparation
        if baseline_selected:
            records.append(preparation)
        publish()
        jobs = [row for row in selected if row["id"] != baseline["id"]]
        jobs.extend({"id": value[0], "kind": "hybrid", "tls_name": value[0]} for value in reference.HYBRID_GROUPS.values())
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS)
        futures = [executor.submit(run_job, row) for row in jobs]
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            records.append(result)
            publish()
            print(json.dumps({key: result.get(key) for key in ("id", "evp_status", "tls_status", "timed_out", "worker_elapsed_seconds")}), flush=True)
        report["status"] = "complete"
    finally:
        stop.set()
        with lock:
            for process in active.values():
                kill_group(process)
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        report["provider_build_unchanged"] = digest(build_path) == build_hash
        if report["status"] != "complete":
            report["status"] = "interrupted"
        if not report["provider_build_unchanged"]:
            report["status"] = "provider_changed"
        publish()
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", nargs="*", help="Registered ids or TLS names; comma-separated entries are also accepted")
    parser.add_argument("--secure-report", action="store_true", help="Secure the existing probe's generated material directory without running native code")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform not in {"linux", "darwin"}:
        raise RuntimeError("Run native EVP and TLS probes in WSL/Linux")
    if args.secure_report:
        report = json.loads((OUTPUT / "report.json").read_text(encoding="utf-8"))
        directory = Path(report["runtime_directory"])
        report["runtime_storage_directory"] = str(secure_directory(directory))
        report["private_directory_mode"] = "0700"
        save(directory / "report.json", report)
        save(OUTPUT / "report.json", report)
        print(json.dumps({"report": str(OUTPUT / "report.json"), "runtime_storage_directory": report["runtime_storage_directory"], "private_directory_mode": "0700"}))
        return
    if args.worker:
        raise SystemExit(worker(args.worker))
    result = probe(args.ids)
    print(
        json.dumps({"report": str(OUTPUT / "report.json"), "passed_tls": len(result["results"]), "failures": len(result["failures"]), "provider_build_unchanged": result["provider_build_unchanged"]}),
        flush=True,
    )


if __name__ == "__main__":
    main()
