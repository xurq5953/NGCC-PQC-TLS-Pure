"""Document completed affected upstream regressions without changing evidence."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

path = ROOT / ".plan/changes/P07-C08-curl-deadline-clock.json"
value = json.loads(path.read_text(encoding="utf-8"))
assert value["status"] == "UNIT_AND_REVIEW_PASS_UPSTREAM_CLOSURE_PENDING"
states = {p["id"]: p for p in ctl.router.inspect(ROOT, ctl.INDEX)["plans"]}
for plan in ("P03", "P06", "P04", "P05"):
    result = value["upstream_revalidation"][plan]
    assert states[plan]["status"] == "PASS"
    assert result["evidence_sha256"] == ctl.router.sha_file(ROOT/f".plan/evidence/{plan}.json")
    handoff = ROOT/f".plan/handoffs/{plan}.md"
    assert handoff.is_file()
    marker = f"## P07 clock-domain C08 regression {result['tested_at']}"
    assert marker not in handoff.read_text(encoding="utf-8")
    with handoff.open("a", encoding="utf-8") as stream:
        stream.write(f"\n{marker}\n\nFull current {plan} PASS: {result['assertions']} assertions, zero skips. Command `python .plan/wsl-run.py verify {plan}`. Evidence `.plan/evidence/{plan}.json`, SHA256 `{result['evidence_sha256']}`; raw logs recorded in `.plan/changes/P07-C08-curl-deadline-clock.json`. Native deadline default remains MONOTONIC; only curl's internal watchdog now matches verified libcurl CLOCK_MONOTONIC_RAW. Existing120/125 timeout values and MONOTONIC cleanup are unchanged. Root's phase and measurement claims were released after validation. Full P07 integration remains pending separately.\n")
value["status"] = "UPSTREAM_FULL_CLOSURE_PASS_FULL_P07_PENDING"
path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"upstream_full_pass": ["P03", "P06", "P04", "P05"], "full_p07": "pending"}))
