"""Read only the fixed identity-backed production bank after approved restore."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from worker.pqc import runtime
from urllib.request import ProxyHandler, build_opener

runtime.configure()
bank = runtime.bank
status = bank.status()
assert status["status"] == "running" and type(status["pid"]) is int
pid = status["pid"]
saved = json.loads(bank.read(bank.APPLICATION / "process.json"))
current = bank.identity(pid)
assert saved == current and current["uid"] == os.getuid() and current["pgid"] == pid
assert current["cwd"] == str(bank.APPLICATION)
command = Path("/proc", str(pid), "cmdline").read_bytes().split(b"\0")
assert command.count(b"worker.pqc.entrypoint:app") == 1
assert b"tests.runs.bank_fault_entrypoint:app" not in command
opener = build_opener(ProxyHandler({}))
with opener.open("http://127.0.0.1:20999/health", timeout=10) as response:
    assert response.status == 200 and json.loads(response.read(4097)) == {"status": "ok"}
# Inspect the same production router's exact route table; no authentication data.
from worker.pqc.entrypoint import fastapi_app
routes = {(route.path, method) for route in fastapi_app.routes for method in (getattr(route, "methods", None) or [])}
assert ("/api/v1/business/pqc/v1/capabilities", "GET") in routes
assert ("/api/v1/business/pqc/v1/runs", "POST") in routes
assert ("/api/v1/business/pqc/v1/runs/{run_id}/result", "GET") in routes
assert bank.identity(pid) == current
value = {"status": "running", "pid": pid, "entrypoint": "worker.pqc.entrypoint:app",
         "identity_verified": True, "metadata_only": True, "no_mutation": True,
         "recorded_at": datetime.now(timezone.utc).isoformat(), "identity": current,
         "health_origin": "http://127.0.0.1:20999", "health_status": "ok",
         "production_routes_verified": True}
(ROOT / ".plan/reviews/P07-restored-production-bank.json").write_text(json.dumps(value, indent=2) + "\n")
print(json.dumps(value))
