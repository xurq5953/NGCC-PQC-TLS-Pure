"""Foreground macOS root broker. Changes only its PF anchor and allocated pipes.

Start explicitly with sudo and --uid/--socket. Ctrl+C removes owned rules and
releases only this process's PF enable token. The main PF rules are never loaded.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import signal
import socket
import subprocess
import sys
from pathlib import Path
from uuid import UUID

PRESETS = {"local": (0, "0", "0"), "delay20": (20, "0", "0"), "limited": (50, "10Mbit/s", "0.01")}
QUEUE_LIMIT = 100  # XNU set_fs_parms caps packet-slot queues at 100.


def run(args: list[str], *, text: str | None = None) -> str:
    result = subprocess.run(args, input=text, capture_output=True, text=True, timeout=10, check=False, env={**os.environ, "LC_ALL": "C"})
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Command failed: " + " ".join(args))
    return result.stdout


class Broker:
    def __init__(self, uid: int) -> None:
        self.uid = uid
        self.anchor = f"com.apple/ngcc-pqc-{uid}"
        self.groups: dict[str, dict] = {}
        self.token: str | None = None

    def capabilities(self) -> dict:
        root = run(["/sbin/pfctl", "-s", "dummynet"])
        if not re.search(r'dummynet-anchor\s+"com\.apple/\*"', root):
            raise RuntimeError('Active PF rules must include dummynet-anchor "com.apple/*"; review /etc/pf.conf manually')
        if "lo0" in run(["/sbin/pfctl", "-s", "Interfaces", "-v"]):
            # The actual loopback skip flag is checked below, not inferred from
            # /etc/pf.conf, which may differ from the active kernel rules.
            details = run(["/sbin/pfctl", "-s", "Interfaces", "-v", "-i", "lo0"])
            if re.search(r"\bskip\b", details, re.I):
                raise RuntimeError("PF skips lo0; dummynet loopback measurement is unavailable")
        status = run(["/sbin/pfctl", "-s", "info"])
        if "Status: Enabled" not in status:
            raise RuntimeError("PF is not enabled")
        mtu_match = re.search(r"\bmtu (\d+)", run(["/sbin/ifconfig", "lo0"]))
        if mtu_match is None:
            raise RuntimeError("Cannot read the native loopback MTU")
        mtu = int(mtu_match[1])
        return {"available": True, "reason": None, "topology": "dummynet-loopback-v1", "mtu": mtu, "queue_limit_packets": QUEUE_LIMIT, "anchor": self.anchor}

    def enable(self) -> None:
        if run(["/sbin/pfctl", "-a", self.anchor, "-s", "dummynet"]).strip():
            raise RuntimeError("The project PF anchor still has rules; inspect the previous broker before reusing it")
        # -E returns the reference token on stderr on current macOS.
        result = subprocess.run(["/sbin/pfctl", "-E"], capture_output=True, text=True, timeout=10, check=False)
        match = re.search(r"Token\s*:\s*(\d+)", result.stdout + result.stderr)
        if result.returncode or not match:
            raise RuntimeError("PF did not return an owned enable token: " + result.stderr)
        self.token = match[1]
        self.capabilities()

    def dispatch(self, request: dict) -> dict:
        operation = request["operation"]
        if operation == "capabilities":
            return self.capabilities()
        group_id = request["group_id"]
        if str(UUID(group_id)) != group_id:
            raise ValueError("Invalid experiment group")
        if operation == "create":
            if group_id in self.groups:
                raise ValueError("Group already has a native network lease")
            ports = request["ports"]
            if not isinstance(ports, list) or not ports or len(ports) > 200 or any(type(port) is not int or not 1024 <= port <= 65535 for port in ports):
                raise ValueError("Invalid selected TLS ports")
            if any(set(ports) & set(group["ports"]) for group in self.groups.values()):
                raise ValueError("Selected ports are already shaped by another experiment")
            occupied = set(map(int, re.findall(r"(?m)^0*(\d+):", run(["/sbin/dnctl", "list"]))))
            pair = next((n for n in range(40000, 60000, 2) if n not in occupied and n + 1 not in occupied), None)
            if pair is None:
                raise RuntimeError("No free project dummynet pipe pair")
            self.groups[group_id] = {"ports": sorted(set(ports)), "pipes": [pair, pair + 1], "preset": None}
            return self.apply(group_id, "local")
        if operation == "apply":
            return self.apply(group_id, request["preset"])
        if operation == "status":
            return self.observe(group_id)
        if operation == "close":
            self.close(group_id)
            return {"closed": True}
        raise ValueError("Unknown native network operation")

    def rules(self) -> str:
        lines = []
        for group in self.groups.values():
            ports = ", ".join(map(str, group["ports"]))
            forward, reverse = group["pipes"]
            # Only the output pass is shaped: lo0 also has an input pass.
            lines += [
                f"dummynet out quick on lo0 inet proto tcp from 127.0.0.1 to 127.0.0.1 port {{ {ports} }} pipe {forward}",
                f"dummynet out quick on lo0 inet proto tcp from 127.0.0.1 port {{ {ports} }} to 127.0.0.1 pipe {reverse}",
            ]
        return "\n".join(lines) + "\n"

    def apply(self, group_id: str, preset: str) -> dict:
        delay, bandwidth, loss = PRESETS[preset]
        group = self.groups[group_id]
        for pipe in group["pipes"]:
            run(["/sbin/dnctl", "pipe", str(pipe), "config", "delay", str(delay), "bw", bandwidth, "plr", loss, "queue", str(QUEUE_LIMIT), "noerror"])
        rules = self.rules()
        run(["/sbin/pfctl", "-n", "-a", self.anchor, "-f", "-"], text=rules)
        run(["/sbin/pfctl", "-a", self.anchor, "-f", "-"], text=rules)
        group["preset"] = preset
        return self.observe(group_id)

    def observe(self, group_id: str) -> dict:
        facts = self.capabilities()
        group = self.groups[group_id]
        pipes = [run(["/sbin/dnctl", "pipe", "show", str(pipe)]) for pipe in group["pipes"]]
        rules = run(["/sbin/pfctl", "-a", self.anchor, "-v", "-s", "dummynet"])
        delay, bandwidth, loss = PRESETS[group["preset"] or "local"]
        for number, output in zip(group["pipes"], pipes, strict=True):
            if not re.search(rf"(?m)^0*{number}:.*\b{delay}(?:\.0+)?\s+ms\b", output):
                raise RuntimeError("Kernel dummynet delay differs from the selected preset")
            if not re.search(rf"\b{QUEUE_LIMIT}\s+(?:sl|slots)\b", output):
                raise RuntimeError("Kernel dummynet queue differs from the native 100-slot topology")
            if not re.search(rf"\bpipe\s+{number}\b", rules):
                raise RuntimeError("Selected pipe is not present in the active PF anchor")
            expected_bw = "unlimited" if bandwidth == "0" else "10.000 Mbit/s"
            if expected_bw not in output or (loss != "0" and not re.search(r"plr\s+0\.010000", output)) or (loss == "0" and re.search(r"\bplr\b", output)):
                raise RuntimeError("Kernel dummynet bandwidth/loss differs from the selected preset")
        return {
            **facts,
            "group_id": group_id,
            "preset": group["preset"],
            "ports": group["ports"],
            "pipe_ids": group["pipes"],
            "delay_ms_per_direction": delay,
            "rate_mbit_per_direction": None if bandwidth == "0" else 10,
            "loss_percent_per_direction": float(loss) * 100,
            "kernel_pipes": pipes,
            "kernel_rules": rules,
        }

    def close(self, group_id: str) -> None:
        group = self.groups.get(group_id)
        if group is None:
            return
        # Remove classification first, then only this lease's two pipe IDs.
        remaining = self.groups.pop(group_id)
        try:
            run(["/sbin/pfctl", "-a", self.anchor, "-f", "-"], text=self.rules())
            for pipe in remaining["pipes"]:
                run(["/sbin/dnctl", "pipe", "delete", str(pipe)])
        except BaseException:
            self.groups[group_id] = remaining
            raise

    def cleanup(self) -> None:
        for group_id in list(self.groups):
            self.close(group_id)
        if self.token is not None:
            run(["/sbin/pfctl", "-X", self.token])
            self.token = None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uid", type=int, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() != 0 or args.uid <= 0:
        raise RuntimeError("Start this broker explicitly as root on macOS, for a non-root UID")
    path = args.socket
    if not path.is_absolute() or path.resolve() != path or len(os.fsencode(path)) >= 104 or path.exists() or path.is_symlink():
        raise RuntimeError("Broker socket must be a new canonical path shorter than 104 bytes")
    if path.parent.stat().st_uid != args.uid or path.parent.stat().st_mode & 0o077:
        raise RuntimeError("Broker socket parent must be owned by the target user with mode 0700")
    broker = Broker(args.uid)
    # Socket is owned by the user so its mode 0600 permits the non-root client;
    # clients also verify the broker peer's root UID via getpeereid().
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    bound = False
    try:
        broker.enable()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            bound = True
            os.chown(path, args.uid, -1)
            path.chmod(0o600)
            listener.listen(4)
            print("Native PF/dummynet broker ready", flush=True)
            while True:
                peer, _ = listener.accept()
                with peer:
                    peer.settimeout(10)
                    uid, gid = ctypes.c_uint(), ctypes.c_uint()
                    if ctypes.CDLL(None).getpeereid(peer.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0 or uid.value != args.uid:
                        continue
                    try:
                        with peer.makefile("rb") as stream:
                            raw = stream.readline(65537)
                        if len(raw) > 65536 or not raw.endswith(b"\n"):
                            raise ValueError("Oversized broker request")
                        response = {"ok": True, "result": broker.dispatch(json.loads(raw))}
                    except (KeyError, ValueError, OSError, RuntimeError) as error:
                        response = {"ok": False, "error": str(error)}
                    peer.sendall(json.dumps(response).encode() + b"\n")
    except KeyboardInterrupt:
        pass
    finally:
        broker.cleanup()
        if bound and path.exists():
            path.unlink()


if __name__ == "__main__":
    main()
