import concurrent.futures
from contextlib import closing, contextmanager, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
from fastapi.testclient import TestClient

from workbench.api import COOKIE, create_app
from workbench.cli import dispatch
from workbench.config import Settings
from workbench.dingtalk import AUTHORIZE, CONTACT, TOKEN, DingTalk
from workbench.store import FLOW_TTL, GRANT_TTL, MAX_SKILL_BYTES, SESSION_TTL, Store, challenge


class LocalSQLite:
    """Offline transaction adapter when the test environment lacks SQLAlchemy."""
    def __init__(self, file):
        self.file = file

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.file)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            yield lambda statement, **params: conn.execute(statement, params)


class BackendTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        path = self.root / 'db.sqlite'
        if importlib.util.find_spec('sqlalchemy'):
            from sqlalchemy import create_engine, event
            from workbench.database import Database
            engine = create_engine(f'sqlite:///{path}')
            event.listen(engine, 'connect', lambda conn, _: conn.execute('PRAGMA foreign_keys=ON').close())
            self.addCleanup(engine.dispose)
            db = Database(engine)
        else:
            db = LocalSQLite(path)
        self.now = 10000
        self.store = Store(db, lambda: self.now)
        self.settings = Settings('https://desk.example.invalid', 'fixture-app', 'fixture-secret', 'fixture-corp')
        self.cli('init-db')
        self.workspace = self.cli('enroll', 'employee-A', '陈一')
        self.uid = 'employee-A'
        self.corp = self.settings.corp_id
        self.requests = []
        self.token_response = None
        upstream = httpx.Client(transport=httpx.MockTransport(self.fake))
        self.addCleanup(upstream.close)
        self.app = create_app(self.store, DingTalk(self.settings, upstream))
        self.client = self.browser()
        self.verifier = secrets.token_urlsafe(48)
        self.csrf = secrets.token_urlsafe(24)
        self.file = self.root / 'SKILL.md'
        self.text = '---\r\nname: support\r\n---\r\n完整说明。\r\n'
        self.file.write_bytes(self.text.encode())

    def browser(self):
        client = TestClient(self.app, base_url=self.settings.origin, follow_redirects=False)
        self.addCleanup(client.close)
        return client

    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            dispatch(list(args), self.store, self.settings)
        return output.getvalue().strip()

    def fake(self, request):
        self.requests.append((request.method, str(request.url)))
        if str(request.url) == TOKEN:
            payload = json.loads(request.content)
            self.assertEqual(set(payload), {'code', 'grantType', 'clientId', 'clientSecret'})
            self.assertEqual(payload['grantType'], 'authorization_code')
            self.assertEqual((payload['clientId'], payload['clientSecret']), (self.settings.app_id, self.settings.app_secret))
            if self.token_response is not None:
                return self.token_response
            return httpx.Response(200, json={'accessToken': 'provider-fixture', 'corpId': self.corp})
        self.assertEqual(str(request.url), CONTACT)
        self.assertEqual(request.headers['x-acs-dingtalk-access-token'], 'provider-fixture')
        return httpx.Response(200, json={'unionId': self.uid, 'openId': 'employee-A'})

    def start(self):
        response = self.client.get('/auth/start', params={'code_challenge': challenge(self.verifier),
            'port': 51555, 'state': self.csrf}, headers={'Host': 'untrusted.invalid', 'X-Forwarded-Host': 'untrusted.invalid'})
        self.assertEqual(response.status_code, 302)
        url = response.headers['location']
        self.assertEqual(url.split('?')[0], AUTHORIZE)
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query['redirect_uri'], [self.settings.callback])
        self.assertEqual(query['scope'], ['openid corpid'])
        self.assertNotEqual(query['state'][0], self.csrf)
        cookie = response.headers['set-cookie'].lower()
        for flag in ('httponly', 'secure', 'samesite=lax', 'path=/'):
            self.assertIn(flag, cookie)
        # TestClient stores cookies against the overridden Host. A real browser opens PUBLIC_ORIGIN.
        self.client.cookies.set(COOKIE, response.cookies[COOKIE], domain=urlsplit(self.settings.origin).hostname, path='/')
        return query['state'][0]

    def callback(self, state, key='code', value=None, client=None):
        return (client or self.client).get('/auth/callback', params={'state': state, key: value or secrets.token_urlsafe(24)})

    def grant(self, key='code'):
        response = self.callback(self.start(), key)
        self.assertEqual(response.status_code, 302, response.text)
        url = urlsplit(response.headers['location'])
        self.assertEqual((url.scheme, url.netloc, url.path), ('http', '127.0.0.1:51555', '/callback'))
        params = parse_qs(url.query)
        self.assertEqual(set(params), {'code', 'state'})
        self.assertEqual(params['state'], [self.csrf])
        return params['code'][0]

    def exchange(self, grant, verifier=None):
        return self.client.post('/auth/exchange', json={'code': grant, 'code_verifier': verifier or self.verifier})

    def session(self, grant=None):
        response = self.exchange(grant or self.grant())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        body = response.json()
        self.assertEqual(set(body), {'access_token', 'expires_in'})
        self.assertEqual(body['expires_in'], SESSION_TTL)
        return {'Authorization': 'Bearer ' + body['access_token']}

    def test_model_session_requires_login_even_when_unconfigured(self):
        self.assertEqual(self.client.post('/model/v1/session').status_code, 401)
        reply = self.client.post('/model/v1/session', headers=self.session())
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(reply.json()['error']['code'], 'model_unconfigured')

    def test_enterprise_stream_uses_alias_and_revocable_separate_token(self):
        from workbench.model_api import ModelTarget
        calls = []
        def serve(req):
            calls.append((str(req.url), req.headers['authorization'], json.loads(req.content)))
            return httpx.Response(200, headers={'content-type':'text/event-stream'}, content=b'data: {"choices":\r\ndata: [{"delta":{"content":"ok"}}]}\r\n\r\ndata: [DONE]\n\n')
        target = ModelTarget('https://provider.invalid/v1/chat/completions','backend-id','upstream-fixture')
        with TestClient(create_app(self.store, None, models={'company':target}, model_transport=httpx.MockTransport(serve))) as api:
            desktop = self.session()
            grant = api.post('/model/v1/session', headers=desktop)
            self.assertEqual(grant.status_code, 200, grant.text)
            self.assertEqual(grant.json()['workspace_id'], self.workspace)
            self.assertEqual(grant.json()['models'], ['company'])
            inference = {'Authorization':'Bearer '+grant.json()['access_token']}
            self.assertEqual(api.get('/me',headers=inference).status_code,401)
            route = '/model/v1/chat/completions'
            body = {'model':'company','messages':[{'role':'user','content':'hi'}], 'stream':True}
            self.assertEqual(api.post(route,json=body,headers=desktop).status_code,401)
            self.assertEqual(api.post(route,json={**body,'model':'other'},headers=inference).status_code,403)
            reply = api.post(route,json=body,headers=inference)
            self.assertEqual(reply.status_code,200,reply.text)
            self.assertIn('data: [DONE]',reply.text)
            self.assertEqual(calls,[('https://provider.invalid/v1/chat/completions','Bearer upstream-fixture',{**body,'model':'backend-id'})])
            self.client.post('/auth/logout', headers=desktop)
            self.assertEqual(api.post(route,json=body,headers=inference).status_code,401)
            self.assertEqual(len(calls),1)

    def test_profile_and_live_skill_assignment(self):
        headers = self.session(self.grant('authCode'))
        self.assertEqual(self.requests, [('POST', TOKEN), ('GET', CONTACT)])
        def profile():
            return self.client.get('/me', headers=headers).json()
        self.assertEqual(str(UUID(self.workspace)), self.workspace)
        self.assertEqual(profile(), {'workspace_id': self.workspace, 'display_name': '陈一', 'skills': []})
        other = self.cli('enroll', 'employee-B', '陈二')
        self.cli('assign', other, 'private-skill', str(self.file))
        self.cli('assign', self.workspace, 'support', str(self.file))
        self.assertEqual(profile()['skills'], [{'name': 'support', 'content': self.text}])
        self.cli('revoke', self.workspace, 'support')
        self.assertEqual(profile()['skills'], [])
        self.assertEqual(self.client.post('/auth/logout', headers=headers).status_code, 204)
        self.assertEqual(self.client.get('/me', headers=headers).status_code, 401)

    def test_browser_binding_and_provider_code_replay(self):
        state = self.start()
        browser_cookie = self.client.cookies.get(COOKIE, domain=urlsplit(self.settings.origin).hostname)
        self.assertEqual(self.callback(state, client=self.browser()).status_code, 400)
        self.assertFalse(self.requests)
        self.assertEqual(self.callback(state, value='fixture-code').status_code, 302)
        replay = self.browser()
        replay.cookies.set(COOKIE, browser_cookie)
        self.assertEqual(self.callback(state, value='second-code', client=replay).status_code, 400)
        self.assertEqual(self.callback(self.start(), value='fixture-code').status_code, 400)
        self.assertEqual(len(self.requests), 2)

    def test_exchange_pkce_and_simultaneous_replay(self):
        grant = self.grant()
        self.assertEqual(self.exchange(grant, 'Z' * 43).status_code, 400)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda _: self.exchange(grant).status_code, range(2)))
        self.assertEqual(sorted(statuses), [200, 400])

    def test_unenrolled_wrong_tenant_and_missing_identity(self):
        self.uid = 'outsider'
        self.assertEqual(self.callback(self.start()).status_code, 403)
        self.uid = None
        self.assertEqual(self.callback(self.start()).status_code, 502)
        self.corp = 'another-tenant'
        self.assertEqual(self.callback(self.start()).status_code, 403)
        self.assertEqual(self.requests[-1], ('POST', TOKEN))
        self.corp = None
        self.assertEqual(self.callback(self.start()).status_code, 403)

    def test_expiry_at_each_boundary(self):
        state = self.start()
        self.now += FLOW_TTL
        self.assertEqual(self.callback(state).status_code, 400)
        grant = self.grant()
        self.now += GRANT_TTL
        self.assertEqual(self.exchange(grant).status_code, 400)
        headers = self.session()
        self.now += SESSION_TTL
        self.assertEqual(self.client.get('/me', headers=headers).status_code, 401)

    def test_offboarding_invalidates_session_grant_and_assignments(self):
        self.cli('assign', self.workspace, 'support', str(self.file))
        headers, grant = self.session(), self.grant()
        self.cli('remove-employee', self.uid)
        new_workspace = self.cli('enroll', self.uid, '新人')
        self.assertNotEqual(new_workspace, self.workspace)
        self.assertEqual(self.exchange(grant).status_code, 400)
        self.assertEqual(self.client.get('/me', headers=headers).status_code, 401)
        self.assertEqual(self.client.get('/me', headers=self.session()).json()['skills'], [])

    def test_bad_input_and_upstream_redirect(self):
        self.assertEqual(self.client.get('/me').status_code, 401)
        self.assertEqual(self.client.get('/auth/start', params={'code_challenge': challenge(self.verifier),
            'state': self.csrf, 'port': '443@bad.invalid'}).status_code, 400)
        self.assertEqual(self.client.post('/auth/exchange', content=b'x'*2049,
            headers={'Content-Type': 'application/json'}).status_code, 413)
        self.assertEqual(self.client.get('/auth/callback', params={'state': self.start(),
            'code': 'first', 'authCode': 'second'}).status_code, 400)
        self.assertFalse(self.requests)
        self.token_response = httpx.Response(307, headers={'Location': 'https://redirect.example.invalid/'})
        denied = self.callback(self.start())
        self.assertEqual(denied.status_code, 502)
        self.assertEqual(self.requests, [('POST', TOKEN)])

    def test_operator_file_and_realm_boundaries(self):
        self.assertEqual(self.cli('enroll', self.uid, '新名字'), self.workspace)
        with self.assertRaises(ValueError):
            self.store.check_realm(Settings(self.settings.origin, 'other', 'fixture', self.settings.corp_id), initialize=True)
        for name in ('../other', 'UPPER', 'a/b', 'nul'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.cli('assign', self.workspace, name, str(self.file))
        for blob in (b'\xff', b'\0binary', b'x'*(MAX_SKILL_BYTES+1)):
            self.file.write_bytes(blob)
            with self.assertRaises(ValueError):
                self.cli('assign', self.workspace, 'support', str(self.file))
        self.file.unlink()
        self.file.symlink_to(self.root / 'db.sqlite')
        with self.assertRaises(OSError):
            self.cli('assign', self.workspace, 'support', str(self.file))
