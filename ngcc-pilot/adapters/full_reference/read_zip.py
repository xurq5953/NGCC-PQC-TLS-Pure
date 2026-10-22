"""Read exact official archive members for source inspection."""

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
                print(archive.read(name).decode("utf-8", errors="replace")[:15000])
