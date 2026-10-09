"""Fixed WSL read-only /proc fallback; no signals, file writes or business reads."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path("/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c")
WSL = Path("/mnt/c/Windows/System32/wsl.exe")
PRIVATE_CWD = (DATA / "native", *(DATA / "tls-payments" / name for name in ("application", "application-p10-main", "application-p10-clean")))
PRIVATE_REFS = (*PRIVATE_CWD, *(DATA / "tls-payments" / name / "worker.lock" for name in ("runs", "runs-p10-main", "runs-p10-clean")))


def _identity(proc: Path) -> tuple[str, int, str]:
    text = (proc / "stat").read_text(encoding="ascii")
    fields = text[text.rfind(")") + 2 :].split()
    command = (proc / "cmdline").read_bytes()
    if len(fields) < 20 or len(command) > 65536:
        raise RuntimeError("fixed proc identity is malformed")
    return fields[19], proc.stat().st_uid, hashlib.sha256(command).hexdigest()


def _within(text: str, boundaries: tuple[Path, ...]) -> bool:
    if text.endswith(" (deleted)"):
        text = text[:-10]
    path = Path(text)
    return path.is_absolute() and any(path.is_relative_to(boundary) for boundary in boundaries)


def _inspect(pid: int) -> dict[str, object]:
    if os.getuid() != 0 or os.geteuid() != 0 or pid <= 1 or Path.cwd().resolve() != ROOT:
        raise RuntimeError("fixed read-only proc inspector binding is invalid")
    proc = Path("/proc") / str(pid)
    first = _identity(proc)
    if first[1] != 1000:
        raise RuntimeError("fixed proc inspector accepts only the project user")
    cwd = os.readlink(proc / "cwd")
    references = []
    with os.scandir(proc / "fd") as descriptors:
        for index, descriptor in enumerate(descriptors):
            if index >= 4096:
                raise RuntimeError("fixed proc descriptor bound exceeded")
            try:
                references.append(os.readlink(descriptor.path))
            except FileNotFoundError:
                continue
    with (proc / "maps").open("r", encoding="utf-8") as source:
        maps = source.read(2 * 1024 * 1024 + 1)
    if len(maps) > 2 * 1024 * 1024:
        raise RuntimeError("fixed proc map bound exceeded")
    for line in maps.splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6:
            references.append(fields[5].replace("\\040", " "))
    if _identity(proc) != first:
        raise RuntimeError("fixed proc identity changed during inspection")
    return {
        "schema": "P10_READ_ONLY_PROC_1",
        "pid": pid,
        "start_time": first[0],
        "uid": first[1],
        "command_sha256": first[2],
        "cwd_is_private": _within(cwd, PRIVATE_CWD),
        "open_private_references": any(_within(value, PRIVATE_REFS) for value in references),
    }


def inspect_protected_process(pid: int) -> dict[str, object]:
    """Read current protected metadata while keeping the caller unprivileged."""
    if os.getuid() != 1000 or os.geteuid() != 1000 or pid <= 1 or not WSL.is_file():
        raise RuntimeError("fixed WSL read-only process inspection is unavailable")
    proc = Path("/proc") / str(pid)
    first = _identity(proc)
    if first[1] != os.getuid():
        raise RuntimeError("protected process is outside the project user")
    result = subprocess.run(
        [str(WSL), "-d", "Ubuntu-24.04", "-u", "root", "--", str(ROOT / ".runtime/tools/just"), "--justfile", str(ROOT / "deploy/phase1/Justfile"), "inspect-proc", str(pid)],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    if result.returncode != 0 or len(result.stdout) > 4096 or len(result.stderr) > 4096:
        raise RuntimeError("fixed read-only process inspection failed")
    value = json.loads(result.stdout)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "pid", "start_time", "uid", "command_sha256", "cwd_is_private", "open_private_references"}
        or value["schema"] != "P10_READ_ONLY_PROC_1"
        or (value["start_time"], value["uid"], value["command_sha256"]) != first
        or value["pid"] != pid
        or type(value["cwd_is_private"]) is not bool
        or type(value["open_private_references"]) is not bool
        or _identity(proc) != first
    ):
        raise RuntimeError("fixed read-only process proof changed identity")
    return value


def main() -> int:
    try:
        if len(sys.argv) != 2 or not sys.argv[1].isdecimal():
            raise RuntimeError("fixed proc inspector requires one integer PID")
        value = _inspect(int(sys.argv[1]))
        print(json.dumps(value, separators=(",", ":")))
        return 0
    except Exception as error:
        print(json.dumps({"status": "BLOCKED", "error_type": type(error).__name__}, separators=(",", ":")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
