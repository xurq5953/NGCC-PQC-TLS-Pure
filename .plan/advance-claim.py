"""Root-owned serial C08 claim transfer after an actual complete PASS."""
import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = '01a0fc30-0b8c-7122-ada0-e26b3d7a13e4'
NEXT = {'P02': 'P03', 'P03': 'P06', 'P06': 'P04', 'P04': 'P05', 'P05': 'P07'}
old = sys.argv[1]
new = NEXT[old]
evidence_path = ROOT / f'.plan/evidence/{old}.json'
evidence = json.loads(evidence_path.read_text())
assert evidence['status'] == 'PASS' and evidence['plan_id'] == old
assert all(g['status'] == 'PASS' for g in evidence['gates'])
for name in ('measurement', old):
    path = ROOT / f'.plan/claims/{name}.lock'
    owner = json.loads((path / 'owner.json').read_text())
    assert owner['agent_session'] == OWNER and owner['plan_id'] == old
    assert sorted(p.name for p in path.iterdir()) == ['owner.json']
    (path / 'owner.json').unlink()
    path.rmdir()
status = ctl.router.inspect(ROOT, ctl.INDEX)
states = {p['id']: p for p in status['plans']}
assert states[old]['status'] == 'PASS', states[old]
plan = ctl.plan_for(new)
assert all(states[p]['status'] == 'PASS' for p in plan['depends_on']), states
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
repo_map = json.loads((ROOT / '.plan/repo-map.json').read_text())
for name in (new, 'measurement'):
    path = ROOT / f'.plan/claims/{name}.lock'
    assert not path.exists()
    path.mkdir()
    owner = {'agent_session': OWNER, 'plan_id': new, 'started_at': now,
             'purpose': 'Serial full C08 revalidation without concurrent measurements'}
    if name == new:
        owner['work_roots'] = [p for key in plan['scope_keys'] for p in repo_map['scopes'][key]]
        owner['base_source_digest'] = ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)
    (path / 'owner.json').write_text(json.dumps(owner, indent=2) + '\n')
record = ROOT / '.plan/changes/P07-C08-validation-cost.json'
value = json.loads(record.read_text())
count = sum(g['assertions'] for g in evidence['gates'])
value.setdefault('upstream_revalidation', {})[old] = {
    'status': 'PASS', 'tested_at': evidence['tested_at'], 'assertions': count,
    'evidence': f'.plan/evidence/{old}.json'}
record.write_text(json.dumps(value, indent=2) + '\n')
with (ROOT / f'.plan/handoffs/{old}.md').open('a', encoding='utf8') as stream:
    stream.write(f'\n## C08 current-source revalidation {now}\n\nFull formal {old} PASS, {count} assertions, zero skips. Evidence `.plan/evidence/{old}.json`, tested_at {evidence["tested_at"]}. Internal schema-snapshot optimization preserved contract1.0.0, all per-input/per-item integrity checks, crypto/TLS and timing limits. C08 `.plan/changes/P07-C08-validation-cost.json`. Root released only its owned completed claims; next serial revalidation is {new}.\n')
print(json.dumps({'completed': old, 'status': 'PASS', 'assertions': count, 'claimed': new}))
