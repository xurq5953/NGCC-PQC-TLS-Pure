"""One finite read-only metadata probe; no project services or data writes."""
from pathlib import Path
import json
import os
import subprocess
import sys
import socket
import select

ROOT = Path(__file__).resolve().parents[1]

if sys.argv[1:] == ["__child"]:
    parent = Path("/proc") / str(os.getppid())
    reads = {
        "stat": lambda: (parent / "stat").read_text(),
        "uid": lambda: parent.stat().st_uid,
        "cmdline": lambda: (parent / "cmdline").read_bytes(),
        "exe": lambda: os.readlink(parent / "exe"),
        "cwd": lambda: os.readlink(parent / "cwd"),
        "netns": lambda: (parent / "ns/net").stat().st_ino,
    }
    results = {}
    for name, read in reads.items():
        try:
            read()
            results[name] = "READABLE"
        except Exception as error:
            results[name] = type(error).__name__
    status = Path("/proc/self/status").read_text(encoding="ascii")
    effective = next(line.split()[1] for line in status.splitlines() if line.startswith("CapEff:"))
    from deploy.phase1 import namespace
    subprocess.run([str(namespace.IP), "link", "set", "dev", "lo", "up"], check=True, capture_output=True, timeout=5)
    routes = {family: [{key: row[key] for key in ("type", "dst", "dev", "table", "scope", "gateway") if key in row} for row in json.loads(subprocess.check_output([str(namespace.IP), "-json", family, "route", "show", "table", "all"], timeout=5))] for family in ("-4", "-6")}
    connection = socket.socket()
    connection.settimeout(3)
    try:
        external_errno = connection.connect_ex(namespace.EXTERNAL_TARGET)
    finally:
        connection.close()
    print(json.dumps({"uid": os.getuid(), "isolated_cap_net_admin": bool(int(effective, 16) & (1 << 12)), "parent_metadata": results, "ip_declared_is_symlink": namespace.IP.is_symlink(), "ip_resolved_executable": str(namespace.IP.resolve()), "isolated_routes": routes, "external_errno": external_errno, "messages_included": False}), flush=True)
    if select.select([sys.stdin.buffer], [], [], 10)[0]:
        sys.stdin.buffer.read(1)
else:
    assert not sys.argv[1:]
    environment = {key: os.environ[key] for key in ("HOME", "PATH", "PYTHONPATH") if key in os.environ}
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    child = subprocess.Popen(["/usr/bin/unshare", "--keep-caps", "--user", "--map-current-user", "--net", "--", sys.executable, "-B", str(Path(__file__).resolve()), "__child"], cwd=ROOT, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, umask=0o077)
    assert select.select([child.stdout], [], [], 10)[0]
    result = json.loads(child.stdout.readline(4097))
    permissions = {}
    for name in ("exe", "cwd", "ns/net"):
        try:
            (Path("/proc") / str(child.pid) / name).stat()
            permissions[name] = "READABLE"
        except Exception as error:
            permissions[name] = type(error).__name__
    stdout, stderr = child.communicate(input=b"x", timeout=12)
    assert not stdout and not stderr and child.returncode == 0
    print(json.dumps({"status": "CURRENT_METADATA_OBSERVED", "formal_p10_pass": False, "services_or_business_data_touched": False, "observation": result, "host_reads_capable_child": permissions}))
