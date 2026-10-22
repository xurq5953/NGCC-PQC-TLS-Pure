"""Extract public official specification text for security-claim audit."""

import re
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]


def main() -> None:
    family = sys.argv[1]
    expression = sys.argv[2] if len(sys.argv) > 2 else r"security|安全|160"
    output = HERE / "build" / "security" / family
    output.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(PILOT / "downloads" / (family + ".zip")) as archive:
        pdfs = [name for name in archive.namelist() if name.lower().endswith(".pdf") and "specification" in name.lower()]
        for index, name in enumerate(pdfs):
            pdf = output / f"specification-{index}.pdf"
            txt = pdf.with_suffix(".txt")
            pdf.write_bytes(archive.read(name))
            subprocess.run(["pdftotext", "-layout", str(pdf), str(txt)], check=True)
            print("PDF:", name)
            for page, content in enumerate(txt.read_text().split("\f"), 1):
                lines = content.splitlines()
                hits = [i for i, line in enumerate(lines) if re.search(expression, line, re.IGNORECASE)]
                if hits:
                    print("PAGE:", page)
                    indices = {n for i in hits for n in range(max(0, i - 2), min(len(lines), i + 3))}
                    for line in sorted(indices):
                        print(f"{line + 1}: {lines[line]}")


if __name__ == "__main__":
    main()
