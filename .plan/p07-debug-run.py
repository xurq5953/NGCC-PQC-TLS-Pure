"""One genuine controlled diagnostic Run; record exception locations, not payloads."""
import asyncio
import contextlib
import io
import json
import re
import sys
import threading
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures, gates

exception_locations = []
TARGETS = {
    str(ROOT/'app/business/pqc/transport/client.py'),
    str(ROOT/'worker/pqc/lease.py'),
    str(ROOT/'native/core/process_control.py'),
}


def trace(frame, event, arg):
    if frame.f_code.co_filename in TARGETS and event == 'exception' and len(exception_locations) < 50:
        kind, error, _ = arg
        if kind.__name__ not in {'StopIteration', 'StopAsyncIteration'}:
            item = {'source':str(Path(frame.f_code.co_filename).relative_to(ROOT)), 'line':frame.f_lineno, 'type':kind.__name__}
            if frame.f_code.co_name == 'process_workspace' and kind is ValueError:
                argv = frame.f_locals.get('argv', [])
                item['argc'] = len(argv)
                item['public_option_names'] = [a.decode('ascii') for a in argv if isinstance(a, bytes) and re.fullmatch(rb'--[a-z0-9-]+',a)]
                proc = frame.f_locals.get('proc')
                if isinstance(proc,Path):
                    try:
                        raw = (proc/'stat').read_text()
                        item['proc_state'] = raw[raw.rfind(')')+2:].split()[0]
                    except FileNotFoundError:
                        item['proc_state'] = 'gone'
            exception_locations.append(item)
    return trace


async def execute():
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    from app.business.pqc.domain.models import RunMetadata
    from app.business.pqc.orchestration import runtime_files
    assert not await RunMetadata.filter(state__in=('QUEUED','PREFLIGHT','PREPARING','RUNNING','FINALIZING')).exists()
    assert not (runtime_files.RUNS/'active-worker.json').exists()
    actor = await fixtures.create_live_actor(gates.API_NAMES)
    checks = gates.Checks('P07-root-diagnostic')
    cap = await gates._capabilities(checks, actor)
    dataset = await gates._new_dataset(checks, actor, 100, 0x5070001)
    algorithm = gates._select_algorithm(checks, cap, 'ecdsa', 'p256-sha256')
    run = await gates._new_run(checks, actor, dataset, algorithm, 'tls-classical-v1')
    queued = await RunMetadata.filter(state__in=('QUEUED','PREFLIGHT','PREPARING','RUNNING','FINALIZING')).limit(2).values('run_id')
    assert [str(r['run_id']) for r in queued] == [run['run_id']]
    await Tortoise.close_connections()
    from worker.pqc import engine
    sys.settrace(trace)
    threading.settrace(trace)
    try:
        processed = await engine.run(once=True)
    finally:
        sys.settrace(None)
        threading.settrace(None)
    await fixtures.open_live_database(settings, Tortoise)
    try:
        row = await RunMetadata.get(run_id=UUID(run['run_id']))
        result = row.result_snapshot or {}
        public = {'diagnostic_only':True, 'run_id':run['run_id'], 'processed_ids':processed, 'state':row.state, 'counts':result.get('counts'), 'error_code':(result.get('error') or {}).get('error_code'), 'exception_locations':exception_locations, 'actor_nonce':actor.suffix, 'actor_retained':True, 'no_automatic_resend':True}
        (ROOT/'.plan/reviews/P07-controlled-diagnostic-run.json').write_text(json.dumps(public,indent=2)+'\n',encoding='utf-8')
        (ROOT/f'.plan/reviews/P07-diagnostic-{run["run_id"]}.json').write_text(json.dumps(public,indent=2)+'\n',encoding='utf-8')
        return public
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(execute())
    except Exception as error:
        result = {'error':gates._safe_failure(error), 'exception_locations':exception_locations}
print(json.dumps(result, separators=(',',':')))
