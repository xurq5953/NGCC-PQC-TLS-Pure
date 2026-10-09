"""Refresh exact genuine P01 TLS report provenance without changing TLS policy."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
evidence = json.loads((ROOT / '.plan/evidence/P01.json').read_text())
assert evidence['status'] == 'PASS' and all(g['status'] == 'PASS' for g in evidence['gates'])
artifacts = [a for a in evidence['artifacts'] if a['path'].endswith('/P01-G04-tls.json')]
assert len(artifacts) == 1
artifact = artifacts[0]
path = ROOT / artifact['path']
assert path.is_file() and path.resolve().is_relative_to(ROOT)
new = hashlib.sha256(path.read_bytes()).hexdigest()
assert new == artifact['sha256']
gateway = ROOT / 'profiles/tls/gateway.py'
text = gateway.read_text(encoding='utf8')
matches = re.findall(r'_EXPECTED_P01_TLS_EVIDENCE_SHA256 = "([0-9a-f]{64})"', text)
assert len(matches) == 1
old = matches[0]
profiles = ROOT / 'profiles/tls/profiles.json'
raw = profiles.read_text(encoding='utf8')
document = json.loads(raw)
assert len(document['profiles']) == 2
assert all(p['source_build_evidence']['evidence_sha256'] == old for p in document['profiles'])
assert text.count(old) == 1 and raw.count(old) == 2 and old != new
gateway.write_text(text.replace(old, new), encoding='utf8')
profiles.write_text(raw.replace(old, new), encoding='utf8')
record = ROOT / '.plan/changes/P08-C08-shared-integration.json'
value = json.loads(record.read_text())
value['TLS_exact_report_refresh'] = {'refreshed_at': datetime.now(timezone.utc).isoformat(),
    'old_sha256': old, 'new_sha256': new, 'genuine_artifact': artifact['path'],
    'CA_certificates_and_native_binaries_changed': False, 'TLS_policy_changed': False}
value['additional_shared_fix'] = {'file': 'scripts/bootstrap/framework/manage.sh',
    'reason': 'Actual P01-G06 restart exposed missing tools import for discovered business modules',
    'change': 'Explicit bound workspace and staged-project PYTHONPATH, matching the original bank runtime pattern',
    'auth_and_TLS_guards_changed': False}
value['P09_G05_fixture_realization'] = {'first_run_items': 100, 'second_run_items': 1,
    'reason': 'Existing reviewed P07 bank response-hold and wait helper both require exactly 100 accepted items',
    'scope': 'Preserve fixed stimulus and all serial/lease/cancellation requirements; no P07 helper source change'}
record.write_text(json.dumps(value, indent=2)+'\n')
print(json.dumps({'status': 'EXACT_GENUINE_TLS_REPORT_REPINNED', 'artifact': artifact['path'], 'sha256': new}))
