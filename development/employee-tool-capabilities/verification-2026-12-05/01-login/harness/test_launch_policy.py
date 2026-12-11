"""Desktop -> loopback FastAPI -> disposable stores -> loopback model catalog."""
import asyncio
import json
import os
from pathlib import Path
import socket
from urllib.parse import urlencode

import uvicorn
from ajazz_workbench.api.routes import workbench_auth as auth
from ajazz_workbench.main import api, app
from ajazz_workbench.auth_store import _ISSUE_INFERENCE
from ajazz_workbench.gateway_deployment import gateway_config, namespace
from ajazz_workbench.models import Base, Department, Employee, EmploymentStatus, EnterpriseIdentity
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_auth_local_services import magpie
from test_gateway_deployment import write_deployment
from test_workbench_auth import AsyncRosterSession, CORP, FakeProvider, MemoryRedis, PROVIDER_CODE, USER
import pytest


@pytest.fixture
async def policy(magpie, tmp_path, monkeypatch):
    origin, _, upstream, _ = magpie
    engine = create_engine('sqlite:///' + str(tmp_path / 'roster.sqlite'))
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        department = Department(enterprise_id=CORP, external_id='unit', name='Fixture department')
        session.add(department); session.flush()
        employee = Employee(enterprise_id=CORP, department_id=department.id, name='Fixture employee', status=EmploymentStatus.ACTIVE)
        session.add(employee); session.flush()
        session.add(EnterpriseIdentity(provider='dingtalk', enterprise_id=CORP, stable_user_id=USER, employee_id=employee.id))
        eid, did = str(employee.id), str(department.id)
        session.commit()
    settings, _, document = write_deployment(tmp_path, CORP, origin, eid, did)
    config = gateway_config(settings)
    prefix = namespace(settings)

    class Ledger(MemoryRedis):
        async def hget(self, key, field):
            if key == f'{prefix}:department:{did}' and field == 'policy':
                fields = document['departments'][did]
                return json.dumps({k:fields[k] for k in ('model_ids','redaction_version','mask_literals')})

        async def hgetall(self, key):
            return dict.fromkeys(document['employee_models'][eid], config.version) if key == f'{prefix}:employee:{eid}' else {}

        async def eval(self, script, nkeys, parent, child, ttl, value):
            assert script == _ISSUE_INFERENCE and nkeys == 2
            if await self.get(parent) is None: return 0
            assert await self.set(child,value,nx=True,ex=ttl)
            return await self.expire(parent,ttl)

    ledger = Ledger()
    await ledger.set(prefix+':deployment',config.deployment_digest,nx=True,ex=1800)
    async def database():
        with Session(engine) as session:
            yield AsyncRosterSession(session)
    for dep,fn in [(auth.get_settings,lambda:settings),(auth.get_redis_client,lambda:ledger),(auth.get_db_session,database),(auth.get_provider,FakeProvider)]:
        monkeypatch.setitem(api.dependency_overrides,dep,fn)
    try: yield upstream
    finally: engine.dispose()


async def test_profile_and_grant_catalog_counts(policy, tmp_path, monkeypatch):
    upstream = policy
    # Keep all database, roster, lease, policy and inference routes on the frozen app.
    # Substitute only the browser trip to the external identity provider.
    fake_provider = api.dependency_overrides[auth.get_provider]
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        origin = 'http://127.0.0.1:' + str(listener.getsockname()[1])

        class LocalProvider(fake_provider):
            def authorization_url(self, state):
                return origin + '/api/workbench/auth/callback?' + urlencode({'state': state, 'authCode': PROVIDER_CODE})

        monkeypatch.setitem(api.dependency_overrides, auth.get_provider, LocalProvider)
        server = uvicorn.Server(uvicorn.Config(app, log_level='critical', access_log=False, lifespan='off'))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done(): await serving
                    await asyncio.sleep(.01)
            for variant in ('before','after','after','before','after','before','before','after'):
                home = tmp_path / variant
                fresh = not home.exists()
                home.mkdir(exist_ok=True)
                start = len(upstream)
                probe = Path(__file__).with_name('measure-http.cjs')
                child = await asyncio.create_subprocess_exec('node',probe,variant,home,origin,cwd=home,
                    env={'HOME':str(home),'TMPDIR':str(tmp_path),'PATH':os.environ['PATH']},
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
                raw,_ = await asyncio.wait_for(child.communicate(),30)
                assert child.returncode == 0, 'Desktop launch failed'
                row = json.loads(raw)
                row['scope'] = 'Darwin Node DesktopSession, frozen FastAPI with SQLite roster/in-memory ledger, synthetic identity and loopback HTTP catalog; confirmed callback through local prepareEmployee'
                paths = [(r[0],r[1]) for r in upstream[start:]]
                assert paths == [('GET','/v1/models')] * (3 if variant == 'before' else 2)
                row.update(catalog_requests=len(paths),workspace='fresh' if fresh else 'reused')
                print(json.dumps(row),flush=True)
        finally:
            server.should_exit = True
            await serving
