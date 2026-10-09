"""Root measurement claim for P05's bounded process-exit correction."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
claim = json.loads((ROOT / ".plan/claims/P05.lock/owner.json").read_text())
assert claim["agent_session"] == OWNER and claim["plan_id"] == "P05"
states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
assert states["P03"]["status"] == "PASS"
measurement = ROOT / ".plan/claims/measurement.lock"
assert not measurement.exists()
measurement.mkdir()
(measurement / "owner.json").write_text(json.dumps({"agent_session": OWNER,
    "plan_id": "P05", "started_at": datetime.now(timezone.utc).isoformat(),
    "purpose": "Full P05 revalidation after bounded curl-exit grace correction",
    "source_snapshot": ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P05"), ctl.INDEX)}, indent=2) + "\n")
print(json.dumps({"claimed": "measurement", "plan": "P05", "source_frozen": True}))
