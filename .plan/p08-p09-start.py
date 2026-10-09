"""Root-owned stage barriers, approved seed and single frontend boundary."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import planctl as ctl

OWNER = '01a0fc30-0b8c-7122-ada0-e26b3d7a13e4'
def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

for name in ('P08', 'P09'):
    claim = json.loads((ROOT / f'.plan/claims/{name}.lock/owner.json').read_text())
    assert claim['agent_session'] == OWNER and claim['plan_id'] == name
assert not (ROOT / '.plan/claims/measurement.lock').exists()
states = {}
for plan in ctl.INDEX['plans'][:7]:
    status, reasons = ctl.router.check_evidence(ROOT, plan, ctl.INDEX, states)
    assert status == 'PASS', (plan['id'], reasons)
    states[plan['id']] = {'status': status}
now = datetime.now(timezone.utc).isoformat()
write(ROOT / '.plan/reviews/P08-P09-S01-baseline.json', {
    'recorded_at': now, 'repository': str(ROOT), 'predecessors': states,
    'P07_evidence_sha256': hashlib.sha256((ROOT / '.plan/evidence/P07.json').read_bytes()).hexdigest(),
    'claims_owned': ['P08', 'P09'], 'measurement_free': True,
    'P08': {'barrier': 'S01_COMPLETE_S02_IN_PROGRESS', 'reuse': ['existing login/layout', 'Naive UI', 'ECharts', 'P02 generated boundary', 'P07 API and singleton store draft']},
    'P09': {'barrier': 'S01_FROZEN_S02_IMPLEMENTATION_AUTHORIZED', 'matrix': '.plan/prep/P09-exact-gate-implementation-blueprint.json',
            'matrix_sha256': hashlib.sha256((ROOT / '.plan/prep/P09-exact-gate-implementation-blueprint.json').read_bytes()).hexdigest()},
    'shared_files': 'root only', 'formal_tests_run': False})
write(ROOT / '.plan/changes/P08-C08-shared-integration.json', {
    'plan_id': 'P08', 'recorded_at': now, 'status': 'IMPLEMENTATION_UPSTREAM_REVALIDATION_PENDING',
    'affected_plans': ['P01', 'P02', 'P03', 'P04', 'P05', 'P06', 'P07', 'P08', 'P09'],
    'shared_files': ['app/business/pqc/module.py', 'app/business/pqc/init_data.py',
      'web/src/router/elegant/imports.ts', 'web/src/router/elegant/routes.ts', 'web/src/router/elegant/transform.ts',
      'web/src/typings/elegant-router.d.ts', 'web/src/locales/langs/zh-cn.ts', 'web/src/locales/langs/en-us.ts'],
    'schema_version': '1.0.0', 'schema_changes': [], 'migration_changes': [],
    'authorization': '.plan/changes/P08-RBAC-user-authorization.json',
    'TLS_reference_refresh': '.plan/prep/P08-P01-TLS-revalidation-provenance.json',
    'revalidation_order': ['P01', 'exact new P01-G04 report SHA refresh in three P05 references', 'P02', 'P03', 'P06', 'P04', 'P05', 'P07', 'P09', 'P08']})
service = ROOT / 'web/src/service/pqc'
assert not service.exists()
service.mkdir(parents=True)
for name in ('api.ts', 'types.ts', 'store.ts', 'observations.ts'):
    source = (ROOT / '.plan/prep/p08' / name).read_text(encoding='utf-8')
    source = source.replace("'../p08-view-types'", "'./view-types'")
    source = source.replace("defineStore('pqc-run-prep'", "defineStore('pqc-run'")
    source = source.replace('/** P08 prep-only control API adapter. Do not import this draft from web/src. */', '/** Single authenticated control API boundary for the PQC views. */')
    source = source.replace('/** P08 prep-only singleton Run store; not wired into web/src or a route yet. */', '/** Shared Run state and bounded, cancellable control polling. */')
    (service / name).write_text(source, encoding='utf-8')
shutil.copyfile(ROOT / '.plan/prep/p08-view-types.ts', service / 'view-types.ts')
generated = service / 'generated'
generated.mkdir()
for name, source in (('contracts.ts', 'contracts/v1/generated/contracts.ts'), ('boundary.ts', 'contracts/v1/generated/boundary.ts'), ('defs.json', 'contracts/v1/defs.json'), ('errors.json', 'contracts/v1/errors.json')):
    shutil.copyfile(ROOT / source, generated / name)
    assert (ROOT / source).read_bytes() == (generated / name).read_bytes()
approval_path = ROOT / '.plan/changes/P08-RBAC-user-authorization.json'
approval = json.loads(approval_path.read_text())
assert approval['human_answer'] == '批准应用该菜单与角色补丁'
draft = ROOT / approval['proposal']
assert hashlib.sha256(draft.read_bytes()).hexdigest() == approval['proposal_sha256']
seed = ROOT / 'app/business/pqc/init_data.py'
assert not seed.exists()
seed.write_text(draft.read_text(encoding='utf-8').replace('Reviewable P08 menu/role seed proposal; not imported by the application.', 'Idempotent approved PQC menus and self-scoped operator role.'), encoding='utf-8')
module = ROOT / 'app/business/pqc/module.py'
source = module.read_text(encoding='utf-8')
assert 'init=init' not in source
source = source.replace('from .business.control import router', 'from .business.control import router\nfrom .init_data import init')
source = source.replace("name='pqc', title=", "init=init,\n    name='pqc', title=")
module.write_text(source, encoding='utf-8')
approval.update(status='USER_APPROVED_SOURCE_APPLIED_RUNTIME_PENDING', applied_at=now,
                actual_source_sha256={name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in approval['files']})
write(approval_path, approval)
mapping = json.loads((ROOT / '.plan/repo-map.json').read_text())
mapping['scopes']['business'].append('app/business/pqc/init_data.py')
for name in json.loads((ROOT / '.plan/changes/P08-C08-shared-integration.json').read_text())['shared_files'][2:]:
    if name not in mapping['scopes']['frontend_pqc']:
        mapping['scopes']['frontend_pqc'].append(name)
write(ROOT / '.plan/repo-map.json', mapping)
print(json.dumps({'P08': 'S02 boundary promoted; fixes pending', 'P09': 'S01 matrix frozen', 'seed': 'approved source applied, runtime pending'}))
