"""Locate alternate submitted hash implementations before excluding a family."""

import json
import re
import zipfile
from pathlib import Path

PILOT = Path(__file__).resolve().parents[2]
reviewed = {
    "Aigis-Sig+",
    "BiT",
    "COMPASS-SIG",
    "DARTS",
    "GreatWall",
    "Lynxer",
    "ReSolveD-alpha",
    "Phoenix",
    "Rhyme",
    "SQIsign2D-push12",
    "TRINE",
    "Aigis-Enc+",
    "BIKE_MLThre",
    "DKEM",
    "Lore",
    "NEV",
    "NSS-HQC",
    "QIMEN-PIKE",
    "QCTM",
    "Weaver",
    "Scloud+",
}
for row in json.loads((PILOT / "full-catalogue.json").read_text())["algorithms"]:
    if row["family"] in reviewed:
        continue
    candidates = []
    nested = []
    with zipfile.ZipFile(PILOT / row["archive"]) as archive:
        for name in archive.namelist():
            if name.lower().endswith((".rar", ".7z", ".zip")):
                nested.append(name)
            if not name.lower().endswith((".c", ".h", "makefile", "cmakelists.txt")) or re.search(r"optimized|avx|neon|aarch|optimization", name, re.I):
                continue
            if archive.getinfo(name).file_size > 1000000:
                continue
            content = archive.read(name).decode("utf8", errors="ignore")
            if re.search(r"KeccakF1600_StatePermute|KeccakF_RoundConstants|#if.*(?:USE_SHAKE|HASH_SHAKE|USE_SHA3|BACKEND_SHAKE)|#define.*USE_SHAKE", content):
                candidates.append(name)
    if candidates or nested:
        print(row["family"], "\n alternate:", "\n ".join(candidates[:12]), "\n nested:", "\n ".join(nested[:10]))
