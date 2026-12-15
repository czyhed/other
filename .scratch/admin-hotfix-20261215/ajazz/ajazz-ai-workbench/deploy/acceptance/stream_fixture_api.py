"""Test-only API process. Substitutes only the external login provider; real routes, stores and Magpie."""
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import uvicorn
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


def main():
    if os.environ.get('APP_ENV') != 'test':
        raise SystemExit('requires isolated test environment')
    for key in ['DATABASE_URL', 'REDIS_URL', 'SYNTHETIC_GATEWAY', 'FIXTURE_API_ORIGIN']:
        u = urlsplit(os.environ[key]); assert u.hostname == '127.0.0.1' and u.port and u.port > 1024
    repo = Path(sys.argv[1]).resolve(strict=True)
    sys.path.insert(0, str(repo / 'backend/app'))
    from ajazz_workbench.api.routes import workbench_auth as auth
    from ajazz_workbench.config import Settings
    from ajazz_workbench.dingtalk import VerifiedEmployee
    from ajazz_workbench.main import app, api
    from ajazz_workbench.repositories.roster import ensure_employee
    corp = 'stream-gui-fixture'
    model = 'fixture/employee-chat'
    models = [model, 'fixture/other-chat'] if os.environ.get('FIXTURE_SWITCH_MODEL') == '1' else [model]
    version = 'test-2026-01'

    budget = 3 if os.environ.get('FIXTURE_STOP_RETRY') == '1' else 1

    async def seed():
        engine = create_async_engine(os.environ['DATABASE_URL'])
        async with AsyncSession(engine) as session:
            emp, _ = await ensure_employee(session, enterprise_id=corp, stable_user_id='alpha', name='内测员工甲')
            await session.commit()
        await engine.dispose()
        prefix = f'gateway-test:{corp}'
        async with Redis.from_url(os.environ['REDIS_URL']) as ledger:
            await ledger.hset(f'{prefix}:department:{emp.department_id}', mapping={
                'available_calls': budget, 'policy':json.dumps({'model_ids':models, 'redaction_version':'fixture-v1', 'mask_literals':['synthetic-private']})})
            await ledger.hset(f'{prefix}:employee:{emp.employee_id}', mapping=dict.fromkeys(models,version))
        return emp
    employee_entry = asyncio.run(seed())
    employee = employee_entry.employee_id
    settings = Settings(_env_file=None, app_env='test',dingtalk_corp_id=corp,magpie_test_policy={
        'origin':os.environ['SYNTHETIC_GATEWAY'],'gateway_key':os.environ['FIXTURE_GATEWAY_KEY'],'version':version,'employee_models':{employee:models}})
    if os.environ.get('FIXTURE_SERVER_GATEWAY') == '1':
        from ajazz_workbench.gateway_deployment import publish
        key = Path(os.environ['HOME']) / 'gateway-key'
        key.write_text(os.environ['FIXTURE_GATEWAY_KEY'])
        key.chmod(0o600)
        deployment = Path(os.environ['HOME']) / 'gateway-deployment.json'
        deployment.write_text(json.dumps({
            'enterprise_id': corp, 'version': version,
            'origin': os.environ['SYNTHETIC_GATEWAY'], 'gateway_key_file': str(key),
            'employee_models': {str(employee): models},
            'departments': {str(employee_entry.department_id): {
                'call_limit': budget, 'model_ids': models, 'redaction_version': 'fixture-v1',
                'mask_literals': ['synthetic-private'],
            }},
        }))
        deployment.chmod(0o600)
        settings = Settings(_env_file=None, app_env='production', dingtalk_corp_id=corp,
                            gateway_enabled=True, gateway_deployment_file=deployment)
        async def publish_fixture():
            async with Redis.from_url(os.environ['REDIS_URL'], decode_responses=True) as ledger:
                await publish(settings, ledger, actor='isolated-acceptance')
        asyncio.run(publish_fixture())
    origin = os.environ['FIXTURE_API_ORIGIN']
    class LoginProvider:
        def authorization_url(self,state):
            return origin+'/api/workbench/auth/callback?'+urlencode({'state':state,'authCode':'alpha'})
        async def employee_identity(self,code):
            assert code == 'alpha'
            return VerifiedEmployee(corp,'alpha','内测员工甲')
    api.dependency_overrides[auth.get_settings] = lambda: settings
    api.dependency_overrides[auth.get_provider] = LoginProvider
    uvicorn.run(app, host='127.0.0.1', port=urlsplit(origin).port, access_log=False, log_level='warning')

if __name__ == '__main__':
    main()
