"""Read one fixed private Guard log; emit only closed diagnostic flags."""
from pathlib import Path
import ast
import hashlib
import json
import re

root = Path(__file__).resolve().parents[1]
runtime = Path('/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c')
path = runtime / 'tls-payments/application/logs/guard.log'
assert path.resolve() == path and not path.is_symlink()
assert path.stat().st_size < 1024 * 1024
known = ('config.json', 'sensitive_file', 'Suspicious', 'suspicious', 'penetration', 'URL', 'path', '403', 'rate limit', 'banned')
rows = []
for raw in path.read_bytes().splitlines()[-64:]:
    value = raw.decode('utf-8', errors='replace')
    if 'config.json' not in value:
        continue
    stamp = re.search(r'2026-10-03[ T][0-9:,.-]+', value)
    route = re.search(r'/api/v1/business/pqc/v1/runs/([0-9a-f-]{36})/artifacts/config\.json', value)
    rows.append({'timestamp': stamp.group(0) if stamp else None,
                 'run_id': route.group(1) if route else None,
                 'line_sha256': hashlib.sha256(raw).hexdigest(),
                 'flags': [term for term in known if term in value]})
report = {'diagnostic_only': True, 'route_basename': 'config.json', 'log_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'matching_rows': rows}
source = runtime / 'framework/venv/lib/python3.12/site-packages/guard_core/handlers/suspatterns_handler.py'
code = source.read_bytes()
report['installed_detector_sha256'] = hashlib.sha256(code).hexdigest()
report['source_regex_matches'] = []
for node in ast.walk(ast.parse(code)):
    if not isinstance(node, ast.Tuple) or len(node.elts) != 3:
        continue
    pattern, _, category = node.elts
    if not isinstance(pattern, ast.Constant) or not isinstance(pattern.value, str) or not isinstance(category, ast.Constant) or category.value != 'sensitive_file':
        continue
    if re.search(pattern.value, '/api/v1/business/pqc/v1/runs/11111111-1111-4111-8111-111111111111/artifacts/config.json'):
        report['source_regex_matches'].append({'category': category.value, 'pattern': pattern.value})
(root / '.plan/reviews/P07-G06-guard-diagnostic.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report))
