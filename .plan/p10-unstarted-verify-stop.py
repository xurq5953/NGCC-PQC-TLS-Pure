"""Stop this known P10 runner and read-only G01 before any deployment action."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import signal
import time

ROOT = Path(__file__).resolve().parents[1]
PID = 1459358
RAW = ROOT / ".plan/evidence/raw/P10"
LATEST = "20261003T212113-e1c73b621dac"
LOCK = json.loads((ROOT / ".plan/environment.lock.json").read_text())
PYTHON = LOCK["runtime_data_root"] + "/framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12"
EXPECTED = [PYTHON, "-u", "-B", "tools/planctl.py", "verify", "P10"]


def identity() -> dict:
    proc = Path(f"/proc/{PID}")
    text = (proc / "stat").read_text()
    tail = text[text.rfind(")") + 2 :].split()
    command = (proc / "cmdline").read_bytes()
    assert command.rstrip(b"\0").decode().split("\0") == EXPECTED
    assert proc.stat().st_uid == os.getuid() == 1000
    assert (proc / "cwd").resolve() == ROOT
    assert (proc / "exe").resolve() == Path(PYTHON).resolve()
    return {"pid": PID, "ppid": int(tail[1]), "start_ticks": int(tail[19]),
            "uid": os.getuid(), "command_sha256": hashlib.sha256(command).hexdigest(),
            "exe": str((proc / "exe").resolve()), "cwd": str(ROOT)}


before_names = sorted(p.name for p in RAW.iterdir() if p.is_dir())
assert before_names[-1] == LATEST
assert not list((RAW / LATEST).iterdir())
assert not (Path(LOCK["runtime_data_root"]) / "tls-payments/p10-control/ipc.sock").exists()
before = identity()
gate_pids = (1460071, 1460073, 1460094)
parents = (PID, 1460071, 1460073)
gate_snapshots = []
for child_pid, parent_pid in zip(gate_pids, parents):
    proc = Path(f"/proc/{child_pid}")
    stat = (proc / "stat").read_text()
    tail = stat[stat.rfind(")") + 2 :].split()
    argv = (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
    assert int(tail[1]) == parent_pid and proc.stat().st_uid == 1000
    assert (proc / "cwd").resolve() == ROOT
    if child_pid == 1460071:
        assert argv == [str(ROOT / ".runtime/tools/just"), "--justfile", str(ROOT / "deploy/phase1/Justfile"), "gate", "P10-G01"]
    else:
        assert argv[-5:] == ["-B", "-m", "deploy.phase1.gates", "--gate", "P10-G01"]
        assert argv[0] == (str(ROOT / ".runtime/tools/uv") if child_pid == 1460073 else LOCK["runtime_data_root"] + "/framework/venv/bin/python")
    gate_snapshots.append({"pid": child_pid, "stat": stat,
                           "command": (proc / "cmdline").read_bytes(),
                           "exe": (proc / "exe").resolve(), "cwd": (proc / "cwd").resolve()})
assert (Path(f"/proc/{PID}/task/{PID}/children").read_text().strip() == str(gate_pids[0]))
assert not Path(f"/proc/{gate_pids[-1]}/task/{gate_pids[-1]}/children").read_text().strip()
assert identity() == before
assert not list((RAW / LATEST).iterdir())
for target_pid, snapshot in [(PID, None), *reversed(list(zip(gate_pids, gate_snapshots)))]:
    fd = os.pidfd_open(target_pid)
    try:
        if snapshot is None:
            assert identity() == before
        else:
            proc = Path(f"/proc/{target_pid}")
            now_stat = (proc / "stat").read_text()
            old_tail = snapshot["stat"][snapshot["stat"].rfind(")") + 2 :].split()
            now_tail = now_stat[now_stat.rfind(")") + 2 :].split()
            assert old_tail[19] == now_tail[19] and proc.stat().st_uid == 1000
            assert (proc / "cmdline").read_bytes() == snapshot["command"]
            assert (proc / "exe").resolve() == snapshot["exe"] and (proc / "cwd").resolve() == snapshot["cwd"]
        signal.pidfd_send_signal(fd, signal.SIGTERM)
    finally:
        os.close(fd)
    time.sleep(0.05)
for _ in range(100):
    if all(not Path(f"/proc/{target}").exists() for target in (PID, *gate_pids)):
        break
    time.sleep(0.05)
assert all(not Path(f"/proc/{target}").exists() for target in (PID, *gate_pids))
assert sorted(p.name for p in RAW.iterdir() if p.is_dir()) == before_names
record = {"status": "KNOWN_RUNNER_AND_READ_ONLY_G01_STOPPED_BEFORE_G02", "formal_pass": False,
          "reason": "independent static review confirmed the repeated-read response target does not match terminal UI refresh",
          "identity": before, "latest_existing_run": LATEST,
          "gate_directory_retained_empty": True, "gate_processes": list(gate_pids),
          "project_services_started": False}
target = ROOT / ".plan/reviews/P10-unstarted-verify-interruption.json"
assert not target.exists()
target.write_text(json.dumps(record, indent=2) + "\n")
print(json.dumps(record))
