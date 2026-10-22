"""Read selected official ZIP members without executing upstream build scripts."""

import re
import sys
import zipfile
from pathlib import Path

PILOT = Path(__file__).resolve().parents[2]
with zipfile.ZipFile(PILOT / "downloads" / (sys.argv[1] + ".zip")) as archive:
    for name in archive.namelist():
        if re.search(sys.argv[2], name):
            print("FILE:", name)
            if len(sys.argv) > 3 and sys.argv[3] == "read":
                print(archive.read(name).decode("utf-8", errors="replace")[:16000])
            elif len(sys.argv) > 3 and sys.argv[3] == "claims":
                lines = archive.read(name).decode("utf-8", errors="replace").splitlines()
                for index, line in enumerate(lines):
                    if re.search(r"security|secur|安全|lambda|CSP|LAMBDA", line, re.IGNORECASE):
                        print(index + 1, line)
