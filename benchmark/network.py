"""Fixed three-node leases; privileged operations stay behind one owned helper."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, overload

from native.core.process_control import stop_group
from native.platform_support import IS_MACOS, is_pure_wsl, loader_environment
from profiles.tls import benchmark_gateway as gateway
from profiles.tls.backends import openhitls
from tools.contracts.errors import ContractError
from tools.transport import host
from tools.transport.process import identity, stop_previous_child

from .stage_trace import build_trace
from .store import Store
from .types import NETWORKS, uuid_text

HELPER = Path("/usr/local/libexec/ngcc-pure-network-lab/enter" if is_pure_wsl() else "/usr/local/libexec/ngcc-network-lab/enter")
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
        output, diagnostic = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        stop_group(process, kind="benchmark-network-operation")
        raise ContractError("RECOVERY_REQUIRED", "Controlled network operation exceeded its deadline") from None
    if operation == "capabilities" and not text and process.returncode == 2 and diagnostic.strip() == b'{"error":"STATE_UNAVAILABLE"}':
        return {"available": False, "reason": "STATE_UNAVAILABLE", "topology": "loopback-v1"}
    if process.returncode or len(output) > 1024 * 1024:
        raise ContractError("RECOVERY_REQUIRED", "Controlled network operation failed; owned resources are preserved for inspection")
    return output.decode() if text else json.loads(output)


def capability(*, restore_runtime: bool = False) -> dict:
    if IS_MACOS:
        from .macos_network import capability as native_capability

        return native_capability()
    try:
        facts = call("capabilities")
        reason = facts.get("reason")
        state_unavailable = reason == "STATE_UNAVAILABLE"
        module_unavailable = reason == "NETEM_KERNEL_MODULE_UNAVAILABLE" and facts.get("helper_version") == "network-lab-3"
        if restore_runtime and not facts["available"] and (state_unavailable or module_unavailable):
            facts = prepare_runtime()
        elif state_unavailable:
            return facts
        if facts.get("helper_version") not in {"network-lab-2", "network-lab-3"}:
            return {"available": False, "reason": "NETWORK_HELPER_UPDATE_REQUIRED", "topology": "loopback-v1"}
        return {**facts, "reason": None if facts["available"] else facts.get("reason")}
    except (OSError, ValueError, subprocess.SubprocessError, ContractError):
        return {"available": False, "reason": "OWNED_NETWORK_HELPER_UNAVAILABLE", "topology": "loopback-v1"}


def prepare_runtime() -> dict:
    """Restore the installed fixed boot state through the reviewed helper."""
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
            if host.command_bytes(process.pid) == expected:
                current = identity(process.pid)
                if current and current["uid"] == os.getuid() and current["pgid"] == process.pid:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.01)
    raise ContractError("RECOVERY_REQUIRED", "Namespace curl did not reach its registered unprivileged command")


def create_lease(group_id: str, store: Store, *, namespaced: bool, cancelled: Callable[[], bool] | None = None) -> NamespaceLease:
    if IS_MACOS:
        return MacOSLease(group_id, store, shaped=namespaced, cancelled=cancelled)
    return NamespaceLease(group_id, store, namespaced=namespaced, cancelled=cancelled)


class NamespaceLease:
    def __init__(self, group_id: str, store: Store, *, namespaced: bool = True, cancelled: Callable[[], bool] | None = None) -> None:
        self.group_id, self.store = uuid_text(group_id), store
        self.root = store.group_path(group_id) / "network"
        self.process: subprocess.Popen | None = None
        self.created = False
        self.namespaced = namespaced
        self.shaped = namespaced
        self.topology = "namespaces-v1" if namespaced else "loopback-v1"
        self.server_ip = SERVER_IP if namespaced else "127.0.0.1"
        self.cancelled = cancelled

    def _check_cancelled(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise ContractError("CANCELLED", "Experiment gateway preparation cancelled")

    def start(self, profile_id: str | None = None) -> None:
        if self.namespaced and capability()["available"] is not True:
            raise ContractError("PROFILE_UNVERIFIED", "Real namespace/netem environment is unavailable")
        self.store.directory(self.root)
        configuration = gateway.namespace_configuration(self.group_id, namespaced=self.namespaced, profile_id=profile_id)
        config = self.store.read_json(self.store.group_path(self.group_id) / "config.json")
        backend_id = config.get("draft", {}).get("tls_backend_id")
        config_path = self.root / gateway.config_name(backend_id)
        self.store.write(config_path, configuration)
        is_hitls = backend_id == openhitls.BACKEND_ID
        prefix = gateway.runtime_binary("bin/curl", backend_id).parent.parent
        try:
            build_trace(self.root, prefix, hitls=is_hitls)
        except (OSError, subprocess.SubprocessError) as error:
            # Timing is optional on installations without a compiler or development headers.
            (self.root / "stage-timing.so").unlink(missing_ok=True)
            self.store.write_json(self.root / "stage-timing-status.json", {"available": False, "reason": str(error)})
        if is_hitls:
            from native.tls_hitls.transport import server_command

            config_path.with_suffix(".ready").unlink(missing_ok=True)
            argv = server_command(config_path)
        else:
            argv = [str(gateway.runtime_binary("nginx/sbin/nginx", backend_id)), "-p", str(self.root) + "/", "-c", str(config_path)]
        self.store.write_json(self.root / "server-command.json", {"argv": argv})
        for name in ("error.log", "access.jsonl"):
            if not (self.root / name).exists():
                self.store.write(self.root / name, b"")
        self.store.directory(self.root / "client-body")
        record = {
            "group_id": self.group_id,
            "created": True,
            "closed": False,
            "identity": None,
            "namespaced": self.namespaced,
            "backend_id": backend_id,
            "topology": self.topology,
            "configuration_sha256": hashlib.sha256(configuration).hexdigest(),
        }
        self.store.write_json(self.root / "lease.json", record)
        self.created = True
        if self.namespaced:
            call("create", self.group_id)
        with (self.root / "error.log").open("ab") as output:
            command = [str(HELPER), "server", self.group_id] if self.namespaced else argv
            env = None if self.namespaced else gateway.server_environment(backend_id)
            if env is not None and (self.root / "stage-timing.so").is_file():
                env = loader_environment(env, preload=self.root / "stage-timing.so")
            self.process = subprocess.Popen(command, cwd=gateway.ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True, umask=0o077)
        deadline = time.monotonic() + gateway.GATEWAY_START_TIMEOUT
        while time.monotonic() < deadline:
            self._check_cancelled()
            if self.process.poll() is not None:
                with (self.root / "error.log").open("rb") as log:
                    log.seek(max(0, log.seek(0, os.SEEK_END) - 1200))
                    detail = log.read().decode(errors="replace").strip().splitlines()
                raise ContractError("PROFILE_UNVERIFIED", "TLS 网关启动失败" + (f"：{detail[-1]}" if detail else ""))
            try:
                current = gateway.base._process_info(self.process.pid)
                if is_hitls:
                    cmdline = host.command_bytes(self.process.pid).split(b"\0")[:-1]
                    ready = cmdline == [os.fsencode(arg) for arg in argv] and config_path.with_suffix(".ready").read_text().strip() == str(self.process.pid)
                else:
                    ready = current["exe"] == str(Path(argv[0]).resolve()) and current["command"].startswith("nginx: master process") and str(config_path) in current["command"]
                if ready:
                    current_identity = identity(self.process.pid)
                    if IS_MACOS and current_identity is not None:
                        self.store.write_json(self.root / "lease.json", {**record, "identity": current_identity, "topology": self.topology})
                        return
                    server_inode = Path(f"/proc/{self.process.pid}/ns/net").stat().st_ino
                    if self.namespaced:
                        snapshot = call("status", self.group_id)
                        expected_inode = int(next(row["inode"] for row in snapshot["namespaces"] if row["name"].endswith("-s")))
                    else:
                        expected_inode = Path("/proc/self/ns/net").stat().st_ino
                    if current_identity is not None and server_inode == expected_inode:
                        self.store.write_json(self.root / "lease.json", {**record, "identity": current_identity, "server_namespace_inode": server_inode})
                        return
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        raise ContractError("PROFILE_UNVERIFIED", "Namespace gateway did not reach its owned server namespace")

    def verify_profile(self, profile_id: str) -> dict:
        return gateway.probe(profile_id, group_id=self.group_id, experiment_gateway=self)

    def probe(self, profile_id: str, argv: list[str]) -> subprocess.CompletedProcess:
        command = argv
        if self.namespaced:
            self.store.write_json(self.root / "probe-command.json", {"argv": argv, "profile_id": profile_id})
            command = [str(HELPER), "probe", self.group_id, profile_id]
        child = subprocess.Popen(command, cwd=gateway.ROOT, env=gateway.process_environment(profile_id), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        deadline = time.monotonic() + 120
        try:
            while time.monotonic() < deadline:
                self._check_cancelled()
                try:
                    stdout, stderr = child.communicate(timeout=0.2)
                    return subprocess.CompletedProcess(command, child.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    continue
            raise subprocess.TimeoutExpired(command, 120)
        finally:
            if child.poll() is None:
                stop_group(child, kind="benchmark-tls-probe")

    def apply(self, preset_id: str) -> dict:
        if preset_id not in NETWORKS:
            raise ContractError("PROFILE_UNVERIFIED", "Unknown network preset")
        value = call("apply", self.group_id, preset_id)
        queues = [row for row in value["qdiscs"] if row.get("dev") in {"r0", "r1"} and row.get("kind") == "netem"]
        if value.get("preset") != preset_id or len(queues) != 2 or {row["dev"] for row in queues} != {"r0", "r1"}:
            raise ContractError("PROFILE_UNVERIFIED", "Both real router egress netem queues are required")
        delay, rate, loss = {"local": (0, 0, 0), "delay20": (0.02, 0, 0), "limited": (0.05, 1250000, 0.01)}[preset_id]
        for queue in queues:
            options = queue.get("options", {})
            if (
                not queue.get("root")
                or options.get("limit") != 1000
                or not math.isclose(options.get("delay", {}).get("delay", 0), delay, abs_tol=1e-9)
                or options.get("rate", {}).get("rate", 0) != rate
                or not math.isclose(options.get("loss-random", {}).get("loss", 0), loss, abs_tol=1e-9)
            ):
                raise ContractError("PROFILE_UNVERIFIED", "Actual router queue parameters do not match the selected network preset")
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
            if self.namespaced:
                call("close", self.group_id)
            self.created = False
            self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "created": True, "closed": True, "identity": None})


class MacOSLease(NamespaceLease):
    """Keep the TLS process native and shape its selected loopback ports."""

    def __init__(self, group_id: str, store: Store, *, shaped: bool, cancelled: Callable[[], bool] | None = None) -> None:
        super().__init__(group_id, store, namespaced=False, cancelled=cancelled)
        self.shaped = shaped
        self.topology = "dummynet-loopback-v1" if shaped else "loopback-v1"
        self.network_created = False
        self.network_facts: dict = {}

    def start(self, profile_id: str | None = None) -> None:
        from .macos_network import call as native_call

        if self.shaped:
            config = self.store.read_json(self.store.group_path(self.group_id) / "config.json")
            selected = {profile_id} if profile_id is not None else {case["tls_profile_id"] for case in config["cases"]}
            ports = [row["port"] for row in gateway._selected_profiles(selected, config["draft"].get("tls_backend_id"))]
            # Commit intent before the privileged operation, so recovery can
            # close a partially configured pipe even if no TLS child started.
            self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "closed": False, "identity": None, "topology": self.topology})
            self.network_created = True
            self.network_facts = native_call("create", group_id=self.group_id, ports=ports)
        super().start(profile_id)

    def apply(self, preset_id: str) -> dict:
        from .macos_network import call as native_call

        if not self.shaped or preset_id not in NETWORKS:
            raise ContractError("PROFILE_UNVERIFIED", "Native network preset has no active lease")
        value = native_call("apply", group_id=self.group_id, preset=preset_id)
        expected = {"local": (0, None, 0), "delay20": (20, None, 0), "limited": (50, 10, 1)}[preset_id]
        keys = ("delay_ms_per_direction", "rate_mbit_per_direction", "loss_percent_per_direction")
        if value.get("topology") != self.topology or value.get("preset") != preset_id or tuple(value.get(key) for key in keys) != expected:
            raise ContractError("PROFILE_UNVERIFIED", "Native kernel shaping parameters differ from the selected preset")
        return value

    def curl_command(self, call_id: str, profile_id: str) -> list[str]:
        path = self.store.path("transport", "calls", call_id, "namespace-command.json")
        record = self.store.read_json(path)
        if record["profile_id"] != profile_id:
            raise ContractError("PROFILE_MISMATCH", "Native client profile changed")
        return record["argv"]

    def close(self) -> None:
        from .macos_network import call as native_call

        active = self.created or self.network_created
        if self.process is not None:
            stop_group(self.process, kind="benchmark-macos-nginx")
            self.process = None
        if self.network_created:
            native_call("close", group_id=self.group_id)
            self.network_created = False
        if active:
            self.created = False
            self.store.write_json(self.root / "lease.json", {"group_id": self.group_id, "closed": True, "identity": None, "topology": self.topology})


def recover_group_network(group_id: str) -> None:
    """Called under the existing worker flock before private task cleanup."""
    store = Store()
    path = store.group_path(group_id) / "network/lease.json"
    if not path.exists():
        return
    saved = store.read_json(path)
    if saved.get("closed"):
        return
    if IS_MACOS and saved.get("topology") == "dummynet-loopback-v1":
        from .macos_network import call as native_call

        if saved.get("identity") is not None:
            stop_previous_child(saved)
        elif (path.parent / "server-command.json").exists():
            argv = store.read_json(path.parent / "server-command.json")["argv"]
            executable = str(Path(argv[0]).resolve())
            config = path.parent / gateway.config_name(saved.get("backend_id"))
            for pid in host.pids():
                try:
                    current = host.info(pid)
                    if current["uid"] == os.getuid() and current["exe"] == executable and current["pid"] == current["pgid"] == current["session"] and str(config) in current["command"]:
                        owned = identity(pid)
                        if owned is not None:
                            stop_previous_child({"identity": owned})
                except (OSError, ValueError):
                    continue
        native_call("close", group_id=group_id)
        store.write_json(path, {**saved, "closed": True, "identity": None})
        return
    if saved.get("namespaced") is False:
        if saved.get("identity") is not None:
            stop_previous_child(saved)
        else:
            config = path.parent / gateway.config_name(saved.get("backend_id"))
            argv = store.read_json(path.parent / "server-command.json")["argv"]
            executable = str(Path(argv[0]).resolve())
            for proc in (Path("/proc") / str(pid) for pid in host.pids()):
                if not proc.name.isdecimal():
                    continue
                try:
                    current = gateway.base._process_info(int(proc.name))
                    if current["exe"] == executable and current["pid"] == current["pgid"] == current["session"] and str(config) in current["command"]:
                        owned = identity(current["pid"])
                        if owned is not None:
                            stop_previous_child({"identity": owned})
                except (FileNotFoundError, ProcessLookupError, PermissionError, UnicodeError):
                    continue
        store.write_json(path, {**saved, "closed": True, "identity": None})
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
        expected = process["kind"]
        if Path(f"/proc/{current['pid']}/exe").resolve().name != expected:
            raise ContractError("RECOVERY_REQUIRED", "Registered network child is not its expected unprivileged executable")
        stop_previous_child({"identity": current})
    call("close", group_id)
    store.write_json(path, {**saved, "closed": True, "identity": None})
