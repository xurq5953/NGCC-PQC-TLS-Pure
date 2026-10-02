#!/usr/bin/env python3
"""Read-only plan router. Does not run repo code, tests, builds, or write state."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import sys
from typing import Any

PACK = Path(__file__).resolve().parents[1]
IGNORED = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', '.pytest_cache',
           '.mypy_cache', '.ruff_cache', '.runtime', '.cache', 'build', 'dist',
           '.next', 'coverage'}
MAX_FILES = 100000

def read_json(path: Path) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict:
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs)

def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def safe_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or relative in ('.', './'):
        raise ValueError('scope/artifact requires non-empty relative path, not repository root')
    normal = relative.replace('\\', '/')
    p = Path(normal)
    if p.is_absolute() or PureWindowsPath(relative).drive or '..' in p.parts:
        raise ValueError(f'unsafe relative path: {relative}')
    target = (root / p).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f'path or symlink escapes repository: {relative}') from exc
    return target

def snapshot_paths(root: Path, paths: list[str]) -> dict[str, Any]:
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise ValueError('scope paths must be a non-empty string array')
    rows: list[str] = []
    file_count = 0
    def walk(path: Path, label: str, ancestors: frozenset[Path]) -> None:
        nonlocal file_count
        resolved = path.resolve()
        try:
            resolved.relative_to(root.resolve())
        except ValueError as exc:
            raise ValueError(f'source symlink escapes repository: {label}') from exc
        if path.is_symlink():
            rows.append('L\0' + label + '\0' + os.readlink(path))
        if not path.exists():
            rows.append('M\0' + label)
        elif path.is_file():
            file_count += 1
            if file_count > MAX_FILES:
                raise ValueError('scope exceeds file limit; narrow repo-map, do not scan the entire disk')
            rows.append('F\0' + label + '\0' + sha_file(path))
        elif path.is_dir():
            if resolved in ancestors:
                raise ValueError(f'source symlink cycle: {label}')
            rows.append('D\0' + label)
            for child in sorted(path.iterdir(), key=lambda x: x.name):
                if child.name not in IGNORED and child.suffix not in ('.pyc', '.pyo'):
                    walk(child, label + '/' + child.name, ancestors | {resolved})
        else:
            raise ValueError(f'unsupported source file type: {label}')
    for name in sorted(set(paths)):
        safe_path(root, name)
        walk(root / name.replace('\\', '/'), name.replace('\\', '/'), frozenset())
    raw = '\n'.join(rows).encode('utf-8')
    return {'paths': sorted(set(paths)), 'sha256': hashlib.sha256(raw).hexdigest(),
            'present_files': file_count}

def load_map(root: Path, index: dict, allow_defaults: bool = False) -> dict:
    path = root / '.plan/repo-map.json'
    if not path.exists():
        if allow_defaults:
            return index['scope_defaults']
        raise ValueError('missing .plan/repo-map.json; P01 must bind scopes before evidence can pass')
    doc = read_json(path)
    scopes = doc.get('scopes')
    if not isinstance(scopes, dict):
        raise ValueError('repo-map requires object field scopes')
    for name in index['scope_defaults']:
        if name not in scopes:
            raise ValueError('repo-map missing scope: ' + name)
        snapshot_paths(root, scopes[name])  # validates containment and mapping types
    return scopes

def snapshot_for_plan(root: Path, plan: dict, index: dict, allow_defaults: bool = False) -> dict:
    mapping = load_map(root, index, allow_defaults)
    result = {key: snapshot_paths(root, mapping[key]) for key in plan['scope_keys']}
    result['_gate_registration'] = snapshot_paths(root, [f".plan/gates/{plan['id']}.json"])
    return result

def check_evidence(root: Path, plan: dict, index: dict, completed: dict[str, dict]) -> tuple[str, list[str]]:
    pid = plan['id']
    ep = root / f'.plan/evidence/{pid}.json'
    if not ep.exists():
        mapping = load_map(root, index, allow_defaults=True)
        has_code = any(snapshot_paths(root, mapping[s])['present_files'] > 0 for s in plan['scope_keys'])
        return ('RECONCILE_EXISTING' if has_code else 'NOT_STARTED', ['no gate evidence; never infer PASS from files'])
    evidence = read_json(ep)
    if evidence.get('status') == 'BLOCKED':
        return 'BLOCKED', [str(evidence.get('blocker', 'unspecified blocker; needs clarification'))]
    if evidence.get('status') != 'PASS':
        return 'RECONCILE_EXISTING', ['evidence does not claim a completed verification']
    errors = []
    if evidence.get('plan_id') != pid or evidence.get('pack_version') != index['pack_version']:
        errors.append('plan id or pack version mismatch')
    project_file = root / '.plan/project.json'
    project = read_json(project_file) if project_file.exists() else {}
    if not project.get('project_id') or evidence.get('project_id') != project['project_id']:
        errors.append('project identity missing/mismatched')
    if not evidence.get('tested_at'):
        errors.append('missing test time')
    current_snapshot = snapshot_for_plan(root, plan, index)
    if evidence.get('source_snapshot') != current_snapshot:
        errors.append('current source/registration snapshot differs')
    if any(current_snapshot[key]['present_files'] < 1 for key in plan['scope_keys']):
        errors.append('one or more required source scopes have no files')
    mapping_doc = read_json(root / '.plan/repo-map.json')
    if mapping_doc.get('project_id') != project.get('project_id'):
        errors.append('repo-map project identity differs')
    dep_hash = evidence.get('dependency_evidence_sha256', {})
    for dep in plan['depends_on']:
        p = root / f'.plan/evidence/{dep}.json'
        if completed.get(dep, {}).get('status') != 'PASS' or not p.is_file() or dep_hash.get(dep) != sha_file(p):
            errors.append('dependency evidence changed/not PASS: ' + dep)
    artifacts = evidence.get('artifacts')
    known = {}
    if not isinstance(artifacts, list) or not artifacts:
        errors.append('missing hashed artifacts')
    else:
        for a in artifacts:
            if not isinstance(a, dict):
                errors.append('invalid artifact entry'); continue
            name = a.get('path')
            p = safe_path(root, name)
            if name in known:
                errors.append('duplicate artifact path: ' + name)
            known[name] = a
            if not p.is_file() or sha_file(p) != a.get('sha256'):
                errors.append('artifact missing/changed: ' + name)
    gates = evidence.get('gates', [])
    if not isinstance(gates, list):
        gates = []; errors.append('gates must be array')
    table = {}
    for g in gates:
        if not isinstance(g, dict) or not isinstance(g.get('id'), str):
            errors.append('invalid gate entry'); continue
        if g['id'] in table:
            errors.append('duplicate gate id: ' + g['id'])
        table[g['id']] = g
    for gate_id in plan['required_gates']:
        g = table.get(gate_id, {})
        n = g.get('assertions', 0)
        cmd = g.get('command')
        if (g.get('status') != 'PASS' or g.get('exit_code') != 0
            or type(n) is not int or n < 1 or not isinstance(cmd, list) or not cmd
            or not all(isinstance(x, str) and x for x in cmd)
            or g.get('log') not in known):
            errors.append('required gate missing/invalid/unexecuted: ' + gate_id)
    return ('STALE', errors) if errors else ('PASS', ['evidence, snapshots and artifact hashes match'])

def inspect(root: Path, index: dict) -> dict:
    results: dict[str, dict] = {}
    for plan in index['plans']:
        pid = plan['id']
        missing = [d for d in plan['depends_on'] if results.get(d, {}).get('status') != 'PASS']
        if missing:
            state, why = 'WAITING_DEPENDENCIES', ['requires PASS: ' + ', '.join(missing)]
        else:
            try:
                state, why = check_evidence(root, plan, index, results)
            except (ValueError, OSError, TypeError, KeyError) as exc:
                state, why = 'RECONCILE_EXISTING', ['invalid/missing evidence mapping: ' + str(exc)]
        claim = root / f'.plan/claims/{pid}.lock'
        if claim.exists():
            state, why = 'IN_PROGRESS', ['claim exists; never auto-delete/take over', *why]
        results[pid] = {'id': pid, 'file': plan['file'], 'status': state, 'reasons': why}
    candidates = [p for p in index['default_order'] if results[p]['status'] in
                  ('NOT_STARTED', 'RECONCILE_EXISTING', 'STALE')]
    blocked = [p for p in index['default_order'] if results[p]['status'] == 'BLOCKED']
    next_id = candidates[0] if candidates else (blocked[0] if blocked else None)
    mode = None
    if next_id:
        mode = {'NOT_STARTED': 'IMPLEMENT', 'RECONCILE_EXISTING': 'INSPECT_THEN_VERIFY',
                'STALE': 'REVALIDATE_BEFORE_EDIT', 'BLOCKED': 'RESOLVE_BLOCKER'}[results[next_id]['status']]
    prep = [p['id'] for p in index['plans'] if p['id'] == 'P08'
            and results['P02']['status'] == 'PASS' and results[p['id']]['status'] == 'WAITING_DEPENDENCIES']
    return {'read_only': True, 'repo': str(root), 'pack_version': index['pack_version'],
            'plans': list(results.values()), 'ready_plans': candidates, 'blocked_plans': blocked,
            'prep_only': prep, 'next_plan': next_id, 'recommended_action': mode,
            'all_pass': all(r['status'] == 'PASS' for r in results.values()),
            'warning': 'No tests/runtime commands were executed. Matching evidence is not a proof of correctness.'}

def resolve_repo(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.environ.get('PQFIN_REPO_ROOT'):
        return Path(os.environ['PQFIN_REPO_ROOT']).expanduser().resolve()
    binding = PACK / 'repo_binding.local.json'
    if binding.is_file():
        doc = read_json(binding)
        if doc.get('repo_root'):
            return Path(doc['repo_root']).expanduser().resolve()
    cwd = Path.cwd().resolve()
    if cwd == PACK or PACK in cwd.parents:
        return None
    for candidate in (cwd, *cwd.parents):
        binding = candidate / '.plan/repo_binding.local.json'
        if binding.is_file():
            doc = read_json(binding)
            if doc.get('repo_root'):
                return Path(doc['repo_root']).expanduser().resolve()
        if (candidate / '.git').exists():
            return candidate
    return None

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', help='Explicit authorized repository root; never auto-created')
    parser.add_argument('--json', action='store_true', help='Print machine-readable decision')
    parser.add_argument('--snapshot', metavar='PXX', help='Only print expected current source snapshot')
    args = parser.parse_args()
    try:
        index = read_json(PACK / 'plan_index.json')
        root = resolve_repo(args.repo)
        if root is None or not root.is_dir() or root == PACK:
            print(json.dumps({'status': 'NEEDS_REPO_BINDING', 'read_only': True,
                              'message': 'Supply --repo for an existing authorized code directory; Plan folder is not it.'}, ensure_ascii=False, indent=2))
            return 2
        if args.snapshot:
            plan = next((p for p in index['plans'] if p['id'] == args.snapshot), None)
            if plan is None:
                raise ValueError('unknown plan id: ' + args.snapshot)
            print(json.dumps(snapshot_for_plan(root, plan, index), ensure_ascii=False, indent=2))
            return 0
        result = inspect(root, index)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print('READ-ONLY PLAN ROUTER | ' + str(root))
            for row in result['plans']:
                print(f"{row['id']:4} {row['status']:24} {row['reasons'][0]}")
            print('NEXT:', result['next_plan'], '| ACTION:', result['recommended_action'])
            print('READY:', ', '.join(result['ready_plans']) or '(none)')
            print('PREP ONLY (not completion):', ', '.join(result['prep_only']) or '(none)')
            print(result['warning'])
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'ROUTER_ERROR', 'read_only': True, 'error': str(exc)}, ensure_ascii=False))
        return 2

if __name__ == '__main__':
    raise SystemExit(main())
