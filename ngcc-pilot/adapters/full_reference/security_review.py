"""Locate official security-claim text; results require manual interpretation."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

PILOT = Path(__file__).resolve().parents[2]


def main() -> None:
    paths = ["adapters/signatures/result.json", "adapters/full_reference/result.json", "adapters/full_reference/more-result.json", "adapters/more_signatures/result.json"]
    rows = [row for path in paths for row in json.loads((PILOT / path).read_text()) if row.get("primitive_status") == "pass"]
    results = []
    for row in rows:
        hits = []
        with zipfile.ZipFile(PILOT / row["archive"]) as archive:
            for item in archive.infolist():
                name = item.filename
                if item.file_size > 600_000 or not (name.lower().endswith((".md", ".txt", ".h", ".tex", ".c")) or "readme" in name.lower()):
                    continue
                if re.search(r"optim|_OPT|avx|libopencm3|PQCkemKAT|.git/", name, re.I) or Path(name).name in {"auxfunc.h", "drng.h", "rng.h"}:
                    continue
                for number, line in enumerate(archive.read(item).decode("utf-8", "replace").splitlines(), 1):
                    if re.search(r"security|安全强度|安全级别|安全等级|安全性|bit.parameter|bits?\s+(?:security|安全)", line, re.I) and not re.search(
                        r"Cyberspace Security|School of Cyber|without considering security", line
                    ):
                        if len(hits) < 90:
                            hits.append({"path": name, "line": number, "text": line.strip()[:800]})
            results.append({"family": row["family"], "reference_path": row.get("reference_path"), "evidence": hits, "pdfs": [n for n in archive.namelist() if n.lower().endswith(".pdf")]})
    (PILOT / "reports/security-claim-review.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    for row in results:
        print(row["family"], json.dumps(row["evidence"][:12], ensure_ascii=False))


if __name__ == "__main__":
    main()
