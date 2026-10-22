"""Extract submitted specification text for reproducible parameter-claim review."""

from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

PILOT = Path(__file__).resolve().parents[2]


def main() -> None:
    families = {"BiT", "TRINE", "NEV", "NSS-HQC", "PolarLAC", "MAMBA-Viper", "MAMBA-Frost"}
    records = []
    for row in json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"]:
        if row["family"] not in families:
            continue
        with zipfile.ZipFile(PILOT / row["archive"]) as archive:
            name = next(n for n in archive.namelist() if n.startswith("Algorithm specifications") and n.lower().endswith(".pdf"))
            path = PILOT / "adapters/full_reference/build/security-claims" / (row["family"] + ".pdf")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.read(name))
            output = path.with_suffix(".txt")
            subprocess.run(["pdftotext", "-layout", str(path), str(output)], check=True)
            records.append({"family": row["family"], "archive_sha256": row["archive_sha256"], "archive_member": name, "text": output.relative_to(PILOT).as_posix()})
    (PILOT / "reports/security-specification-index.json").write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
