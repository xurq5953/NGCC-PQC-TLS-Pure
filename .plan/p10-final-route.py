"""Read-only final routing on the authorized host view of the same repository."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    source = ROOT / "Plan/tools/route_plan.py"
    spec = importlib.util.spec_from_file_location("p10_final_readonly_route", source)
    assert spec is not None and spec.loader is not None
    router = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router)
    result = router.inspect(ROOT, router.read_json(ROOT / "Plan/plan_index.json"))
    states = {item["id"]: item["status"] for item in result["plans"]}
    assert states == {f"P{i:02d}": "PASS" for i in range(1, 11)}, states
    assert result["next_plan"] is None and not result["ready_plans"]
    destination = ROOT / ".plan/reviews/P10-final-route.json"
    assert not destination.exists()
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"read_only": True, "states": states, "next_plan": result["next_plan"], "report": destination.relative_to(ROOT).as_posix()}))


if __name__ == "__main__":
    main()
