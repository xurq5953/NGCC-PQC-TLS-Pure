"""Preserve only the root-reviewed exact second bootstrap failure."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
destination = ROOT / ".plan/changes/P10-bootstrap2-namespace-recovery.json"
assert not destination.exists()
spec = importlib.util.spec_from_file_location("p10_exact_bootstrap2_recovery", ROOT / ".plan/prep/p10-namespace-bootstrap2-recovery.py")
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
result = module.recover()
result["cleanup_report_sha256"] = module.REPORT_SHA
destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result))
