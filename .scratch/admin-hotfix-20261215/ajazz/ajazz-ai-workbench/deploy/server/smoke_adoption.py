"""Rehearse a standalone API takeover using disposable local Docker state."""

from contextlib import closing
import hashlib
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = sys.argv[1:3]
ORIGIN = 'https://smoke.example.invalid'
PREVIOUS = '0007_usage_cost'
CURRENT = '0009_first_login_model_groups'
PROJECT = 'ajazz-adopt-smoke-' + secrets.token_hex(4)
NETWORK = PROJECT + '-private'
EGRESS = PROJECT + '-egress'
BASELINE = PROJECT + '-existing'
BASELINE_MAGPIE = PROJECT + '-magpie'
PG = PROJECT + '-pg'
CACHE = PROJECT + '-redis'


def docker(*args, **kwargs):
    return subprocess.check_output(['docker', *args], text=True, **kwargs).strip()


def loopback_port():
    with closing(socket.socket()) as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def request(port, path, *, method='GET', headers=None, payload=None):
    with closing(HTTPConnection('127.0.0.1', port, timeout=4)) as connection:
        connection.request(method, path, body=payload, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()


def ready(port):
    for _ in range(35):
        try:
            status, _, body = request(port, '/api/v1/health/ready')
            if status == 200 and json.loads(body) == {'status': 'ready', 'database': 'ok', 'redis': 'ok'}:
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise AssertionError(f'readiness timed out on {port}')


def smoke(port, candidate, password):
    ready(port)
    code, _, body = request(port, '/admin/')
    assert code == 200, ('admin static', code)
    assets = re.findall(rb'(?:src|href)="(/admin/assets/[^" ]+)"', body)
    assert any(path.endswith(b'.js') for path in assets) and any(path.endswith(b'.css') for path in assets)
    for asset in assets:
        code, _, actual = request(port, asset.decode())
        assert code == 200 and actual, ('admin asset', code)
        if candidate:
            assert actual == (ROOT / 'site' / asset.decode().removeprefix('/admin/')).read_bytes()
    assert request(port, '/api/admin/auth/me')[0] == 401
    assert request(port, '/api/workbench/auth/callback')[0] == 400
    path = '/api/admin/gateway/masking/settings'
    assert request(port, path)[0] == (401 if candidate else 404)
    payload = json.dumps({'username': 'smoke-admin', 'password': password})
    headers = {'Content-Type': 'application/json', 'Origin': 'https://wrong.example.invalid'}
    assert request(port, '/api/admin/auth/login', method='POST', headers=headers, payload=payload)[0] == 403
    headers['Origin'] = ORIGIN
    code, headers, body = request(port, '/api/admin/auth/login', method='POST', headers=headers, payload=payload)
    assert code == 200, ('synthetic login', code, body)
    session = SimpleCookie(headers['Set-Cookie'])
    assert len(session) == 1 and all(cookie['secure'] and cookie['httponly'] for cookie in session.values())
    headers = {'Cookie': '; '.join(f'{name}={cookie.value}' for name, cookie in session.items())}
    for route in ('auth/me', 'employees', 'models'):
        code, _, _ = request(port, '/api/admin/' + route, headers=headers)
        assert code == 200, (route, code)
    if candidate:
        assert request(port, path, headers=headers)[0] == 503


def revision():
    return docker('exec', PG, 'psql', '-At', '-U', 'smoke', '-d', 'smoke', '-c',
                  'select version_num from alembic_version')


def dependency_ids():
    return docker('inspect', '-f', '{{.Id}} {{.State.Running}} {{json .Mounts}}', PG, CACHE, BASELINE_MAGPIE)


def active_owners(port):
    expected = f'127.0.0.1:{port}->8000/tcp'
    return [name for name, ports in (line.split('|', 1) for line in docker('ps', '--format', '{{.Names}}|{{.Ports}}').splitlines())
            if expected in ports.split(', ')]


for image in (OLD, NEW, 'postgres:16-alpine', 'redis:7-alpine'):
    docker('image', 'inspect', '-f', '{{.Id}}', image)

with TemporaryDirectory(prefix='resources-', dir=ROOT) as temporary:
    folder = Path(temporary)
    live_port, staging_port = loopback_port(), loopback_port()
    assert live_port != staging_port
    password = secrets.token_hex(20)
    salt = secrets.token_bytes(16)
    verifier = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600000).hex()
    credentials = folder / 'api.env'
    credentials.write_text(
        'DATABASE_URL=postgresql+asyncpg://smoke@postgres:5432/smoke\nREDIS_URL=redis://redis:6379/0\n'
        "DINGTALK_CORP_ID=smoke\nDINGTALK_APP_KEY=smoke-app\nDINGTALK_APP_SECRET=smoke-secret\n"
        f'DINGTALK_CALLBACK_URL={ORIGIN}/api/workbench/auth/callback\n'
        f'ADMIN_ENTERPRISE_ID=smoke\nADMIN_ORIGIN={ORIGIN}\nADMIN_SUPERUSER_USERNAME=smoke-admin\n'
        f"ADMIN_SUPERUSER_PASSWORD_HASH=pbkdf2_sha256$600000${salt.hex()}${verifier}\n"
        'ADMIN_MODEL_ACCESS_WRITES_ENABLED=false\nGATEWAY_ENABLED=true\n'
        'GATEWAY_DEPLOYMENT_FILE=/run/secrets/gateway-deployment.json\n'
    )
    creds_mode = 0o600
    credentials.chmod(creds_mode)
    (folder / 'gateway-key').write_text('synthetic-smoke-key\n')
    (folder / 'policy.json').write_text(json.dumps({
        'enterprise_id': 'smoke', 'version': 'smoke-v1', 'origin': 'http://magpie:41000',
        'gateway_key_file': '/run/secrets/magpie-gateway-key', 'employee_models': {}, 'departments': {},
    }))
    for private in ('gateway-key', 'policy.json'):
        (folder / private).chmod(creds_mode)
    mounts = [f'{folder / source}:/run/secrets/{target}:ro' for source, target in [('gateway-key','magpie-gateway-key'), ('policy.json','gateway-deployment.json')]]
    fixture = '''from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/v1/models' or self.headers.get('Authorization') != 'Bearer synthetic-smoke-key':
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"object":"list","data":[{"id":"fixture/model"}]}')
HTTPServer(('0.0.0.0', 41000), Handler).serve_forever()
'''
    compose_file = ROOT / 'deploy/server/compose.adopt.yaml'
    deploy_env = folder / 'deploy.env'
    reader_env = folder / 'reader.env'
    reader_env.write_text('MAGPIE_DEDICATED_ENTERPRISE_ID=smoke\nMAGPIE_MONITOR_PUBLIC_MODELS={}\n')
    reader_env.chmod(0o600)
    values = {
        'RELEASE_PORT': staging_port,
        'RELEASE_API_IMAGE': NEW,
        'RELEASE_API_ENV': credentials,
        'RELEASE_GATEWAY_POLICY': folder / 'policy.json',
        'RELEASE_GATEWAY_KEY': folder / 'gateway-key',
        'RELEASE_READER_ENV': reader_env,
        'RELEASE_MONITOR_KEY': folder / 'gateway-key',
        'RELEASE_MONITOR_PROVIDERS': folder / 'policy.json',
        'RELEASE_PRIVATE_NETWORK': NETWORK,
        'RELEASE_EGRESS_NETWORK': EGRESS,
    }
    deploy_env.write_text(''.join(f'{key}={value}\n' for key, value in values.items()))
    deploy_env.chmod(0o600)

    def compose(*args):
        return docker('compose', '-p', PROJECT, '--env-file', str(deploy_env), '-f', str(compose_file), *args)

    def cutover(action):
        subprocess.run([
            sys.executable, '-I', str(ROOT / 'deploy/server/adopt_api.py'), action,
            '--compose', str(compose_file), '--env', str(deploy_env),
            '--project', PROJECT, '--lock', str(folder / 'adopt.lock'),
            '--baseline-id', docker('inspect', '-f', '{{.Id}}', BASELINE),
            '--image-id', docker('image', 'inspect', '-f', '{{.Id}}', NEW),
            '--live-port', str(live_port), '--staging-port', str(staging_port),
            '--dependency', PG, '--dependency', CACHE, '--dependency', BASELINE_MAGPIE,
        ], check=True)

    try:
        docker('network', 'create', '--internal', NETWORK)
        docker('network', 'create', EGRESS)
        docker('run', '-d', '--name', PG, '--network', NETWORK, '--network-alias', 'postgres',
               '-e', 'POSTGRES_HOST_AUTH_METHOD=trust', '-e', 'POSTGRES_USER=smoke', '-e', 'POSTGRES_DB=smoke',
               'postgres:16-alpine')
        docker('run', '-d', '--name', CACHE, '--network', NETWORK, '--network-alias', 'redis', 'redis:7-alpine')
        docker('run', '-d', '--name', BASELINE_MAGPIE, '--network', NETWORK, '--network-alias', 'magpie',
               '--entrypoint', 'python', OLD, '-c', fixture)
        for _ in range(40):
            try:
                docker('exec', PG, 'pg_isready', '-h', '127.0.0.1', '-U', 'smoke', '-d', 'smoke', stderr=subprocess.DEVNULL)
                break
            except subprocess.CalledProcessError:
                time.sleep(0.5)
        else:
            raise AssertionError('disposable PostgreSQL startup timed out')
        compose('config', '--quiet')
        compose('run', '--rm', '--no-deps', '--pull', 'never', '-T', 'api', 'alembic', 'upgrade', PREVIOUS)
        assert revision() == PREVIOUS
        compose('run', '--rm', '--no-deps', '--pull', 'never', '-T', 'api', 'python', '-m',
                'ajazz_workbench.gateway_deployment', 'publish', '--actor', 'smoke')
        mount_args = [part for mount in mounts for part in ('-v', mount)]
        docker('run', '-d', '--name', BASELINE, '--network', NETWORK, '--env-file', str(credentials),
               '-p', f'127.0.0.1:{live_port}:8000', *mount_args, OLD)
        docker('network', 'connect', EGRESS, BASELINE)
        smoke(live_port, False, password)
        deps = dependency_ids()
        assert active_owners(live_port) == [BASELINE]
        print('PASS: standalone baseline at production-matching migration, static assets, admin and callback', flush=True)

        compose('run', '--rm', '--no-deps', '--pull', 'never', '-T', 'api', 'alembic', 'upgrade', 'head')
        assert revision() == CURRENT
        smoke(live_port, False, password)
        compose('up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'api')
        smoke(staging_port, True, password)
        assert active_owners(live_port) == [BASELINE]
        assert len(active_owners(staging_port)) == 1
        assert dependency_ids() == deps
        print('PASS: migration from 0007 to 0009 with baseline still healthy and candidate verified on another port', flush=True)

        cutover('activate')
        smoke(live_port, True, password)
        assert len(active_owners(live_port)) == 1 and not active_owners(staging_port)
        assert dependency_ids() == deps
        cutover('rollback')
        smoke(live_port, False, password)
        assert active_owners(live_port) == [BASELINE]
        assert revision() == CURRENT and dependency_ids() == deps
        print('PASS: original container regained the port after rollback, with migrated database and same dependencies', flush=True)
    finally:
        for arguments in (
            ('compose', '-p', PROJECT, '--env-file', str(deploy_env), '-f', str(compose_file), 'down', '--volumes', '--timeout', '3'),
            ('rm', '-f', '-v', BASELINE, PG, CACHE, BASELINE_MAGPIE),
            ('network', 'rm', NETWORK, EGRESS),
        ):
            subprocess.run(['docker', *arguments], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert not docker('ps', '-aq', '--filter', f'name={PROJECT}')
        assert not docker('network', 'ls', '-q', '--filter', f'name={PROJECT}')
