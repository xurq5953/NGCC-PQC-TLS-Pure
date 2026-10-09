"""Finite preflight for P10's project-only offline network namespace."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    unshare, ip = shutil.which("unshare"), shutil.which("ip")
    parent_inode = os.stat("/proc/self/ns/net").st_ino
    report = {"kind": "p10_namespace_preflight", "formal_P10": "NOT_RUN", "unshare": unshare, "ip": ip}
    if not unshare or not ip:
        report["status"] = "BLOCKED_MISSING_TOOL"
    else:
        child = (
            "import json,os,subprocess,socket; "
            f"subprocess.run([{ip!r},'link','set','lo','up'],check=True,capture_output=True); "
            f"links=json.loads(subprocess.check_output([{ip!r},'-j','link','show'])); "
            f"routes=json.loads(subprocess.check_output([{ip!r},'-j','route','show','table','all'])); "
            "s=socket.socket();s.settimeout(2); "
            "err=s.connect_ex(('1.1.1.1',443));s.close(); "
            "print(json.dumps({'netns_inode':os.stat('/proc/self/ns/net').st_ino,'links':[x['ifname'] for x in links],'routes':routes,'external_connect_errno':err}))"
        )
        result = subprocess.run([unshare, "--user", "--map-root-user", "--net", "--", sys.executable, "-B", "-c", child], capture_output=True, timeout=10)
        report["exit_code"] = result.returncode
        if result.returncode:
            report.update(status="BLOCKED_NAMESPACE_CREATION", diagnostic=result.stderr.decode(errors="replace")[:500])
        else:
            observed = json.loads(result.stdout)
            report["observed"] = observed
            report["namespace_differs_from_parent"] = observed["netns_inode"] != parent_inode
            report["status"] = "SUPPORTED" if report["namespace_differs_from_parent"] and observed["links"] == ["lo"] and observed["external_connect_errno"] in (100, 101, 113) else "BLOCKED_ISOLATION"
    path = ROOT / ".plan/prep/P10-namespace-actual-preflight.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
