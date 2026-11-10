"""A single Linux flock slot; crashed execution is recovered before new work."""

from __future__ import annotations

import fcntl
import hashlib
import os
import stat
import time
from pathlib import Path
from typing import Any

from app.business.pqc.orchestration import runtime_files as files
from native.core.process_control import _live_group
from native.platform_support import IS_MACOS
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError
from tools.transport import host
from tools.transport.process import identity as identity
from tools.transport.process import stop_previous_child as stop_previous_child


def process_workspace(event: dict) -> dict:
    proc = Path("/proc") / str(event["pid"])
    kind = event["kind"]
    if kind == "native":
        workspace = Path(host.info(event["pid"])["cwd"])
        from native.core.launcher import PRIVATE_ROOT

        if workspace.parent != PRIVATE_ROOT or not workspace.name.startswith("task-"):
            raise ContractError("RECOVERY_REQUIRED", "Native child workspace escaped the controlled task root")
    elif kind in {"curl", "openhitls"}:
        argv = host.command_bytes(event["pid"]).split(b"\0")
        workspace = Path(os.fsdecode(argv[argv.index(b"--output") + 1])).parent
        from profiles.tls.gateway import RUNTIME

        if (
            workspace.parent not in {files.RUNS.parent / "transport/calls", RUNTIME.parent / "benchmark/transport/calls"}
            or workspace.resolve() != workspace
            or len(workspace.name) != 32
            or any(c not in "0123456789abcdef" for c in workspace.name)
        ):
            raise ContractError("RECOVERY_REQUIRED", "Curl child workspace escaped the controlled transport root")
    else:
        raise ContractError("RECOVERY_REQUIRED", "Unexpected controlled child kind")
    return dict(kind=kind, path=str(workspace))


def started_child(event: dict, pending: list[dict]) -> tuple[dict, dict] | None:
    """Wait for exec's command line without accepting another process identity."""
    deadline = time.monotonic() + 5
    empty_command = hashlib.sha256(b"").hexdigest()
    original = None
    while True:
        child = identity(event["pid"])
        if child is None:
            return None
        stable = (child["pid"], child["pgid"], child["start_time"], child["uid"])
        if child["pid"] != event["pid"] or child["pgid"] != child["pid"] or child["uid"] != os.getuid():
            raise ContractError("RECOVERY_REQUIRED", "Run child is not an owned new session")
        if original is None:
            original = stable
        elif stable != original:
            raise ContractError("RECOVERY_REQUIRED", "Run child identity changed during exec observation")
        if child["command_sha256"] == empty_command:
            if time.monotonic() >= deadline:
                raise ContractError("RECOVERY_REQUIRED", "Run child exec observation exceeded its bound")
            time.sleep(0.01)
            continue
        matches = [p for p in pending if p["workspace"]["kind"] == event["kind"] and p["command_sha256"] == child["command_sha256"]]
        if len(matches) != 1:
            raise ContractError("RECOVERY_REQUIRED", "Run child does not match one durable prepared command")
        try:
            workspace = process_workspace(event)
        except (FileNotFoundError, ProcessLookupError, ValueError, IndexError):
            if identity(event["pid"]) is None:
                return None
            raise ContractError("RECOVERY_REQUIRED", "Run child descriptor is unavailable") from None
        if workspace != matches[0]["workspace"]:
            raise ContractError("RECOVERY_REQUIRED", "Run child workspace differs from its prepared descriptor")
        after = identity(event["pid"])
        if after is None:
            return None
        if after != child:
            raise ContractError("RECOVERY_REQUIRED", "Run child identity changed while its workspace was observed")
        return child, workspace


def cleanup_workspaces(saved: dict) -> None:
    """Run only after every recorded process group has actually stopped."""
    for entry in saved.get("workspaces", []):
        path = Path(entry["path"])
        if not path.exists():
            continue
        if entry["kind"] == "native":
            from native.core.launcher import _remove_task_workspace

            _remove_task_workspace(path)
        elif entry["kind"] in {"curl", "openhitls"}:
            from profiles.tls.gateway import RUNTIME
            from tools.transport.curl import _cleanup_call_dir

            boundary = RUNTIME.parent / "benchmark" if path.is_relative_to(RUNTIME.parent / "benchmark") else files.RUNS.parent
            _cleanup_call_dir(path, boundary)
            if path.exists():
                raise ContractError("RECOVERY_REQUIRED", "Controlled curl workspace could not be safely removed")
        else:
            raise ContractError("RECOVERY_REQUIRED", "Protected workspace kind is invalid")


def discover_prepared(saved: dict) -> None:
    """Recover a child spawned before its started callback was committed.

    Every prepared argv contains the exclusive random task/call directory.
    Match that exact argv digest, then capture and verify the current full
    process identity; never select children by executable name alone.
    """
    for prepared in saved.get("pending_launches", []):
        matches = []
        for proc in (Path("/proc") / str(pid) for pid in host.pids()):
            if not proc.name.isdecimal():
                continue
            current = identity(int(proc.name))
            inherited_output = False
            if current is not None and current["uid"] == os.getuid():
                try:
                    for fd in (() if IS_MACOS else (proc / "fd").iterdir()):
                        if Path(os.readlink(fd)).parent == Path(prepared["workspace"]["path"]):
                            inherited_output = True
                            break
                except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
                    pass
            if current is not None and current["uid"] == os.getuid() and (current["command_sha256"] == prepared["command_sha256"] or inherited_output):
                # If observed in fork/exec startup, let the fixed child finish
                # establishing its session before attempting group shutdown.
                deadline = time.monotonic() + 5
                while current is not None and current["pid"] != current["pgid"] and time.monotonic() < deadline:
                    time.sleep(0.05)
                    current = identity(current["pid"])
                if current is None:
                    continue
                if current["pid"] != current["pgid"]:
                    raise ContractError("RECOVERY_REQUIRED", "Prepared child is outside its owned process session")
                matches.append(current)
        if len(matches) > 1:
            raise ContractError("RECOVERY_REQUIRED", "Prepared child command is ambiguous")
        if matches and not any(c["identity"] == matches[0] for c in saved["children"]):
            saved["children"].append(dict(identity=matches[0], workspace=prepared["workspace"]))


class SingleWorkerLease:
    def __init__(self):
        self.fd = None
        self.pid = os.getpid()
        self.owner = identity(self.pid)
        self.active_path = files.RUNS / "active-worker.json"
        self.record: dict[str, Any] | None = None
        self.previous: dict[str, Any] | None = None

    def __enter__(self):
        files.directory(files.RUNS)
        path = files.RUNS / "worker.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            os.close(fd)
            raise ContractError("KEY_REF_INVALID", "Worker lease file is not owned private storage")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise ContractError("INVALID_STATE_TRANSITION", "Another worker owns the single execution slot") from None
        self.fd = fd
        try:
            if self.active_path.exists():
                self.previous = load_json(files.read(self.active_path, 65536))
                if not isinstance(self.previous, dict):
                    raise ContractError("RECOVERY_REQUIRED", "Worker recovery record is not an object")
                if identity(self.previous["worker"]["pid"]) == self.previous["worker"]:
                    raise ContractError("RECOVERY_REQUIRED", "Previous worker is still executing; lease cannot be reused")
                if self.previous.get("kind") == "benchmark":
                    from benchmark.network import recover_group_network

                    recover_group_network(self.previous["run_id"])
                discover_prepared(self.previous)
                files.publish_json(self.active_path, self.previous)
                for child in self.previous["children"]:
                    stop_previous_child(child)
                cleanup_workspaces(self.previous)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def require_owned(self) -> None:
        if self.fd is None or os.getpid() != self.pid or identity(self.pid) != self.owner:
            raise ContractError("UNAUTHORIZED", "A current owned worker lease is required")

    def begin(self, run_id: str, *, kind: str = "legacy") -> None:
        self.require_owned()
        if self.previous is not None:
            raise ContractError("RECOVERY_REQUIRED", "Recover the previous Run before executing a new one")
        self.record = dict(worker=self.owner, run_id=run_id, children=[], workspaces=[], pending_launches=[])
        if kind == "benchmark":
            self.record["kind"] = "benchmark"
        elif kind != "legacy":
            raise ContractError("RECOVERY_REQUIRED", "Unknown worker resource kind")
        files.publish_json(self.active_path, self.record)

    def observe(self, event: dict) -> None:
        self.require_owned()
        if self.record is None:
            raise ContractError("RECOVERY_REQUIRED", "Process started without an active Run lease")
        # Repeats may reach 1000. Completed, removed workspaces are no longer
        # recovery obligations; do not grow the owned-process record forever.
        self.record["pending_launches"] = [p for p in self.record["pending_launches"] if Path(p["workspace"]["path"]).exists()]
        referenced = [c["workspace"] for c in self.record["children"]] + [p["workspace"] for p in self.record["pending_launches"]]
        self.record["workspaces"] = [w for w in self.record["workspaces"] if Path(w["path"]).exists() or w in referenced]
        if event["phase"] == "prepared":
            workspace = dict(kind=event["kind"], path=event["workspace"])
            path = Path(workspace["path"])
            from native.core.launcher import PRIVATE_ROOT
            from profiles.tls.gateway import RUNTIME

            if (
                path.resolve() != path
                or (workspace["kind"] == "native" and path.parent != PRIVATE_ROOT)
                or (workspace["kind"] in {"curl", "openhitls"} and path.parent not in {files.RUNS.parent / "transport/calls", RUNTIME.parent / "benchmark/transport/calls"})
            ):
                raise ContractError("RECOVERY_REQUIRED", "Prepared process workspace is outside its controlled root")
            if workspace["kind"] not in {"native", "curl", "openhitls"}:
                raise ContractError("RECOVERY_REQUIRED", "Prepared process kind is unknown")
            self.record["pending_launches"].append(dict(workspace=workspace, command_sha256=event["command_sha256"]))
            if workspace not in self.record["workspaces"]:
                self.record["workspaces"].append(workspace)
        elif event["phase"] == "started":
            observed = started_child(event, self.record["pending_launches"])
            if observed is not None:
                child, workspace = observed
                self.record["children"].append(dict(identity=child, workspace=workspace))
                if workspace not in self.record["workspaces"]:
                    self.record["workspaces"].append(workspace)
                self.record["pending_launches"] = [p for p in self.record["pending_launches"] if p["workspace"] != workspace]
        elif event["phase"] == "reaped":
            self.record["children"] = [c for c in self.record["children"] if c["identity"]["pid"] != event["pid"]]
        files.publish_json(self.active_path, self.record)

    def clear(self) -> None:
        self.require_owned()
        saved = self.record if self.record is not None else self.previous
        if saved is not None and any(_live_group(c["identity"]["pgid"]) for c in saved["children"]):
            raise ContractError("RECOVERY_REQUIRED", "Live Run groups prevent lease release")
        if saved is not None:
            cleanup_workspaces(saved)
        if self.active_path.exists():
            current = load_json(files.read(self.active_path, 65536))
            if current != saved:
                raise ContractError("CONTENT_CONFLICT", "Worker lease record changed")
            self.active_path.unlink()
        self.record = self.previous = None

    def __exit__(self, *exc):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None
