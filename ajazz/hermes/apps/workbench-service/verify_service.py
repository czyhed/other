"""Destructive only to a fresh temporary edition and its own Compose project/volume."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4


BASE = 'http://127.0.0.1:8765'


def request(path, **kwargs):
    try:
        with urlopen(Request(BASE + path, **kwargs), timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def verify(root):
    pkg = root / 'bundle' / 'validation-brief'
    pkg.mkdir(parents=True)
    (root / 'files').mkdir()
    (root / 'skills').mkdir()
    doc = b'---\nname: validation-brief\ndescription: Prepare a brief\n---\nWrite a short brief.\n'
    (pkg / 'SKILL.md').write_bytes(doc)
    env = dict(os.environ, WORKBENCH_ROOT=str(root), WORKBENCH_UID=str(os.getuid()),
               WORKBENCH_GID=str(os.getgid()), WORKBENCH_DB_PASSWORD=secrets.token_hex(24))
    project = 'wbcheck' + uuid4().hex[:12]

    def compose(*args, check=True):
        return subprocess.run(['docker', 'compose', '-p', project, *args], check=check,
                              cwd=Path(__file__).parent, env=env).returncode

    def cli(*args, check=True):
        return compose('exec', '-T', 'api', 'python', '-m', 'workbench.cli', *args, check=check)

    def workspace():
        status, body = request('/workspace')
        assert status == 200, (status, body)
        return json.loads(body)

    try:
        compose('up', '-d', '--build', '--wait')
        empty = workspace()
        UUID(empty['id'])
        assert empty == dict(id=empty['id'], profile='validation', cwd=str(root / 'files'), skills=[])
        assert request('/workspace', headers={'Host': 'not-local.invalid'})[0] == 400
        assert request('/workspace', headers={'Origin': 'https://not-local.invalid'})[0] == 403
        assert request('/workspace', method='POST')[0] == 405
        assert cli('assign', '../files', check=False) != 0
        assert cli('assign', 'missing', check=False) != 0
        cli('assign', 'validation-brief')
        cli('assign', 'validation-brief')
        link = '/skills/validation-brief/SKILL.md'
        assert workspace()['skills'] == [dict(name='validation-brief', description='Prepare a brief', href=link)]
        assert (root / 'skills/validation-brief/SKILL.md').read_bytes() == doc
        assert request(link) == (200, doc)
        compose('down')
        compose('up', '-d', '--wait')
        assert workspace()['id'] == empty['id'] and request(link) == (200, doc)
        cli('unassign', 'validation-brief')
        assert workspace() == empty and request(link)[0] == 404
        assert not os.path.lexists(root / 'skills/validation-brief') and (pkg / 'SKILL.md').read_bytes() == doc
    finally:
        compose('down', '--volumes', check=False)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='workbench-smoke-') as temp:
        verify(Path(temp).resolve())
    print('PASS: local REST, database persistence and runtime projection')
