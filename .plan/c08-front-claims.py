"""Own and transfer only the root's serial frontend C08 verification claims."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = '01a0fc30-0b8c-7122-ada0-e26b3d7a13e4'
ORDER = ('P01', 'P02', 'P03', 'P06', 'P04', 'P05', 'P07', 'P09', 'P08')


def own(plan_id):
    now = datetime.now(timezone.utc).isoformat()
    mapping = json.loads((ROOT / '.plan/repo-map.json').read_text())
    plan = ctl.plan_for(plan_id)
    path = ROOT / f'.plan/claims/{plan_id}.lock'
    if path.exists():
        existing = json.loads((path / 'owner.json').read_text())
        assert existing['agent_session'] == OWNER and existing['plan_id'] == plan_id
    else:
        path.mkdir()
        value = {'agent_session': OWNER, 'plan_id': plan_id, 'started_at': now,
                 'purpose': 'One serial current-source closure of the approved P08 shared integration',
                 'work_roots': [name for key in plan['scope_keys'] for name in mapping['scopes'][key]],
                 'base_source_digest': ctl.router.snapshot_for_plan(ROOT, plan, ctl.INDEX)}
        (path / 'owner.json').write_text(json.dumps(value, indent=2) + '\n')
    measurement = ROOT / '.plan/claims/measurement.lock'
    assert not measurement.exists()
    measurement.mkdir()
    (measurement / 'owner.json').write_text(json.dumps({'agent_session': OWNER, 'plan_id': plan_id,
        'started_at': now, 'purpose': 'Serial mandatory C08 verification; no concurrent build or measurement'}, indent=2) + '\n')


def finish(plan_id):
    evidence = json.loads((ROOT / f'.plan/evidence/{plan_id}.json').read_text())
    assert evidence['status'] == 'PASS' and all(g['status'] == 'PASS' for g in evidence['gates'])
    for name in ('measurement', plan_id):
        path = ROOT / f'.plan/claims/{name}.lock'
        value = json.loads((path / 'owner.json').read_text())
        assert value['agent_session'] == OWNER and value['plan_id'] == plan_id
        assert [p.name for p in path.iterdir()] == ['owner.json']
        (path / 'owner.json').unlink()
        path.rmdir()
    record = ROOT / '.plan/changes/P08-C08-shared-integration.json'
    value = json.loads(record.read_text())
    value.setdefault('revalidation', {})[plan_id] = {'evidence': f'.plan/evidence/{plan_id}.json',
        'tested_at': evidence['tested_at'], 'assertions': sum(g['assertions'] for g in evidence['gates'])}
    record.write_text(json.dumps(value, indent=2) + '\n')


action, plan_id = sys.argv[1:]
assert plan_id in ORDER
assert action in ('start', 'finish')
{'start': own, 'finish': finish}[action](plan_id)
print(json.dumps({'claim_action': action, 'plan_id': plan_id, 'root_owner': OWNER}))
