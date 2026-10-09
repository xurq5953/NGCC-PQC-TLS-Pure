"""Check only current protected process metadata in the real closed child env."""
from pathlib import Path
import json
import subprocess
import sys

from deploy.phase1 import manager
from profiles.tls import gateway

if sys.argv[1:] == ["child"]:
    from deploy.phase1.proc_inspection import inspect_protected_process

    print(json.dumps(inspect_protected_process(433)))
else:
    assert not sys.argv[1:]
    result = subprocess.run([str(gateway.RUNTIME.parent / "framework/venv/bin/python"), "-B", str(gateway.ROOT / ".plan/p10-proc-closed-inspect.py"), "child"], cwd=gateway.ROOT, env=manager._child_environment("main"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25, check=False)
    assert result.returncode == 0, "closed child environment could not obtain the bounded read-only proc proof"
    proof = json.loads(result.stdout)
    assert proof["pid"] == 433 and proof["uid"] == 1000 and proof["cwd_is_private"] is False and proof["open_private_references"] is False
    output = {"status": "CURRENT_METADATA_OBSERVED", "closed_manager_child_environment": True, "ordinary_caller_uid": 1000, "read_only_probe": proof, "file_mutation_or_process_signal": False}
    (gateway.ROOT / ".plan/reviews/P10-closed-env-proc-proof.json").write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(output))
