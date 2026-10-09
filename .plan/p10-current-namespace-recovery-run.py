"""Execute only the root-reviewed fixed failed-attempt preservation."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
destination = ROOT / ".plan/changes/P10-current-namespace-recovery.json"
assert not destination.exists()
spec = importlib.util.spec_from_file_location("p10_exact_current_namespace_recovery", ROOT / ".plan/prep/p10-namespace-current-recovery.py")
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
result = module.recover()
destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result))
