"""P10-G03 network-namespace source draft; deliberately not executable.

Preparation only.  This file is outside deploy/phase1 and must not be used as
an acceptance helper.  The fixed release lifecycle and root-owned demo hooks
referenced below do not exist here yet.  No environment variable or caller
argument may select a command, port, path, or process to stop.
"""
from __future__ import annotations

import errno
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading

REPO_ROOT = Path("/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS")
RUNTIME_DATA_ROOT = Path(
    "/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c"
)
INSTANCE_ID = "p10-g03-offline"
INSTANCE_ROOT = RUNTIME_DATA_ROOT / "release" / INSTANCE_ID
SCRIPT_PATH = REPO_ROOT / ".plan/prep/p10-offline/namespace_runner_draft.py"
UNSHARE_BIN = "/usr/bin/unshare"
IP_BIN = "/usr/sbin/ip"
LOCKED_PYTHON = str(RUNTIME_DATA_ROOT / "framework/venv/bin/python")

INTERNAL_CHILD_ARG = "__p10_namespace_child_7bb2e3f4"
PARENT_STOP_PORTS = (20999, 20443, 21443, 19528)
PARENT_PRESERVE_PORTS = (16379, 19999, 19527)
NAMESPACE_PORTS = (16379, 19528, 20443, 20999, 21443)
DIRECT_EXTERNAL_TARGET = ("1.1.1.1", 443)
WALL_TIMEOUT_SECONDS = 1800
PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
)
EXPECTED_ROUTE_DEVICES = {"lo"}
EXPECTED_LINK_NAMES = {"lo"}
EXTERNAL_BLOCKED_ERRNOS = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN}


class NamespaceProofError(RuntimeError):
    """A fixed network-isolation assertion failed."""


def _netns_inode() -> int:
    return os.stat("/proc/self/ns/net").st_ino


def _ip_json(*fixed_args: str) -> list[dict]:
    """Only internal fixed iproute2 argv is allowed; never accepts user input."""
    result = subprocess.run(
        [IP_BIN, "-json", *fixed_args],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
        timeout=5,
    )
    value = json.loads(result.stdout)
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise NamespaceProofError("iproute2 returned a noncanonical observation")
    return value


def _assert_isolated_loopback(parent_inode: int) -> int:
    current_inode = _netns_inode()
    if current_inode == parent_inode:
        raise NamespaceProofError("network namespace inode equals the parent namespace")

    links = _ip_json("link", "show")
    if {row.get("ifname") for row in links} != EXPECTED_LINK_NAMES:
        raise NamespaceProofError("network namespace contains an interface other than lo")
    lo = links[0]
    if "UP" not in lo.get("flags", []):
        raise NamespaceProofError("loopback interface is not UP")

    addresses = _ip_json("address", "show")
    if {row.get("ifname") for row in addresses} != EXPECTED_LINK_NAMES:
        raise NamespaceProofError("address inventory is not loopback-only")

    for family in ("-4", "-6"):
        routes = _ip_json(family, "route", "show", "table", "all")
        for route in routes:
            if route.get("dst") == "default":
                raise NamespaceProofError("default route exists in isolated namespace")
            device = route.get("dev")
            if device is not None and device not in EXPECTED_ROUTE_DEVICES:
                raise NamespaceProofError("route escapes loopback")
    return current_inode


def _assert_tcp_443_blocked() -> None:
    """Direct numeric connect: no resolver, proxy, browser, or HTTP client."""
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    connection.settimeout(3)
    try:
        result = connection.connect_ex(DIRECT_EXTERNAL_TARGET)
    finally:
        connection.close()
    if result == 0 or result not in EXTERNAL_BLOCKED_ERRNOS:
        raise NamespaceProofError("direct external TCP/443 was not rejected by missing network route")


def _assert_loopback_tcp() -> None:
    """Verify local TCP works independently of proxies and DNS."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    port = listener.getsockname()[1]
    errors: list[BaseException] = []

    def accept_one() -> None:
        try:
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(3)
                value = peer.recv(8)
                if value != b"p10-lo":
                    raise NamespaceProofError("loopback probe payload mismatch")
                peer.sendall(b"ok")
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=accept_one, name="p10-fixed-loopback-probe", daemon=False)
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
            client.sendall(b"p10-lo")
            if client.recv(2) != b"ok":
                raise NamespaceProofError("loopback TCP response mismatch")
    finally:
        thread.join(timeout=4)
        listener.close()
    if thread.is_alive() or errors:
        raise NamespaceProofError("loopback TCP probe did not complete") from (errors[0] if errors else None)


def _safe_child_environment(parent_inode: int) -> dict[str, str]:
    # A strict allowlist avoids inherited proxy variables and user credentials.
    return {
        "HOME": str(RUNTIME_DATA_ROOT),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "UV_NO_SYNC": "1",
        "UV_OFFLINE": "1",
        "P10_PARENT_NETNS_INODE": str(parent_inode),
        "P10_FIXED_CHILD_MODE": "namespace-child-v1",
    }


def _load_fixed_hooks():
    """Names are fixed release interfaces; no configurable module/argv hook."""
    lifecycle = importlib.import_module("deploy.phase1.offline_lifecycle")
    demo = importlib.import_module("deploy.phase1.acceptance.offline_demo")
    return lifecycle, demo


def _parent_entry() -> None:
    # A path-invoked script starts with its own directory on sys.path. Resolve
    # the repository module from the one frozen root only when this guarded
    # design path is explicitly entered.
    sys.path.insert(0, str(REPO_ROOT))
    from native.core.process_control import stop_group

    lifecycle, _ = _load_fixed_hooks()
    parent_inode = _netns_inode()
    with lifecycle.release_role_global_lock(INSTANCE_ID):
        preserved = lifecycle.snapshot_preserved_parent_services(PARENT_PRESERVE_PORTS)
        prior_release = lifecycle.snapshot_owned_parent_services(PARENT_STOP_PORTS)
        child = None
        try:
            lifecycle.stop_owned_parent_services(prior_release, only_ports=PARENT_STOP_PORTS)
            lifecycle.assert_parent_ports_closed(PARENT_STOP_PORTS)
            lifecycle.assert_preserved_parent_services(preserved, PARENT_PRESERVE_PORTS)
            child = subprocess.Popen(
                [
                    UNSHARE_BIN,
                    "--user",
                    "--map-root-user",
                    "--net",
                    "--",
                    LOCKED_PYTHON,
                    str(SCRIPT_PATH),
                    INTERNAL_CHILD_ARG,
                ],
                cwd=REPO_ROOT,
                env=_safe_child_environment(parent_inode),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                umask=0o077,
            )
            try:
                child.wait(timeout=WALL_TIMEOUT_SECONDS)
            finally:
                if child.poll() is None:
                    stop_group(child, kind="p10-offline-netns")
            if child.returncode != 0:
                raise RuntimeError("isolated fixed demo exited unsuccessfully")
        finally:
            try:
                # The lifecycle journal binds each child to its netns inode and
                # exact registered argv before any stale child can be stopped.
                lifecycle.stop_registered_namespace_orphans(
                    INSTANCE_ID,
                    launcher=child,
                    parent_netns_inode=parent_inode,
                )
                lifecycle.assert_namespace_resources_absent(
                    INSTANCE_ID,
                    parent_netns_inode=parent_inode,
                )
            finally:
                try:
                    lifecycle.restore_parent_services(prior_release, only_ports=PARENT_STOP_PORTS)
                finally:
                    lifecycle.assert_preserved_parent_services(preserved, PARENT_PRESERVE_PORTS)


def _child_entry() -> None:
    try:
        parent_inode = int(os.environ["P10_PARENT_NETNS_INODE"], 10)
    except (KeyError, ValueError) as error:
        raise NamespaceProofError("fixed parent namespace proof is absent") from error
    if os.environ.get("P10_FIXED_CHILD_MODE") != "namespace-child-v1":
        raise NamespaceProofError("child mode marker is invalid")

    lifecycle, demo = _load_fixed_hooks()
    result = subprocess.run(
        [IP_BIN, "link", "set", "dev", "lo", "up"],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=5,
    )
    del result
    namespace_inode = _assert_isolated_loopback(parent_inode)
    _assert_tcp_443_blocked()
    _assert_loopback_tcp()

    stack = None
    try:
        stack = lifecycle.start_fixed_namespace_stack(
            INSTANCE_ID,
            namespace_inode=namespace_inode,
            ports=NAMESPACE_PORTS,
            private_redis_only=True,
        )
        lifecycle.assert_namespace_stack_ready(stack, namespace_inode)
        _assert_isolated_loopback(parent_inode)
        _assert_tcp_443_blocked()
        # Root owns this browser/UI scenario. It must use the ordinary signed-in
        # browser path, real fixed control API, worker, curl/Nginx/TLS and ORM.
        demo.run_complete_offline_browser_demo()
    finally:
        if stack is not None:
            lifecycle.stop_fixed_namespace_stack(stack, namespace_inode)
            lifecycle.assert_namespace_resources_absent(INSTANCE_ID, namespace_inode=namespace_inode)


def main() -> None:
    # This permanent guard is intentional: the hooks are only a design
    # contract, not reviewed release code and not safe to execute as-is.
    raise SystemExit("PREPARATION_ONLY: P10 network-namespace helper draft is not runnable")


if __name__ == "__main__":
    main()
