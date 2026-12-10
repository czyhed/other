"""Exercise the employee HTTP boundary; no live websites or paid providers."""
import asyncio
import json

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.api.routes import workbench_auth
from ajazz_workbench.main import api
from ajazz_workbench.models import Employee, EmploymentStatus
from test_auth_local_services import browser, employee_session


@pytest.mark.asyncio
async def test_web_tools_require_a_current_employee_and_never_cache(services):
    async with browser() as client:
        query = {'operation': 'web_search', 'arguments': {'query': 'weather'}}
        anonymous = await client.post('tools/web', json=query)
        assert anonymous.status_code == 401 and anonymous.headers['cache-control'] == 'no-store'
        headers, employee_id = await employee_session(client)
        engine, _ = services
        async with AsyncSession(engine) as db:
            employee = await db.get(Employee, employee_id)
            employee.status = EmploymentStatus.SUSPENDED
            await db.commit()
        suspended = await client.post('tools/web', headers=headers, json=query)
        assert suspended.status_code == 403 and suspended.headers['cache-control'] == 'no-store'


@pytest.mark.asyncio
async def test_web_tool_request_sends_only_task_arguments_to_adapter(services, monkeypatch):
    seen = []
    preview = {'status': 'ok', 'results': [
        {'url': 'https://example.org/', 'source': 'https://example.org/', 'status': 'ok',
         'title': 'Example', 'snippet': 'synthetic page', 'text': 'synthetic page'}]}

    async def execute(settings, operation, arguments):
        seen.append((operation, arguments))
        return preview

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_web_executor, lambda: execute)
    async with browser() as client:
        headers, _ = await employee_session(client)
        arguments = {'urls': ['https://example.org/']}
        result = await client.post('tools/web', headers=headers,
                                   json={'operation': 'web_extract', 'arguments': arguments})
        assert result.status_code == 200 and result.json() == preview
        assert result.headers['cache-control'] == 'no-store'
        assert seen == [('web_extract', arguments)]


@pytest.mark.asyncio
async def test_web_route_refuses_smuggled_credentials_unknown_tools_and_oversize(services):
    async with browser() as client:
        headers, _ = await employee_session(client)
        bad = [
            {'operation': 'terminal', 'arguments': {}},
            {'operation': 'web_search', 'arguments': {'query': 'x', 'cookie': 'private-fixture'}},
            {'operation': 'web_extract', 'arguments': {'urls': ['https://example.org'], 'headers': {}}},
            {'operation': 'web_search', 'arguments': {'query': 'x'}, 'employee_id': 'other'},
        ]
        for obj in bad:
            response = await client.post('tools/web', headers=headers, json=obj)
            assert response.status_code == 400 and 'private-fixture' not in response.text
        media = await client.post('tools/web', headers=headers, content=b'plain text')
        assert media.status_code == 415
        large = await client.post('tools/web', headers=headers, json={'operation': 'web_search',
                                  'arguments': {'query': 'q' * 65000}})
        assert large.status_code == 413


@pytest.mark.asyncio
async def test_real_web_adapter_serializes_unconfigured_search_and_blocked_extract(services):
    # No adapter override and no live provider: exercise the real fail-closed path
    # through employee auth, HTTP serialization, and the same fields consumed by Hermes.
    async with browser() as client:
        headers, _ = await employee_session(client)
        search = await client.post('tools/web', headers=headers, json={
            'operation': 'web_search', 'arguments': {'query': 'synthetic weather'}})
        assert search.status_code == 200
        body = search.json()
        assert (body['operation'], body['status'], body['results'], body['source']) == (
            'web_search', 'unavailable', [], None)
        assert body['error']['code'] == 'provider_not_configured'
        result = await client.post('tools/web', headers=headers, json={
            'operation': 'web_extract', 'arguments': {'urls': ['https://127.0.0.1/']}})
        assert result.status_code == 200
        body = result.json()
        assert (body['operation'], body['status'], body['source']) == ('web_extract', 'blocked', None)
        [item] = body['results']
        assert (item['status'], item['text'], item['url']) == ('blocked', '', None)
        assert item['error']['code'] == 'unsafe_destination'


@pytest.mark.asyncio
async def test_desktop_disconnection_cancels_active_web_fetch(services, monkeypatch):
    started, cancelled = asyncio.Event(), asyncio.Event()
    incoming = asyncio.Queue()

    async def fetch(settings, operation, arguments):
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_web_executor, lambda: fetch)
    async with browser() as client:
        headers, _ = await employee_session(client)
    path = '/api/workbench/tools/web'
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
             'scheme': 'https', 'method': 'POST', 'path': path, 'raw_path': path.encode(),
             'query_string': b'', 'server': ('test.invalid', 443), 'client': ('127.0.0.1', 1234),
             'headers': [(b'authorization', headers['Authorization'].encode()),
                         (b'content-type', b'application/json')]}
    await incoming.put({'type': 'http.request', 'body': json.dumps({
        'operation': 'web_extract', 'arguments': {'urls': ['https://example.org/']}}).encode(),
        'more_body': False})

    async def send(_event):
        pass

    handler = asyncio.create_task(api(scope, incoming.get, send))
    try:
        await asyncio.wait_for(started.wait(), 3)
        await incoming.put({'type': 'http.disconnect'})
        await asyncio.wait_for(cancelled.wait(), 1)
        await asyncio.wait_for(handler, 3)
    finally:
        handler.cancel()
        await asyncio.gather(handler, return_exceptions=True)
