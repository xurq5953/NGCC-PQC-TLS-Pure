"""Record only the completed actual P09 evidence; never manufacture PASS."""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
evidence = json.loads((ROOT / '.plan/evidence/P09.json').read_text())
assert evidence['status'] == 'PASS'
assert len(evidence['gates']) == 7 and all(g['status'] == 'PASS' and g['exit_code'] == 0 and g['assertions'] > 0 for g in evidence['gates'])
total = sum(g['assertions'] for g in evidence['gates'])
record_path = ROOT / '.plan/changes/P09-first-formal-fixture-repairs.json'
record = json.loads(record_path.read_text())
record['status'] = 'FORMAL_PASS'
record['repairs']['G03_response_loss_observer'] = 'Keep packet_timeout_s=120; observe/reap worker with the existing P07 175-second acceptance bound, then poll terminal state for20 seconds. Production timeouts and unknown/no-resend decisions unchanged.'
record['formal_evidence'] = '.plan/evidence/P09.json'
record['formal_tested_at'] = evidence['tested_at']
record['formal_assertions'] = total
record_path.write_text(json.dumps(record, indent=2) + '\n')
lines = [
    '# P09 execution handoff', '',
    'Windows repository: C:/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS',
    'Runtime repository: /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS; Ubuntu-24.04 WSL.', '',
    f"Actual complete acceptance: {evidence['tested_at']}; all seven gates PASS, {total} assertions, no skips.",
    'Evidence: .plan/evidence/P09.json. Each gate raw log is linked in that machine-generated evidence.', '',
    'Executed: python -X utf8 .plan/wsl-run.py p09 fmt; python -X utf8 .plan/wsl-run.py verify P09.',
    'Changed scope: tests/phase1; current fixes are limited to cases_a.py and cases_b.py test fixture expectations and observation sequencing. No production contract, authentication, TLS verification, response correlation trust, or timeout configuration was relaxed.', '',
    'Actual cases cover cross-Run/key/profile refusals, exact duplicate concurrency and conflict, committed-but-truncated response UNKNOWN with no resend, raw C parser/path/crash/timeout and child cleanup, queued cancellation, unavailable independent algorithm refusal before business writes, public artifact bytes/digests and secret exclusion.', '',
    'Failed runs are retained under .plan/evidence/raw/P09/20261003T125407-be55ed38cb54 and 20261003T130939-6a9f28f42a98. The latter response-loss diagnostic proved committed FAILED/UNKNOWN/curl18 before correcting the observer ordering; final raw run is 20261003T132141-6aef8929b3e8.',
    'Independent GPT-6-luna xhigh reviews: .plan/reviews/P09-current-G01-G03-failure-review.json and .plan/reviews/P09-current-G04-G07-failure-review.json. Static reviews are distinct from actual formal evidence.', '',
    'Owned P09/measurement claims were released after PASS. The fixed test API was explicitly stopped, then p09 fault-bank-restore returned the original P07 service running (PID939469) for P08. An initial restore refusal before explicit stop is retained in tool output; no data was reset.',
    'No extra unit suite was run. Source remains uncommitted, preserving all pre-existing untracked project files.', '',
    'Next executable Plan: P08; P10 remains dependent on current P08 PASS. P10 files in .plan/prep are preparation only and are not release code or formal PASS.', '',
    'Known limits: synthetic instruction acceptance, not real funds or bank accounting; only the frozen WSL toolchain and verified algorithm/TLS combinations. No new hardware, P99 or from-zero offline compilation claim.'
]
(ROOT / '.plan/handoffs/P09.md').write_text('\n'.join(lines) + '\n')
print(json.dumps({'recorded': 'P09', 'assertions': total, 'tested_at': evidence['tested_at']}))
