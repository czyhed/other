"""Offline contract checks for the account-to-local-state boundary (no model/GUI)."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from workspace import parse, project


def check():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        first, second = str(uuid4()), str(uuid4())
        raw = json.dumps({'workspace_id': first, 'display_name': 'Example', 'skills': [
            {'name': 'brief', 'content': '---\nname: brief\ndescription: Short brief\n---\nUse bullet points.'}
        ]}).encode()
        docs = parse(raw, first)
        digest = project(root, first, docs)
        assert digest == project(root, first, docs)
        dest = root / 'workspaces' / first / 'company-skills'
        assert (dest / digest / 'brief/SKILL.md').read_text() == docs['brief']
        detached = project(root, first, {})
        assert not list((dest / detached).iterdir())
        assert not list((root / 'workspaces' / second / 'company-skills' / project(root, second, {})).iterdir())
        try:
            parse(raw, second)
        except ValueError:
            pass
        else:
            raise AssertionError('workspace mismatch accepted')
        (dest / digest / 'brief/SKILL.md').write_text('keep this edit')
        try:
            project(root, first, docs)
        except ValueError:
            pass
        else:
            raise AssertionError('unexpectedly accepted modified company document')
        assert (dest / digest / 'brief/SKILL.md').read_text() == 'keep this edit'
    print('PASS: workspace isolation, repeat sync, new-session revocation, conflict preservation')


if __name__ == '__main__':
    check()
