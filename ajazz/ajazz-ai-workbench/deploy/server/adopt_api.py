"""Switch a preverified staging API to the occupied production loopback port."""

from argparse import ArgumentParser
from contextlib import closing
import fcntl
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import time


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=90).strip()


def inspect(container):
    item, = json.loads(docker('inspect', container))
    return item


def request(port, path):
    with closing(HTTPConnection('127.0.0.1', port, timeout=3)) as connection:
        connection.request('GET', path)
        response = connection.getresponse()
        return response.status, response.read()


def probe(port, *, candidate):
    ready = {'status': 'ready', 'database': 'ok', 'redis': 'ok'}
    for _ in range(45):
        try:
            status, body = request(port, '/api/v1/health/ready')
            if status == 200 and json.loads(body) == ready:
                break
        except (OSError, ValueError):
            pass
        time.sleep(.5)
    else:
        raise RuntimeError('API readiness failed')
    status, page = request(port, '/admin/')
    if status != 200:
        raise RuntimeError('Admin page failed')
    assets = re.findall(rb'(?:src|href)="(/admin/assets/[^" ]+)"', page)
    if not any(path.endswith(b'.js') for path in assets) or not any(path.endswith(b'.css') for path in assets):
        raise RuntimeError('Missing admin JS or CSS')
    for asset in assets:
        status, data = request(port, asset.decode())
        if status != 200 or not data:
            raise RuntimeError('Admin asset request failed')
    for route, expected in (
        ('/api/admin/auth/me', 401),
        ('/api/workbench/auth/callback', 400),
        ('/api/admin/gateway/masking/settings', 401 if candidate else 404),
    ):
        status, _ = request(port, route)
        if status != expected:
            raise RuntimeError(f'{route} returned {status}, expected {expected}')


def snapshot(names):
    return {
        name: (item['Id'], item['Image'], item['State']['StartedAt'],
               sorted(item['Mounts'], key=lambda mount: mount['Destination']))
        for name in names for item in [inspect(name)] if item['State']['Running']
    }


def loopback_ports(item):
    ports = item['HostConfig'].get('PortBindings') or {}
    if set(ports) != {'8000/tcp'}:
        raise RuntimeError('API container advertises unexpected ports')
    binding, = ports['8000/tcp']
    if binding['HostIp'] != '127.0.0.1':
        raise RuntimeError('API is not restricted to loopback')
    return int(binding['HostPort'])


def cutover(args):
    base = ('compose', '--project-name', args.project, '--env-file', str(args.env), '-f', str(args.compose))

    def compose(port, *action):
        return subprocess.check_output(['docker', *base, *action], text=True, timeout=90,
                                       env=dict(os.environ, RELEASE_PORT=str(port))).strip()

    def candidate_at(port):
        identity = compose(port, 'ps', '-q', 'api')
        item = inspect(identity)
        labels = item['Config']['Labels']
        if (not item['State']['Running'] or item['Image'] != args.image_id
                or labels.get('com.docker.compose.project') != args.project
                or labels.get('com.docker.compose.service') != 'api'
                or loopback_ports(item) != port):
            raise RuntimeError('Compose API does not match the verified release')
        return item

    baseline = inspect(args.baseline_id)
    deps = snapshot(args.dependency)
    if len(deps) != len(args.dependency):
        raise RuntimeError('A required dependency is down')
    if baseline['Config']['Labels'].get('com.docker.compose.project') or loopback_ports(baseline) != args.live_port:
        raise RuntimeError('Unexpected old API deployment topology')
    if args.staging_port == args.live_port:
        raise RuntimeError('Staging and live ports must differ')

    if args.action == 'rollback':
        candidate_at(args.live_port)
        if baseline['State']['Running']:
            raise RuntimeError('Old API is already running')
        compose(args.live_port, 'stop', '-t', '5', 'api')
        docker('start', args.baseline_id)
        probe(args.live_port, candidate=False)
        if snapshot(args.dependency) != deps:
            raise RuntimeError('Dependency identity changed during rollback')
        print('PASS: original API restored with the existing dependencies')
        return

    if not baseline['State']['Running']:
        raise RuntimeError('Old API is not running at the live port')
    candidate_at(args.staging_port)
    probe(args.staging_port, candidate=True)
    probe(args.live_port, candidate=False)
    docker('stop', '-t', '10', args.baseline_id)
    try:
        compose(args.live_port, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate', 'api')
        candidate_at(args.live_port)
        probe(args.live_port, candidate=True)
        if snapshot(args.dependency) != deps:
            raise RuntimeError('Dependency identity changed during cutover')
    except BaseException:
        compose(args.live_port, 'stop', '-t', '5', 'api')
        docker('start', args.baseline_id)
        probe(args.live_port, candidate=False)
        raise
    print('PASS: Compose API took the live port and dependencies retained their identity')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['activate', 'rollback'])
    parser.add_argument('--compose', type=Path, required=True)
    parser.add_argument('--env', type=Path, required=True)
    parser.add_argument('--lock', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--baseline-id', required=True)
    parser.add_argument('--image-id', required=True)
    parser.add_argument('--live-port', type=int, default=8000)
    parser.add_argument('--staging-port', type=int, required=True)
    parser.add_argument('--dependency', action='append', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', args.image_id) or not re.fullmatch(r'[0-9a-f]{64}', args.baseline_id):
        parser.error('Use full Docker IDs from this release preflight')
    lock = os.open(args.lock, os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    with os.fdopen(lock, 'w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cutover(args)
