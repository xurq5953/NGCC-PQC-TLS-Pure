"""Read-only observation of the next fixed owned G05 curl timeout stimulus."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from worker.pqc import runtime
runtime.configure()
from worker.pqc.lease import identity
from app.business.pqc.orchestration import runtime_files as files
from tools.contracts.canonical_encoding import load_json

claim = json.loads((ROOT / ".plan/claims/measurement.lock/owner.json").read_text(encoding="utf-8"))
assert claim["agent_session"] == "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4" and claim["plan_id"] == "P07"
start_wall = datetime.fromisoformat(claim["started_at"]).timestamp()
deadline = time.monotonic() + 450
output = {"diagnostic_only": True, "read_only": True, "no_signals": True,
          "started_at": datetime.now(timezone.utc).isoformat(), "samples": []}


def absent_child_status(pid):
    """Distinguish a vanished/zombie child from an unreadable live identity."""
    try:
        raw = Path("/proc", str(pid), "stat").read_text()
        state = raw[raw.rfind(")") + 2:].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return "OWNED_CHILD_GONE"
    except (OSError, ValueError, IndexError):
        return "IDENTITY_UNAVAILABLE"
    return "OWNED_CHILD_ZOMBIE" if state == "Z" else "IDENTITY_UNAVAILABLE"


def poll_metadata(proc):
    """Read only syscall number and poll milliseconds; omit all addresses."""
    try:
        fields = (proc / "syscall").read_text(encoding="ascii").split()
        if not fields or fields[0] == "running":
            return {"syscall_observation": "running"}
        number = int(fields[0], 0)
        result = {"syscall_number": number}
        # Frozen Linux x86_64 ABI: poll(2) syscall7, third argument timeout_ms.
        if number == 7 and len(fields) >= 4:
            timeout = int(fields[3], 0) & 0xFFFFFFFF
            result["poll_timeout_ms"] = timeout - (1 << 32) if timeout >= (1 << 31) else timeout
        return result
    except (OSError, ValueError):
        return {"syscall_observation": "unavailable"}


target = None
while time.monotonic() < deadline:
    try:
        lease = load_json(files.read(files.RUNS / "active-worker.json", 65536))
        run_id = lease["run_id"]
        root = files.run_directory(run_id)
        target_marker = root / "gate-timeout-observe.json"
        if load_json(files.read(target_marker, 4096)) != {"run_id": run_id, "policy": "observe-timeout-v1"}:
            raise RuntimeError("Unexpected exact timeout observer marker")
        marker = root / "gate-delay.json"
        if marker.stat(follow_symlinks=False).st_mtime < start_wall:
            time.sleep(0.25)
            continue
        if load_json(files.read(marker, 4096)) != {"run_id": run_id, "policy": "delay-response-v1"}:
            raise RuntimeError("Unexpected fixed marker")
        if identity(lease["worker"]["pid"]) != lease["worker"]:
            raise RuntimeError("Worker identity changed")
        children = [c for c in lease["children"] if c["workspace"]["kind"] == "curl"]
        if len(children) != 1:
            time.sleep(0.25)
            continue
        child = children[0]
        if identity(child["identity"]["pid"]) != child["identity"]:
            raise RuntimeError("Curl identity changed")
        workspace = Path(child["workspace"]["path"])
        assert workspace.parent == files.RUNS.parent / "transport/calls"
        target = child["identity"]
        output.update(run_id=run_id, pid=target["pid"], identity=target)
        break
    except (FileNotFoundError, ProcessLookupError):
        pass
    time.sleep(0.25)

if target is None:
    output["status"] = "NO_OWNED_STIMULUS_OBSERVED"
else:
    first_seen = time.monotonic()
    first_seen_raw = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    output["first_observed_at"] = datetime.now(timezone.utc).isoformat()
    while time.monotonic() < deadline:
        elapsed = time.monotonic() - first_seen
        elapsed_raw = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) - first_seen_raw
        try:
            observed = identity(target["pid"])
            if observed is None:
                output["status"] = absent_child_status(target["pid"])
                output["gone_seconds_from_first_seen"] = round(elapsed, 3)
                output["gone_raw_seconds_from_first_seen"] = round(elapsed_raw, 3)
                break
            if observed != target:
                raise RuntimeError("Observed PID identity changed")
            proc = Path("/proc", str(target["pid"]))
            wchan = (proc / "wchan").read_text()
            assert re.fullmatch(r"[A-Za-z0-9_]{1,128}", wchan)
            stat_raw = (proc / "stat").read_text()
            state = stat_raw[stat_raw.rfind(")") + 2:].split()[0]
            stderr = files.read(workspace / "curl.stderr", 65536)
            stats = files.read(workspace / "curl.stats", 4096)
            observed_after = identity(target["pid"])
            if observed_after is None:
                output["status"] = absent_child_status(target["pid"])
                output["gone_seconds_from_first_seen"] = round(elapsed, 3)
                output["gone_raw_seconds_from_first_seen"] = round(elapsed_raw, 3)
                break
            assert observed_after == target
            process_age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(target["start_time"]) / os.sysconf("SC_CLK_TCK")
            output["samples"].append({"seconds_from_first_seen": round(elapsed, 3),
                "raw_seconds_from_first_seen": round(elapsed_raw, 3),
                "process_age_boot_s": round(process_age, 3),
                **poll_metadata(proc),
                "wchan": wchan, "state": state,
                "stderr_timeout28_present": b"curl: (28)" in stderr,
                "stderr_size": len(stderr), "stderr_sha256": hashlib.sha256(stderr).hexdigest(),
                "writeout_size": len(stats), "writeout_sha256": hashlib.sha256(stats).hexdigest()})
        except (FileNotFoundError, ProcessLookupError):
            status = absent_child_status(target["pid"])
            output["status"] = status if status in {"OWNED_CHILD_GONE", "OWNED_CHILD_ZOMBIE"} else "OBSERVATION_FILE_MISSING"
            output["gone_seconds_from_first_seen"] = round(elapsed, 3)
            output["gone_raw_seconds_from_first_seen"] = round(elapsed_raw, 3)
            break
        except Exception as error:
            output["status"] = "OBSERVATION_ERROR"
            output["error_category"] = type(error).__name__
            break
        time.sleep(0.25 if max(elapsed, process_age) >= 115 else 2)
    else:
        output["status"] = "OBSERVATION_DEADLINE_REACHED"
output["finished_at"] = datetime.now(timezone.utc).isoformat()
path = ROOT / ".plan/reviews/P07-curl-timeout-process-observation.json"
path.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"diagnostic": str(path.relative_to(ROOT)), "status": output["status"],
                  "samples": len(output["samples"])}))
