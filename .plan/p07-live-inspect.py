"""Read only metadata for the exact actor retained by the failed P07 gate."""
import asyncio
import contextlib
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures


async def inspect():
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    try:
        from app.business.pqc.orchestration import runtime_files
        from app.business.pqc.domain.models import Dataset, RunMetadata
        from app.system.models import User
        marker_path = runtime_files.RUNS / 'p07-cleanup-blocked.json'
        marker_raw = runtime_files.read(marker_path, 8192)
        marker = json.loads(marker_raw)
        assert marker['gate_id'] == 'P07-G01' and marker['run_ids'] == []
        actor = marker['actor']
        assert re.fullmatch(r'p07u[0-9a-f]{12}', actor['user_name'])
        assert actor['token_file'] == 'p07-' + actor['user_name'][4:] + '.jwt'
        users = await User.filter(id=actor['user_id'], user_name=actor['user_name']).limit(1).values('id')
        datasets = await Dataset.filter(owner_id=str(actor['user_id'])).limit(20).values('dataset_id', 'state')
        active = await RunMetadata.filter(state__in=('QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING')).limit(20).values('run_id', 'state', 'owner_id')
        result = {'marker': marker, 'retained_actor_exists': bool(users), 'owned_datasets': [{'dataset_id': str(r['dataset_id']), 'state': r['state']} for r in datasets], 'nonterminal_runs': active}
        if sys.argv[1:] == ['recover']:
            assert not active and not datasets
            assert marker['blocked_reasons'] == ['P07-CLEANUP-BLOCKED actor-cleanup-AttributeError']
            suffix = actor['user_name'][4:]
            await fixtures._cleanup_partial_live_identity(suffix)
            from app.system.models import Menu, Role
            assert not await User.filter(user_name__in=('p07u' + suffix, 'p07f' + suffix, 'p07d' + suffix)).exists()
            assert not await Role.filter(role_code__in=('p07r' + suffix, 'p07d' + suffix)).exists()
            assert not await Menu.filter(route_name='p07-home-' + suffix).exists()
            assert not await RunMetadata.filter(state__in=('QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING')).exists()
            assert runtime_files.read(marker_path, 8192) == marker_raw
            result['recovery'] = {'exact_nonce_rows_removed': True, 'no_nonterminal_runs': True, 'marker_removed': True}
            target = ROOT / '.plan/reviews/P07-G01-fixture-recovery.json'
            target.write_text(json.dumps(result, default=str, indent=2) + '\n', encoding='utf-8')
            marker_path.unlink()
        if sys.argv[1:] == ['probe']:
            from app.system.schemas.login import JWTPayload
            from app.system.security import create_access_token
            user = await User.get(id=actor['user_id'], user_name=actor['user_name'])
            token = fixtures._token_for(user, create_access_token, JWTPayload)
            responses = []
            for method, route, body in [('GET', '/capabilities', None), ('POST', '/datasets/generate', {'n': 100, 'seed': 0x5070001})]:
                reply = fixtures.control_request(method, route, token, body)
                code, error_code = fixtures.gate_error(reply)
                item = {'route': route, 'http_status': reply.status, 'code': code, 'error_code': error_code}
                try:
                    data = fixtures.require_success(reply)
                    item.update({'data_type': type(data).__name__, 'data_keys': sorted(data) if isinstance(data, dict) else []})
                except Exception as error:
                    from tests.runs.gates import _safe_failure
                    item['failure'] = _safe_failure(error)
                responses.append(item)
            result['owned_api_probe'] = responses
        return result
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    try:
        result = asyncio.run(inspect())
    except Exception as error:
        from tests.runs.gates import _safe_failure
        result = {'error': _safe_failure(error)}
print(json.dumps(result, default=str, separators=(',', ':')))
