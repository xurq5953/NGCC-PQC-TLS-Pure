"""Read-only clock-source comparison; no DB, traffic, subprocess or signals."""
import json
import os
from pathlib import Path
import time

root = Path(__file__).resolve().parents[1]
samples = []
for _ in range(13):
    samples.append({"wall": time.time(), "monotonic": time.monotonic(),
        "monotonic_raw": time.clock_gettime(time.CLOCK_MONOTONIC_RAW),
        "boottime": time.clock_gettime(time.CLOCK_BOOTTIME)})
    time.sleep(0.5)
first, last = samples[0], samples[-1]
try:
    clocksource = Path("/sys/devices/system/clocksource/clocksource0/current_clocksource").read_text().strip()
except OSError:
    clocksource = "unavailable"
value = {"diagnostic_only": True, "read_only": True, "no_mutation": True,
    "clocksource": clocksource, "samples": samples,
    "deltas": {key: last[key] - first[key] for key in first},
    "loader_env_presence": {name: name in os.environ for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "FAKETIME", "FAKETIME_TIMESTAMP_FILE")},
    "mapped_faketime_library_present": "faketime" in Path("/proc/self/maps").read_text()}
(root / ".plan/reviews/P07-clock-source-actual-probe.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
print(json.dumps({key: value[key] for key in ("deltas", "clocksource", "loader_env_presence", "mapped_faketime_library_present")}))
