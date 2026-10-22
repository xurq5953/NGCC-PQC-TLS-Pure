"""Print per-submission reference hash call sites for manual source review."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from native.ngcc.catalog import PILOT, audit, catalogue, save  # noqa: E402

rows = []
for row in catalogue():
    if not (PILOT / row["archive"]).exists():
        continue
    value = audit(row)
    rows.append(value)
    hits = value["reference_hash_evidence"]
    iccs = {
        name: lines
        for name, lines in hits.items()
        if not re.search(r"auxfunc|drng|test|kat|nist|rng", Path(name).name, re.I) and any(re.search("pseudoXOF|pseudohash|sm3hash|USE_ICCS|USE_API_PKC", line) for line in lines)
    }
    other = {name: lines for name, lines in hits.items() if any(re.search("USE_SHA3|#.*ICCS|USE_API_PKC_AUX", line) for line in lines)}
    print(row["kind"], row["official_rank"], row["family"], "ref=", value["reference_file_count"], "nested=", len(value["nested_archives"]))
    for name, lines in list(iccs.items())[:7]:
        print(" ICCS:", name, " | ".join(line for line in lines if re.search("pseudoXOF|pseudohash|sm3hash|USE_ICCS|USE_API_PKC", line))[:800])
    for name, lines in list(other.items())[:5]:
        print(" SWITCH:", name, " | ".join(line for line in lines if re.search("USE_SHA3|#.*ICCS|USE_API_PKC_AUX", line))[:800])
    if not iccs:
        print(" NO_ICCS_CALLS:", "\n  ".join(value["reference_files"][:10]))
save(PILOT / "reports/reference-audit.json", {"note": "Reference search evidence; runtime call paths manually reviewed separately.", "algorithms": rows})
