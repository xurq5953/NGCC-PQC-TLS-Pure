"""Bounded synthetic RunContext validation timing; no runtime data access."""
from pathlib import Path
import json
import time
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.contracts.business_validation import validate_run_context

root = Path(__file__).resolve().parents[1]
context = json.loads((root / 'contracts/v1/examples/run_context.json').read_text())
context['allowed_records'] = [
    {'payment_id': f'bench-{i:04d}', 'record_digest': f'{i:064x}'}
    for i in range(1000)
]
started = time.perf_counter()
assert validate_run_context(context) is context
print(json.dumps({'synthetic_records': 1000, 'validation_ms': (time.perf_counter() - started) * 1000}))
