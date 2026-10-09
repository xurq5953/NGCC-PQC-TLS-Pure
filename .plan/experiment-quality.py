"""Targeted quality checks through the bound uv interpreter."""
import subprocess
import sys
import json
from pathlib import Path

files = ["deploy/phase1/operator.py", "deploy/phase1/recovery.py"]
for arguments in (("format", *files), ("check", "--fix", *files), ("format", "--check", *files)):
    subprocess.run([sys.executable, "-B", "-m", "ruff", *arguments], check=True)
for path in files:
    compile(Path(path).read_text(encoding="utf-8"), path, "exec")
from deploy.phase1 import recovery

config = recovery._fixed_config()
assert config.profile == "main" and config.python_binary.is_file()
print("Real frozen Python/Nginx binding verified")
retired = json.loads(Path(".plan/changes/P10-runtime-recovery-20261009-retired.json").read_bytes())
archive = config.runtime_root / retired["archive_relative_to_runtime"]
records = []
for name, original, kind in recovery._record_paths(config):
    record = recovery._capture(name, archive / original.relative_to(config.runtime_root), kind)
    assert record is not None
    records.append(record)
assert len(recovery._validate_records(records, config)) == 9
print("All nine previously archived real owner records pass the new recovery identity validator (read only)")
print("Operator/recovery syntax and focused Ruff checks passed")
