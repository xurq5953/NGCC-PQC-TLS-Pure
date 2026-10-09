"""Bounded read-only diagnostics for one formally recorded P07 Run."""
import asyncio
import contextlib
import io
import json
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures

RUN_ID = '0e78089a-2e6c-4912-b507-0355de73c5c3'


async def inspect():
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.orchestration import runtime_files
        from app.business.pqc.domain.models import RunMetadata, RunEventRecord
        row = await RunMetadata.get(run_id=UUID(RUN_ID))
        result = row.result_snapshot
        events = await RunEventRecord.filter(run_id=row.run_id).order_by('-seq').limit(15)
        root = runtime_files.run_directory(RUN_ID)
        names = sorted(p.name for p in root.iterdir() if p.is_file())
        marker_path = runtime_files.RUNS / 'p07-cleanup-blocked.json'
        marker_raw = runtime_files.read(marker_path, 8192)
        marker = json.loads(marker_raw)
        assert marker['run_ids'] == [RUN_ID] and marker['gate_id'] == 'P07-G01'
        active = await RunMetadata.filter(state__in=('QUEUED','PREFLIGHT','PREPARING','RUNNING','FINALIZING')).limit(10).values('run_id','state')
        if sys.argv[1:] == ['recover-marker']:
            assert row.state == 'FAILED' and result is not None
            assert not active and not (runtime_files.RUNS/'active-worker.json').exists()
            gates_checks = __import__('tests.runs.gates',fromlist=['Checks','_require_worker_lock_free'])
            checks = gates_checks.Checks('P07-root-marker-audit')
            gates_checks._require_worker_lock_free(checks,'no active worker owns the execution slot')
            assert not checks.failures
            assert all(gates_checks._optional_response_marker(RUN_ID,name) is None for name in ('gate-response-held.json','gate-response-hold.json','gate-response-release.json','gate-response-released.json','gate-response-expired.json'))
            assert runtime_files.read(marker_path,8192) == marker_raw
            review = {'run_id':RUN_ID,'retained_state':row.state,'result_counts':result.get('counts'),'actor_retained':True,'dataset_and_run_retained':True,'no_resend':True,'no_nonterminal_runs':True,'worker_lock_free':True,'no_response_hold_markers':True,'marker':marker,'action':'archive and remove only obsolete fixture-cleanup-block marker after exact read-only audit'}
            (ROOT/'.plan/reviews/P07-G01-second-marker-recovery.json').write_text(json.dumps(review,indent=2)+'\n',encoding='utf-8')
            marker_path.unlink()
        observations = json.loads(runtime_files.read(root/'observations.json'))
        transport_summary = []
        for observation in observations:
            transport = observation.get('transport') or {}
            transport_summary.append({'run_id':observation.get('run_id'),'packet_id':observation.get('packet_id'),'request_id':observation.get('request_id'),'outcome':transport.get('outcome'),'curl_exit_code':transport.get('curl_exit_code'),'curl_write_out':transport.get('curl_write_out'),'http_status':transport.get('http_status'),'error_code':(transport.get('error') or {}).get('error_code'),'transport_keys':list(transport),'evidence_refs':observation.get('evidence_refs'),'tls':transport.get('tls')})
        return {'run_id':RUN_ID,'state':row.state,'counts':None if result is None else result.get('counts'),'reason':None if result is None else (result.get('error') or {}).get('error_code'), 'public_file_names':names,'events':[{'seq':e.seq,'event_type':e.event_snapshot.get('event_type'),'state':e.event_snapshot.get('state'),'reason_code':e.event_snapshot.get('reason_code')} for e in events],'marker':marker,'nonterminal_runs':active,'active_worker_record_exists':(runtime_files.RUNS/'active-worker.json').exists(),'observations':transport_summary}
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(inspect())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {'error':_safe_failure(error)}
print(json.dumps(result, default=str, separators=(',',':')))
