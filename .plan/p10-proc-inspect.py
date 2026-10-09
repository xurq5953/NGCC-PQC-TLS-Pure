"""Read only identity and privilege metadata of the one denied process."""
from pathlib import Path
import hashlib
import json
import os
import subprocess

proc = Path("/proc/433")
status = {}
for line in (proc / "status").read_text().splitlines():
    key, _, value = line.partition(":")
    if key in {"Name", "Uid", "Gid", "NSpid", "CapEff", "Seccomp", "TracerPid", "PPid"}:
        status[key] = value.strip()
out = {"pid": 433, "proc_directory_uid": proc.stat().st_uid, "status": status, "command_sha256": hashlib.sha256((proc / "cmdline").read_bytes()).hexdigest()}
for name in ("exe", "cwd"):
    try:
        out[name] = os.readlink(proc / name)
    except OSError as error:
        out[name + "_error"] = type(error).__name__
result = subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
out["sudo_noninteractive_available"] = result.returncode == 0
print(json.dumps(out))
