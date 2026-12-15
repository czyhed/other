"""Prepare private Compose inputs using the running AJAZZ API as the source of truth."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import stat
import subprocess

BASELINE = 'ajazz-admin-release-writable'
MAGPIE = 'ajazz-shared-server-magpie-1'
PRIVATE_NETWORK = 'ajazz-shared-server_private'
EGRESS_NETWORK = 'ajazz-shared-server_egress'
API_VARIABLES = frozenset('''APP_NAME APP_ENV LOG_LEVEL DATABASE_URL REDIS_URL CORS_ORIGINS
DINGTALK_APP_KEY DINGTALK_APP_SECRET DINGTALK_CORP_ID DINGTALK_CALLBACK_URL ADMIN_ENTERPRISE_ID
ADMIN_ORIGIN ADMIN_SUPERUSER_USERNAME ADMIN_SUPERUSER_PASSWORD_HASH ADMIN_MODEL_ACCESS_WRITES_ENABLED
GATEWAY_ENABLED GATEWAY_DEPLOYMENT_FILE GATEWAY_CONTRACT_VERSION'''.split())
KNOWN_RUNTIME = frozenset('''PATH LANG GPG_KEY PYTHON_VERSION PYTHON_SHA256 PYTHONDONTWRITEBYTECODE
PYTHONPATH PYTHONUNBUFFERED HOME HOSTNAME PWD'''.split())


def docker_inspect(name):
    data = subprocess.check_output(['docker', 'inspect', name], timeout=10)
    return json.loads(data)[0]


def parse_env(lines):
    result = {}
    for line in lines:
        line = line.rstrip('\n')
        if not line or line.startswith('#'):
            continue
        key, value = line.split('=', 1)
        if not re.fullmatch(r'[A-Z][A-Z0-9_]*', key) or '\n' in value or '\r' in value or key in result:
            raise ValueError('Unexpected private environment format')
        result[key] = value
    return result


def private_read(path):
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
        raise ValueError('Expected a private regular file')
    return path.read_text()


def put(path, data):
    with path.open('x') as stream:
        stream.write(data)


def put_env(path, values):
    put(path, ''.join(f'{key}={value}\n' for key, value in values.items()))


def existing_catalog(api_id):
    probe = '''import json, pathlib, urllib.request
key = pathlib.Path('/run/secrets/magpie-gateway-key').read_text().strip()
request = urllib.request.Request('http://magpie:41000/v1/models', headers={'Authorization': 'Bearer ' + key})
with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=7) as response:
    doc = json.loads(response.read(2**20))
print(json.dumps([entry['id'] for entry in doc['data']]))
'''
    model_ids = json.loads(subprocess.check_output(
        ['docker', 'exec', api_id, 'python', '-I', '-c', probe], timeout=12, stderr=subprocess.DEVNULL,
    ))
    config = json.loads(private_read(Path('/etc/ajazz-server/magpie-config/magpie/providers.json')))
    if config.get('noAutoGroups') is not True or not isinstance(model_ids, list) or not model_ids:
        raise ValueError('Existing gateway catalog is not explicitly configured')
    providers = {}
    for item in config['providers']:
        if item['id'] in providers or item.get('listOff') is not True or not isinstance(item['models'], list):
            raise ValueError('Magpie provider mapping is ambiguous')
        providers[item['id']] = item['models']
    public = {}
    for model_id in model_ids:
        provider, marker, model = model_id.partition('/')
        if not marker or model not in providers.get(provider, ()):
            raise ValueError('Authorized gateway model lacks a static mapping')
        public.setdefault(provider, []).append(model)
    return public


def prepare(args):
    api = docker_inspect(BASELINE)
    magpie = docker_inspect(MAGPIE)
    if (api['Id'] != args.baseline_id or api['Config']['Labels'].get('com.docker.compose.project')
            or not api['State']['Running'] or not magpie['State']['Running']):
        raise ValueError('Production baseline changed')
    if set(api['NetworkSettings']['Networks']) != {PRIVATE_NETWORK, EGRESS_NETWORK}:
        raise ValueError('Unexpected production API networks')
    if (PRIVATE_NETWORK not in magpie['NetworkSettings']['Networks']
            or magpie['HostConfig'].get('PortBindings') != {'3430/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '3430'}]}):
        raise ValueError('Magpie gateway or native Web exposure changed')
    env = parse_env(api['Config']['Env'])
    if set(env) - API_VARIABLES - KNOWN_RUNTIME:
        raise ValueError('Unmapped environment fields: ' + ', '.join(sorted(set(env) - API_VARIABLES - KNOWN_RUNTIME)))
    api_env = {key: value for key, value in env.items() if key in API_VARIABLES}
    enterprise = api_env['DINGTALK_CORP_ID']
    if not enterprise or api_env['ADMIN_ENTERPRISE_ID'] != enterprise:
        raise ValueError('Existing API scopes do not match')
    query = ('SELECT enterprise_id FROM employees UNION SELECT enterprise_id FROM departments')
    scoped_rows = subprocess.check_output([
        'docker', 'exec', 'ajazz-shared-server-postgres-1', 'sh', '-ec',
        'exec psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', 'sh',
        query,
    ], timeout=12, text=True, stderr=subprocess.DEVNULL).splitlines()
    if scoped_rows != [enterprise]:
        raise ValueError('Stored roster scope does not match the dedicated API')
    policy_file = Path('/etc/ajazz-server/gateway-deployment.json')
    gateway_key = Path('/etc/ajazz-server/magpie-gateway-key')
    expected_mounts = {'/run/secrets/gateway-deployment.json': str(policy_file),
                       '/run/secrets/magpie-gateway-key': str(gateway_key)}
    if {m['Destination']: m['Source'] for m in api['Mounts'] if m['Type'] == 'bind' and not m['RW']} != expected_mounts:
        raise ValueError('Live gateway mount topology changed')
    if (json.loads(private_read(policy_file))['enterprise_id'] != enterprise
            or api_env['GATEWAY_DEPLOYMENT_FILE'] != '/run/secrets/gateway-deployment.json'):
        raise ValueError('Existing gateway policy does not match the API scope')
    web = parse_env(private_read(Path('/etc/ajazz-server/magpie-web.env')).splitlines())
    key = web['MAGPIE_WEB_KEY']
    if not re.fullmatch(r'[A-Za-z0-9._~-]{16,512}', key):
        raise ValueError('Unexpected native Web key format')
    public = existing_catalog(api['Id'])
    if not isinstance(public, dict) or not public:
        raise ValueError('Expected an approved public provider-to-model dictionary')
    token = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}')
    for provider, models in public.items():
        if (not token.fullmatch(provider) or not isinstance(models, list) or not models
                or not all(isinstance(model, str) and token.fullmatch(model) for model in models)
                or len(models) != len(set(models))):
            raise ValueError('Invalid approved model mapping')
    provider_document = {'noAutoGroups': True, 'providers': [
        {'id': provider, 'models': models, 'listOff': True} for provider, models in public.items()
    ]}
    if args.check_only:
        print(f'PASS: dedicated API and approved gateway catalog verified ({len(public)} providers, {sum(map(len, public.values()))} models)')
        return
    dest = args.directory.resolve()
    dest.mkdir(mode=0o700)
    api_env['MAGPIE_MONITOR_ENTERPRISE_ID'] = enterprise
    put_env(dest / 'api.env', api_env)
    put_env(dest / 'reader.env', {
        'MAGPIE_DEDICATED_ENTERPRISE_ID': enterprise,
        'MAGPIE_MONITOR_PUBLIC_MODELS': json.dumps(public, separators=(',', ':')),
        'MAGPIE_MASKING_MANAGEMENT_ENABLED': 'true',
    })
    put(dest / 'magpie-web-key', key + '\n')
    put(dest / 'providers.json', json.dumps(provider_document) + '\n')
    put_env(dest / 'release.env', {
        'RELEASE_API_IMAGE': args.image,
        'RELEASE_PORT': str(args.port),
        'RELEASE_API_ENV': dest / 'api.env',
        'RELEASE_GATEWAY_POLICY': policy_file,
        'RELEASE_GATEWAY_KEY': gateway_key,
        'RELEASE_READER_ENV': dest / 'reader.env',
        'RELEASE_MONITOR_KEY': dest / 'magpie-web-key',
        'RELEASE_MONITOR_PROVIDERS': dest / 'providers.json',
        'RELEASE_PRIVATE_NETWORK': PRIVATE_NETWORK,
        'RELEASE_EGRESS_NETWORK': EGRESS_NETWORK,
    })
    print('PASS: existing API/gateway scope and private Compose inputs verified')


if __name__ == '__main__':
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--directory', type=Path, required=True)
    cli.add_argument('--port', type=int, required=True)
    cli.add_argument('--baseline-id', required=True)
    cli.add_argument('--image', required=True)
    cli.add_argument('--check-only', action='store_true')
    inputs = cli.parse_args()
    if not re.fullmatch(r'[0-9a-f]{64}', inputs.baseline_id) or not re.fullmatch(r'ajazz-admin-api:[0-9]{8}-[0-9]{2}', inputs.image):
        cli.error('Expected the exact baseline ID and tagged release image')
    if inputs.port == 8000 or not 1024 <= inputs.port <= 65535:
        cli.error('Choose a distinct internal staging port')
    os.umask(0o077)
    try:
        prepare(inputs)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if type(exc) is ValueError and isinstance(exc.args[0], str) and not isinstance(exc, json.JSONDecodeError):
            raise SystemExit(f'Private input preflight failed: {exc.args[0]}') from None
        raise SystemExit(f'Private input preflight failed ({type(exc).__name__})') from None
