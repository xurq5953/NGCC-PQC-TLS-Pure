"""Transfer root's failed P07 claim to its P05 timeout correction."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = "01a0fc30-0b8c-7122-ada0-e26b3d7a13e4"
evidence = json.loads((ROOT / ".plan/evidence/P07.json").read_text())
assert evidence["status"] == "BLOCKED"
assert [g["id"] for g in evidence["gates"] if g["status"] != "PASS"] == ["P07-G05"]
old = ROOT / ".plan/claims/P07.lock"
value = json.loads((old / "owner.json").read_text())
assert value["agent_session"] == OWNER and value["plan_id"] == "P07"
assert sorted(p.name for p in old.iterdir()) == ["owner.json"]
assert not (ROOT / ".plan/claims/measurement.lock").exists()
(old / "owner.json").unlink()
old.rmdir()
states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
assert states["P05"]["status"] == "PASS" and states["P03"]["status"] == "PASS"
claim = ROOT / ".plan/claims/P05.lock"
assert not claim.exists()
claim.mkdir()
now = datetime.now(timezone.utc).isoformat()
(claim / "owner.json").write_text(json.dumps({"agent_session": OWNER,
    "plan_id": "P05", "started_at": now, "purpose": "P07 C08 bounded curl process-exit grace correction",
    "work_roots": ["app/business/pqc/transport/client.py"],
    "base_source_digest": ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P05"), ctl.INDEX)}, indent=2) + "\n")
record = {"plan_id": "P07", "responsible_upstream": "P05", "status": "FIX_AND_REVALIDATION_PENDING",
    "failed_evidence": ".plan/evidence/P07.json", "failed_raw_root": ".plan/evidence/raw/P07/20261003T043605-81ae19b948dc",
    "actual_diagnostic": ".plan/reviews/P07-G05-timeout-actual-diagnostic.json",
    "observed": {"curl_exit_code": -15, "attempt_state": "UNKNOWN", "accepted": 100},
    "inference": "The frozen curl has a separate two-second shutdown budget; the parent 122-second watchdog can terminate it before timeout28/write-out is emitted",
    "source": "app/business/pqc/transport/client.py", "old_process_watchdog_s": 122, "new_process_watchdog_s": 125,
    "unchanged": ["curl --max-time120", "packet_timeout_s120", "run_timeout_s600", "connect_timeout_s10", "gateway read timeout120", "no retries", "UNKNOWN/no resend", "G05 realcurl exit28 assertion"],
    "required_revalidation": ["P05 all six gates", "P07 all seven gates"],
    "parent_process_grace": "Five seconds only for child termination/reporting after curl's unchanged transfer deadline; bounded process group lifecycle retained"}
(ROOT / ".plan/changes/P07-C08-curl-exit-grace.json").write_text(json.dumps(record, indent=2) + "\n")
with (ROOT / ".plan/handoffs/P07.md").open("a", encoding="utf8") as stream:
    stream.write(f"\n## Current complete revalidation {now}\n\nP07 BLOCKED: six gates PASS, G05 FAIL after 73 assertions because the owned parent watchdog stopped curl with -15 instead of natural timeout28. Run fcb3750a-dc5d-425d-a4e3-824b6763b957 retains100accepted and oneUNKNOWNAttempt; no resend. Raw `.plan/evidence/raw/P07/20261003T043605-81ae19b948dc/`. Root released owned P07/measurement claims and claimed P05 for the minimum process-exit grace correction; all real transfer/TLS limits and G05 expectation remain unchanged. C08 `.plan/changes/P07-C08-curl-exit-grace.json`. Required P05 then full P07 revalidation, not composite PASS.\n")
print(json.dumps({"released": "P07", "claimed": "P05", "correction": "curl process-exit grace"}))
