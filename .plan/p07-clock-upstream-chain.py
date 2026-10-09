"""Serial fixed-command regression of only the clock repair's affected Plans."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

def run(*args):
    subprocess.run([sys.executable, "-X", "utf8", *args], cwd=ROOT, check=True)

for plan in ("P03", "P06", "P04", "P05"):
    print(f"Affected upstream revalidation: {plan}", flush=True)
    run(".plan/p07-clock-c08.py", "claim", "--plan", plan)
    run(".plan/wsl-run.py", "verify", plan)
    run(".plan/p07-clock-c08.py", "complete", "--plan", plan)
print("Clock-domain upstream closure completed; full P07 still pending.", flush=True)
