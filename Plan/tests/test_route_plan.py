"""Synthetic temporary-repo tests. These do NOT test the financial application."""
from __future__ import annotations
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

PACK = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('route_plan', PACK / 'tools/route_plan.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
INDEX = r.read_json(PACK / 'plan_index.json')

def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding='utf-8')

class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        write_json(self.root / '.plan/project.json', {'project_id': 'synthetic-router-test'})
        write_json(self.root / '.plan/repo-map.json', {'version': 1, 'project_id': 'synthetic-router-test', 'scopes': INDEX['scope_defaults']})

    def tearDown(self):
        self.tmp.cleanup()

    def complete(self, pid):
        plan = next(p for p in INDEX['plans'] if p['id'] == pid)
        for scope in plan['scope_keys']:
            for name in INDEX['scope_defaults'][scope]:
                path = self.root / name
                if path.suffix:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if not path.exists():
                        path.write_text('synthetic source fixture', encoding='utf-8')
                else:
                    path.mkdir(parents=True, exist_ok=True)
                    (path / 'source.fixture').write_text('synthetic source fixture', encoding='utf-8')
        write_json(self.root / f'.plan/gates/{pid}.json', {'synthetic_only': True, 'gates': plan['required_gates']})
        log = self.root / f'.plan/evidence/raw/{pid}/synthetic.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text('Synthetic router evidence; NOT an application test.', encoding='utf-8')
        rel = log.relative_to(self.root).as_posix()
        evidence = {'plan_id': pid, 'pack_version': INDEX['pack_version'], 'status': 'PASS',
                    'project_id': 'synthetic-router-test', 'tested_at': 'synthetic-fixture',
                    'source_snapshot': r.snapshot_for_plan(self.root, plan, INDEX),
                    'dependency_evidence_sha256': {d: r.sha_file(self.root / f'.plan/evidence/{d}.json') for d in plan['depends_on']},
                    'artifacts': [{'path': rel, 'sha256': r.sha_file(log)}],
                    'gates': [{'id': g, 'status': 'PASS', 'exit_code': 0, 'assertions': 1,
                               'command': ['synthetic-test-not-executed-by-router'], 'log': rel} for g in plan['required_gates']]}
        write_json(self.root / f'.plan/evidence/{pid}.json', evidence)

    def through(self, n):
        for p in INDEX['plans'][:n]:
            self.complete(p['id'])

    def result(self):
        return r.inspect(self.root, INDEX)

    def state(self, pid):
        return next(x['status'] for x in self.result()['plans'] if x['id'] == pid)

    def mutate_evidence(self, pid, fn):
        p = self.root / f'.plan/evidence/{pid}.json'
        data = r.read_json(p); fn(data); write_json(p, data)

    def test_empty_repo_starts_p01(self):
        self.assertEqual(self.result()['next_plan'], 'P01')
        self.assertEqual(self.result()['ready_plans'], ['P01'])

    def test_after_p02_parallel_ready(self):
        self.through(2)
        self.assertEqual(self.result()['ready_plans'], ['P03', 'P06'])
        self.assertEqual(self.result()['prep_only'], ['P08'])

    def test_after_p03_ready(self):
        self.through(3)
        self.assertEqual(self.result()['ready_plans'], ['P04', 'P05', 'P06'])

    def test_all_pass(self):
        self.through(10)
        self.assertTrue(self.result()['all_pass'])
        self.assertIsNone(self.result()['next_plan'])

    def test_changed_source_stales_descendants(self):
        self.through(7)
        (self.root / 'native/core/source.fixture').write_text('changed', encoding='utf-8')
        self.assertEqual(self.state('P03'), 'STALE')
        self.assertEqual(self.state('P04'), 'WAITING_DEPENDENCIES')
        self.assertEqual(self.result()['recommended_action'], 'REVALIDATE_BEFORE_EDIT')

    def test_added_source_detected(self):
        self.through(3)
        (self.root / 'native/core/added.c').write_text('new', encoding='utf-8')
        self.assertEqual(self.state('P03'), 'STALE')

    def test_empty_gate_assertions_rejected(self):
        self.complete('P01')
        self.mutate_evidence('P01', lambda e: e['gates'][0].update(assertions=0))
        self.assertEqual(self.state('P01'), 'STALE')

    def test_missing_gate_rejected(self):
        self.complete('P01')
        self.mutate_evidence('P01', lambda e: e['gates'].pop())
        self.assertEqual(self.state('P01'), 'STALE')

    def test_log_tamper_detected(self):
        self.complete('P01')
        (self.root / '.plan/evidence/raw/P01/synthetic.log').write_text('changed', encoding='utf-8')
        self.assertEqual(self.state('P01'), 'STALE')

    def test_dependency_evidence_changed(self):
        self.through(2)
        self.mutate_evidence('P01', lambda e: e.update(extra_note='new evidence version'))
        self.assertEqual(self.state('P01'), 'PASS')
        self.assertEqual(self.state('P02'), 'STALE')

    def test_existing_without_evidence_reconcile(self):
        p = self.root / 'scripts/bootstrap/existing.py'
        p.parent.mkdir(parents=True); p.write_text('existing code', encoding='utf-8')
        self.assertEqual(self.state('P01'), 'RECONCILE_EXISTING')

    def test_claim_not_stolen(self):
        p = self.root / '.plan/claims/P01.lock'; p.mkdir(parents=True)
        self.assertEqual(self.state('P01'), 'IN_PROGRESS')
        self.assertTrue(p.exists())
        self.assertEqual(self.result()['ready_plans'], [])

    def test_blocked_allows_independent_plan(self):
        self.through(3)
        write_json(self.root / '.plan/evidence/P04.json', {'status': 'BLOCKED', 'blocker': 'EXTERNAL_SOURCE_REQUIRED'})
        self.assertEqual(self.result()['next_plan'], 'P05')
        self.assertEqual(self.result()['blocked_plans'], ['P04'])

    def test_path_traversal_and_absolute_rejected(self):
        for name in ['../escape', '/etc/passwd', 'C:\\Users\\data', '.']:
            with self.assertRaises(ValueError):
                r.safe_path(self.root, name)

    def test_duplicate_json_keys_rejected(self):
        p = self.root / 'duplicate.json'; p.write_text('{"x":1,"x":2}', encoding='utf-8')
        with self.assertRaises(ValueError):
            r.read_json(p)

    def test_read_only_no_files_written(self):
        before = sorted((p.relative_to(self.root).as_posix(), r.sha_file(p)) for p in self.root.rglob('*') if p.is_file())
        self.result()
        after = sorted((p.relative_to(self.root).as_posix(), r.sha_file(p)) for p in self.root.rglob('*') if p.is_file())
        self.assertEqual(before, after)

    def test_cache_files_ignored(self):
        self.complete('P01')
        p = self.root / 'scripts/bootstrap/__pycache__/sample.pyc'
        p.parent.mkdir(); p.write_bytes(b'cache')
        self.assertEqual(self.state('P01'), 'PASS')

    def test_gate_registration_change_stale(self):
        self.complete('P01')
        write_json(self.root / '.plan/gates/P01.json', {'modified': True})
        self.assertEqual(self.state('P01'), 'STALE')

    def test_deleted_scope_detected(self):
        self.through(3)
        (self.root / 'native/core/source.fixture').unlink()
        self.assertEqual(self.state('P03'), 'STALE')

    def test_map_identity_mismatch(self):
        self.complete('P01')
        p = self.root / '.plan/repo-map.json'; d = r.read_json(p); d['project_id'] = 'other'; write_json(p, d)
        self.assertEqual(self.state('P01'), 'STALE')

if __name__ == '__main__':
    unittest.main(verbosity=2)
