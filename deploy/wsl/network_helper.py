"""Render a separate instance of the reviewed WSL network helper."""

from __future__ import annotations

import os
import subprocess
import sys

from native.platform_support import ROOT, WSL_DATA, is_pure_wsl

TARGET = "/usr/local/libexec/ngcc-pure-network-lab"
ORIGINAL = "/usr/local/libexec/ngcc-network-lab"


def main() -> None:
    if not is_pure_wsl() or os.getuid() != 1000 or os.getgid() != 1000:
        raise RuntimeError("Prepare the pure WSL binding and run as its native owner")
    if not all(character.isalnum() or character in "/_-. " for character in str(ROOT) + str(WSL_DATA)) or " " in str(ROOT):
        raise RuntimeError("The fixed WSL network helper requires simple absolute paths")
    source = ROOT / "scripts/network_lab"
    template = (source / "helper.sh").read_text()
    body = (
        template
        .replace(f"{ORIGINAL}/helper.sh", f"{TARGET}/helper.sh")
        .replace(f"{ORIGINAL}/sch_netem.ko", f"{TARGET}/sch_netem.ko")
        .replace("readonly STATE=/run/ngcc-network-lab", "readonly STATE=/run/ngcc-pure-network-lab")
        .replace("ngb-${TOKEN}", "ngbp-${TOKEN}")
    )
    body = "\n".join(f"readonly DATA={WSL_DATA}" if line.startswith("readonly DATA=") else f"readonly REPO={ROOT}" if line.startswith("readonly REPO=") else line for line in body.splitlines()) + "\n"
    launcher = (source / "launcher.c").read_text().replace(f"{ORIGINAL}/helper.sh", f"{TARGET}/helper.sh")
    stage = WSL_DATA / "network-helper"
    stage.mkdir(mode=0o700, exist_ok=True)
    (stage / "helper.sh").write_text(body)
    (stage / "launcher.c").write_text(launcher)
    subprocess.run(["bash", "-n", str(stage / "helper.sh")], check=True)
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(stage / "launcher.c"), "-o", str(stage / "enter")], check=True)
    print(stage)


if __name__ == "__main__":
    sys.exit(main())
