"""Bounded metadata-only inspection of this fixed P07 formal G02 failure."""
import asyncio
import contextlib
import io
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

REPORT = ROOT / '.plan/evidence/raw/P07/20261003T031853-b0588c6f2812/P07-G02.json'


async def inspect():
    report = json.loads(REPORT.read_text(encoding='utf-8'))
    assert report['gate_id'] == 'P07-G02' and report['status'] == 'FAIL'
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.domain.models import Dataset, RunMetadata, RunEventRecord
        from app.business.pqc.orchestration import runtime_files
        datasets = await Dataset.filter(seed=0x5070002, state='FROZEN').limit(17).values('dataset_id','owner_id')
        assert len(datasets) == 1
        rows = await RunMetadata.filter(
            dataset_id=datasets[0]['dataset_id'], owner_id=datasets[0]['owner_id']
        ).order_by('created_at').limit(17).values('run_id', 'dataset_id', 'state', 'owner_id', 'result_snapshot')
        assert len(rows) == 1
        output = []
        for row in rows:
            run_id = str(row['run_id'])
            result = row['result_snapshot'] or {}
            root = runtime_files.run_directory(run_id)
            observations = json.loads(runtime_files.read(root / 'observations.json')) if (root / 'observations.json').exists() else []
            events = await RunEventRecord.filter(run_id=row['run_id']).order_by('-seq').limit(8).values('seq', 'event_snapshot')
            output.append({
                'run_id': run_id, 'dataset_id': str(row['dataset_id']), 'state': row['state'],
                'counts': result.get('counts'), 'error_code': (result.get('error') or {}).get('error_code'),
                'timings': result.get('timings'), 'packet_files': len(list(root.glob('packet-*.json'))),
                'attempts': [{key: attempt.get(key) for key in ('attempt_id','packet_id','request_id','state','http_status','reason_code','duplicate')} for attempt in result.get('attempts', [])],
                'observations': [{
                    'packet_id': obs.get('packet_id'), 'outcome': obs.get('outcome'),
                    'http_status': obs.get('http_status'),
                    'transport': {key: (obs.get('transport') or {}).get(key) for key in ('outcome','curl_exit_code','http_status','curl_write_out')},
                    'error_code': ((obs.get('transport') or {}).get('error') or {}).get('error_code')
                } for obs in observations],
                'events': [{'seq': event['seq'], **{key:event['event_snapshot'].get(key) for key in ('event_type','state','reason_code')}} for event in events]
            })
        return {'diagnostic_only': True, 'report': REPORT.relative_to(ROOT).as_posix(), 'runs': output, 'no_mutation': True, 'no_resend': True}
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(inspect())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {'diagnostic_only': True, 'error': _safe_failure(error)}
(ROOT / '.plan/reviews/P07-formal-G02-diagnostic.json').write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
print(json.dumps(result, default=str, separators=(',',':')))
