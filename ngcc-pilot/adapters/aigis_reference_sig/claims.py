"""Read the exact public submission PDF into this adapter's isolated audit folder."""

import re
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
target = HERE / "build" / "security"
target.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(PILOT / "downloads/Aigis-Sig+.zip") as archive:
    pdf = target / "specification.pdf"
    pdf.write_bytes(archive.read("Algorithm specifications.pdf"))
text = pdf.with_suffix(".txt")
subprocess.run(["pdftotext", "-layout", str(pdf), str(text)], check=True)
for page, content in enumerate(text.read_text().split("\f"), 1):
    lines = content.splitlines()
    hits = [n for n, line in enumerate(lines) if re.search(r"安全等级|安全强度|经典安全|量子安全|128|security level|classical security", line, re.IGNORECASE)]
    if hits:
        print("PAGE", page)
        for line in sorted({j for n in hits for j in range(max(0, n - 2), min(len(lines), n + 3))}):
            print(lines[line])
