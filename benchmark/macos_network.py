"""Native PF/dummynet client; the explicitly started root broker owns rules."""

from __future__ import annotations

import ctypes
import json
import os
import socket
import stat
from pathlib import Path

from native.platform_support import data_root
from tools.contracts.errors import ContractError

TOPOLOGY = "dummynet-loopback-v1"


def socket_path() -> Path:
    return data_root() / "network.sock"


def call(operation: str, **arguments: object) -> dict:
    path = socket_path()
    try:
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise OSError("Network broker socket must be owned mode 0600")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(20)
            peer.connect(str(path))
            uid, gid = ctypes.c_uint(), ctypes.c_uint()
            if ctypes.CDLL(None).getpeereid(peer.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0 or uid.value != 0:
                raise OSError("Network broker peer must be root")
            peer.sendall(json.dumps({"operation": operation, **arguments}).encode() + b"\n")
            output = bytearray()
            while not output.endswith(b"\n") and len(output) <= 1024 * 1024:
                part = peer.recv(65536)
                if not part:
                    break
                output.extend(part)
            value = json.loads(output)
            if not value.get("ok"):
                raise OSError(value.get("error", "Native network operation failed"))
            return value["result"]
    except (OSError, ValueError) as error:
        raise ContractError("PROFILE_UNVERIFIED", "macOS PF/dummynet broker: " + str(error)) from error


def capability() -> dict:
    try:
        return {**call("capabilities"), "helper_version": "macos-dummynet-1", "tls_reference_native": True}
    except ContractError as error:
        return {"available": False, "reason": str(error), "topology": TOPOLOGY}
