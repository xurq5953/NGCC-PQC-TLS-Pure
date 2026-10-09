"""Read only fixed P10 clean startup logs; disclose safe classes/frames."""
from pathlib import Path
import json
import re
from deploy.phase1 import lifecycle as life
from profiles.tls import gateway

paths = {
    "manager-clean": gateway.RUNTIME / "p10-control/manager-clean.log",
    "api-clean": gateway.RUNTIME / "p10-clean/services/api.log",
    "worker-clean": gateway.RUNTIME / "p10-clean/services/serial-worker.log",
}
for name, path in paths.items():
    if not path.exists():
        print(json.dumps({"log": name, "exists": False}))
        continue
    raw = life._private_file(path, maximum=16 * 1024 * 1024)
    text = raw.decode("utf-8", errors="replace")
    frames = [{"file": Path(file).name, "line": int(line), "function": function} for file, line, function in re.findall(r'File "([^"\n]+)", line ([0-9]+), in ([^\n]+)', text)]
    classes = re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):", text)
    labels = [label for label in ("readiness deadline", "exited before readiness", "Application startup complete", "Application startup failed", "Starting granian", "worker lease", "Permission denied", "Connection refused", "socket", "port") if label.lower() in text.lower()]
    print(json.dumps({"log": name, "bytes": len(raw), "exception_classes": classes[-8:], "frames": frames[-20:], "known_safe_labels": labels, "messages_included": False}))
