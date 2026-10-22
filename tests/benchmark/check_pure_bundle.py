"""Inspect actual pure-mode bundle source maps, without a new build framework."""

from __future__ import annotations

import json

from profiles.tls.gateway import RUNTIME

root = RUNTIME.parent / "framework/p08-stage/project/web/dist"
sources = set()
for path in root.rglob("*.map"):
    value = json.loads(path.read_text())
    sources.update(value.get("sources", []))
assert sources, "Build did not emit source maps"
forbidden = [
    name
    for name in sources
    if name.rsplit("/views/pqc/dashboard/", 1)[-1] not in {"cockpit.vue", "cockpit/index.vue"} and any(
        part in name
        for part in (
            "applications/payment/",
            "/features/legacy/",
            "/views/pqc/payment/",
            "/views/pqc/dashboard/",
            "/service/pqc/legacy-experiment-store.",
            "/service/pqc/store.ts",
            "/service/pqc/api.ts",
        )
    )
]
assert not forbidden, forbidden
assert any("features/benchmark/BenchmarkPage.vue" in name for name in sources)
print(json.dumps({"pure_frontend_build": "verified", "source_count": len(sources), "payment_or_legacy_sources": 0}))
