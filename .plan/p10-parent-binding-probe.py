"""Exercise only the real cross-userns identity binding, without services."""
from pathlib import Path
import json
import os
import select
import subprocess
import sys
from uuid import uuid4

from deploy.phase1 import lifecycle as life, manager, namespace
from profiles.tls import gateway

if sys.argv[1:] == ["__child"]:
    owner = namespace._bind_parent_from_marker(life, namespace._control_root(gateway) / namespace.CONTROL_LOCK_NAME, int(os.environ[namespace.ENV_PARENT_PID]), int(os.environ[namespace.ENV_PARENT_NETNS]))
    assert os.stat("/proc/self/ns/net").st_ino != owner["netns_inode"]
    print(json.dumps({"parent_binding": "OBSERVED", "uid": os.getuid(), "full_marker_keys": len(owner)}), flush=True)
    if select.select([sys.stdin.buffer], [], [], 10)[0]:
        assert sys.stdin.buffer.read(1) == b"x"
else:
    assert not sys.argv[1:]
    assert not manager.MARKER.exists() and not manager.SOCKET.exists()
    control = namespace._control_root(gateway)
    marker, payload = namespace._acquire_control_marker(control, life, uuid4().hex)
    child = None
    try:
        namespace._require_parent_owner(life, marker, payload)
        environment = namespace._child_environment(gateway.ROOT, os.stat("/proc/self/ns/net").st_ino, os.getpid(), control / "unused-probe-attempt", uuid4().hex, namespace._raw_now() + 20)
        child = subprocess.Popen(["/usr/bin/unshare", "--user", "--map-current-user", "--net", "--", sys.executable, "-B", str(Path(__file__).resolve()), "__child"], cwd=gateway.ROOT, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, umask=0o077)
        assert select.select([child.stdout], [], [], 10)[0]
        raw = child.stdout.readline(4097)
        assert len(raw) <= 4096
        observed = json.loads(raw)
        assert observed == {"parent_binding": "OBSERVED", "uid": 1000, "full_marker_keys": 9}
        identity = life._identity(child.pid)
        assert identity.uid == 1000 and identity.netns_inode != os.stat("/proc/self/ns/net").st_ino
        assert identity.cwd == str(gateway.ROOT) and identity.executable == str(Path(sys.executable).resolve())
        stdout, stderr = child.communicate(input=b"x", timeout=12)
        assert child.returncode == 0 and not stdout and not stderr
        namespace._require_parent_owner(life, marker, payload)
        result = {"status": "CURRENT_BINDING_OBSERVED", "formal_p10_pass": False, "child_marker_and_live_parent_binding": True, "parent_full_identity_before_and_after": True, "parent_full_child_identity_observed": True, "services_or_business_data_touched": False}
        destination = gateway.ROOT / ".plan/reviews/P10-cross-userns-parent-binding-proof.json"
        assert not destination.exists()
        destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result))
    finally:
        if child is not None and child.poll() is None:
            child.communicate(input=b"x", timeout=12)
        namespace._require_parent_owner(life, marker, payload)
        namespace._release_control_marker(marker, payload)
