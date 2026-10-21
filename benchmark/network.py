"""Fixed three-node leases; privileged operations stay behind one owned helper."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Literal, overload

from native.core.process_control import stop_group
from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError
from tools.transport.process import identity, stop_previous_child

from .store import Store
from .types import NETWORKS, uuid_text

HELPER = Path("/usr/local/libexec/ngcc-network-lab/enter")
SERVER_IP = "10.231.0.6"


@overload
def call(operation: str, *arguments: str, text: Literal[False] = False) -> dict: ...


@overload
def call(operation: str, *arguments: str, text: Literal[True]) -> str: ...


def call(operation: str, *arguments: str, text: bool = False) -> dict | str:
    if operation not in {"prepare-runtime", "capabilities", "create", "apply", "status", "close", "diagnose"}:
        raise ContractError("PROFILE_UNVERIFIED", "Unknown controlled network operation")
    info = HELPER.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != os.getgid() or stat.S_IMODE(info.st_mode) != 0o4750 or info.st_nlink != 1 or HELPER.resolve() != HELPER:
        raise ContractError("PROFILE_UNVERIFIED", "Network helper is not the owned fixed entry")
    process = subprocess.Popen([str(HELPER), operation, *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        output, _diagnostic = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        stop_group(process, kind="benchmark-network-operation")
        raise ContractError("RECOVERY_REQUIRED", "Controlled network operation exceeded its deadline") from None
    if process.returncode or len(output) > 1024 * 1024:
        raise ContractError("RECOVERY_REQUIRED", "Controlled network operation failed; owned resources are preserved for inspection")
    return output.decode() if text else json.loads(output)


def capability() -> dict:
    try:
        facts = call("capabilities")
        return {**facts, "reason": None if facts["available"] else facts.get("reason")}
    except (OSError, ValueError, subprocess.SubprocessError, ContractError):
        return {"available": False, "reason": "OWNED_NETWORK_HELPER_UNAVAILABLE", "topology": "loopback-v1"}


def prepare_runtime() -> dict:
    """Explicit service-start restoration of the installed fixed boot state."""
    facts = call("prepare-runtime")
    if facts.get("available") is not True or facts.get("topology") != "namespaces-v1":
        raise ContractError("PROFILE_UNVERIFIED", "The fixed network runtime did not become available")
    return facts


def presets() -> list[dict]:
    document = json.loads((gateway.ROOT / "profiles/network/presets.json").read_text(encoding="utf-8-sig"))
    expected = [("local", 0, None, 0), ("delay20", 20, None, 0), ("limited", 50, 10, 1)]
    if document.get("topology") != "namespaces-v1" or document.get("mtu") != 1500 or document.get("queue_limit_packets") != 1000:
        raise ContractError("PROFILE_UNVERIFIED", "Fixed network topology configuration changed")
    rows = document.get("presets", [])
    if [tuple(row.get(key) for key in ("id", "delay_ms_per_direction", "rate_mbit_per_direction", "loss_percent_per_direction")) for row in rows] != expected:
        raise ContractError("PROFILE_UNVERIFIED", "Fixed network presets changed")
    return rows


def wait_client_ready(process: subprocess.Popen, argv: list[str]) -> None:
    expected = b"\0".join(os.fsencode(arg) for arg in argv) + b"\0"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return
        try:
            if Path(f"/proc/{process.pid}/cmdline").read_bytes() == expected:
                current = identity(process.pid)
                if current and current["uid"] == os.getuid() and current["pgid"] == process.pid:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.01)
    raise ContractError("RECOVERY_REQUIRED", "Namespace curl did not reach its registered unprivileged command")


class NamespaceLease:
    def __init__(self, group_id: str, store: Store) -> None:
        self.group_id, self.store = uuid_text(group_id), store
        self.root = store.group_path(group_id) / "network"
        self.process: subprocess.Popen | None = None
        self.created = False

    def start(self) -> None:
        if capability()["available"] is not True:
            raise ContractError("PROFILE_UNVERIFIED", "Real namespace/netem environment is unavailable")
        self.store.directory(self.root)
        configuration = gateway.namespace_configuration(self.group_id)
        self.store.write(self.root / "nginx.conf", configuration)
        for name in ("error.log", "access.jsonl"):
            if not (self.root / name).exists():
                self.store.write(self.root / name, b"")
        self.store.directory(self.root / "client-body")
        self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "created": True, "closed": False, "identity": None})
        self.created = True
        call("create", self.group_id)
        self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "created": True, "closed": False, "identity": None})
        with (self.root / "error.log").open("ab") as output:
            self.process = subprocess.Popen([str(HELPER), "server", self.group_id], cwd=gateway.ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True, umask=0o077)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise ContractError("PROFILE_UNVERIFIED", "Namespace gateway exited before readiness")
            try:
                current = gateway.base._process_info(self.process.pid)
                if (
                    current["exe"] == str((gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx").resolve())
                    and current["command"].startswith("nginx: master process")
                    and str(self.root / "nginx.conf") in current["command"]
                ):
                    snapshot = call("status", self.group_id)
                    server = next(row for row in snapshot["namespaces"] if row["name"].endswith("-s"))
                    if Path(f"/proc/{self.process.pid}/ns/net").stat().st_ino == int(server["inode"]):
                        self.store.write_json(
                            self.root / "lease.json",
                            {
                                "group_id": self.group_id,
                                "created": True,
                                "closed": False,
                                "identity": identity(self.process.pid),
                                "server_namespace_inode": server["inode"],
                                "configuration_sha256": hashlib.sha256(configuration).hexdigest(),
                            },
                        )
                        return
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        raise ContractError("PROFILE_UNVERIFIED", "Namespace gateway did not reach its owned server namespace")

    def apply(self, preset_id: str) -> dict:
        if preset_id not in NETWORKS:
            raise ContractError("PROFILE_UNVERIFIED", "Unknown network preset")
        value = call("apply", self.group_id, preset_id)
        queues = [row for row in value["qdiscs"] if row.get("dev") in {"r0", "r1"} and row.get("kind") == "netem"]
        if value.get("preset") != preset_id or len(queues) != 2 or {row["dev"] for row in queues} != {"r0", "r1"}:
            raise ContractError("PROFILE_UNVERIFIED", "Both real router egress netem queues are required")
        observation = {key: value[key] for key in ("group_id", "preset", "namespaces", "mtu", "queue_limit_packets", "topology")}
        observation["qdiscs"] = queues
        return observation

    def curl_command(self, call_id: str, profile_id: str) -> list[str]:
        return [str(HELPER), "curl", self.group_id, call_id, profile_id]

    def close(self) -> None:
        if self.process is not None:
            stop_group(self.process, kind="benchmark-namespace-nginx")
            self.process = None
        if self.created:
            call("close", self.group_id)
            self.created = False
            self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "created": True, "closed": True, "identity": None})


def recover_group_network(group_id: str) -> None:
    """Called under the existing worker flock before private task cleanup."""
    store = Store()
    path = store.group_path(group_id) / "network/lease.json"
    if not path.exists():
        return
    saved = store.read_json(path)
    if saved.get("closed"):
        return
    try:
        facts = call("status", uuid_text(group_id))
    except ContractError:
        if saved.get("identity") is not None:
            raise
        # A partial create is deletable only when the helper's own inode
        # records prove every resource and no process remains in them.
        call("close", uuid_text(group_id))
        store.write_json(path, {**saved, "closed": True})
        return
    namespaces = {row["name"]: int(row["inode"]) for row in facts["namespaces"]}
    for process in facts["processes"]:
        current = identity(process["pid"])
        if current is None:
            continue
        if (
            current["uid"] != os.getuid()
            or current["pid"] != current["pgid"]
            or current["start_time"] != process["start_time"]
            or Path(f"/proc/{current['pid']}/ns/net").stat().st_ino != namespaces[process["namespace"]]
        ):
            raise ContractError("RECOVERY_REQUIRED", "Network child identity changed; refusing signals or namespace deletion")
        expected = "nginx" if process["kind"] == "nginx" else "curl"
        if Path(f"/proc/{current['pid']}/exe").resolve().name != expected:
            raise ContractError("RECOVERY_REQUIRED", "Registered network child is not its expected unprivileged executable")
        stop_previous_child({"identity": current})
    call("close", group_id)
    store.write_json(path, {**saved, "closed": True, "identity": None})
