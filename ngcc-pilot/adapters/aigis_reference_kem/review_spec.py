"""Extract the official specification locally for source-evidence review."""

from __future__ import annotations

import subprocess
import zipfile

from build import ARCHIVE, BUILD, EVIDENCE

with zipfile.ZipFile(ARCHIVE) as archive:
    member = "Algorithm specifications/02-算法文本：Aigis-Enc+.pdf"
    document = BUILD / "official-specification.pdf"
    document.write_bytes(archive.read(member))
subprocess.run(["pdftotext", "-layout", str(document), str(EVIDENCE / "official-specification.txt")], check=True)
print(member)
for page, content in enumerate((EVIDENCE / "official-specification.txt").read_text().split("\f"), start=1):
    if "4      Recommended Parameters" in content or "Algorithm 20:" in content or "Table 3: Instantiating" in content:
        print(f"PDF page {page}: {content[:100].strip()}")
