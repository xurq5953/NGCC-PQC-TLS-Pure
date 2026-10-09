"""Read only fixed private P10 logs; emit classes/frames and known safe labels."""
from pathlib import Path
import json
import re
import subprocess

from deploy.phase1 import lifecycle as life
from profiles.tls import gateway


paths = {
    "manager-main": gateway.RUNTIME / "p10-control/manager-main.log",
    "api-main": gateway.RUNTIME / "p10-main/services/api.log",
    "worker-main": gateway.RUNTIME / "p10-main/services/serial-worker.log",
}
for path in sorted((gateway.RUNTIME / "p10-main/services").glob("action-health-check-*.log"), key=lambda item: item.stat().st_mtime)[-2:]:
    paths["recent-health-action-" + path.stem.rsplit("-", 1)[-1]] = path
for name, path in paths.items():
    if not path.exists():
        print(json.dumps({"log": name, "exists": False}))
        continue
    raw = life._private_file(path, maximum=16 * 1024 * 1024)
    text = raw.decode("utf-8", errors="replace")
    frames = [{"file": Path(file).name, "line": int(line), "function": function} for file, line, function in re.findall(r'File "([^"\n]+)", line ([0-9]+), in ([^\n]+)', text)]
    labels = [label for label in (
        "P10 API readiness deadline expired", "P10 API exited before readiness",
        "Application startup complete", "Application startup failed",
        "Starting granian", "Started server process", "Booting worker",
    ) if label.lower() in text.lower()]
    classes = re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):", text)
    for line in text.splitlines():
        if line.startswith("{"):
            value = json.loads(line)
            if isinstance(value, dict) and value.get("status") == "BLOCKED":
                print(json.dumps({"log": name, "blocked_error_type": value.get("error_type"), "diagnostic": value.get("diagnostic")}))
    print(json.dumps({"log": name, "bytes": len(raw), "exception_classes": classes[-10:], "frames": frames[-20:], "known_safe_labels": labels, "messages_included": False}))

conf = gateway.RUNTIME / "p10-main/services/static-ui/nginx.conf"
if conf.exists():
    life._private_file(conf, maximum=1024 * 1024)
    binary = gateway.ROOT / ".runtime/crypto/install/nginx/sbin/nginx"
    result = subprocess.run([str(binary), "-t", "-p", str(conf.parent) + "/", "-c", str(conf)], cwd=gateway.ROOT,
                            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20, check=False)
    output = result.stdout.decode("utf-8", errors="replace")
    directives = re.findall(r'unknown directive "([A-Za-z_]+)"', output)
    labels = [label for label in ("requires PCRE", "unknown directive", "Permission denied", "No such file or directory") if label.lower() in output.lower()]
    print(json.dumps({"diagnostic": "owned-static-nginx-config-test", "exit_code": result.returncode, "unknown_directives": directives, "known_safe_labels": labels, "stderr_values_included": False}))
