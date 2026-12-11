"""Offline check against a checkout's real Hermes skill catalog, not a mocked runtime."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from workbench.packages import Packages


def verify(root):
    repo = Path(__file__).resolve().parents[2]
    profile = root / 'hermes/profiles/validation'
    profile.mkdir(parents=True)
    cwd, skills, bundle = (root / name for name in ('files', 'skills', 'bundle'))
    for path in (cwd, skills, bundle):
        path.mkdir()
    name = 'one-three-one-rule'
    shutil.copytree(repo / 'optional-skills/communication' / name, bundle / name)
    env = {'HOME': str(root), 'HERMES_HOME': str(profile), 'HERMES_RUNTIME_DIR': str(root / 'runtime'),
           'PYTHONPATH': str(repo), 'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1'}

    def hermes(code):
        return subprocess.check_output([sys.executable, '-c', code], cwd=cwd, env=env, text=True)

    hermes('from pathlib import Path; from hermes_cli.config import atomic_config_write; '
           f'atomic_config_write(Path({str(profile / "config.yaml")!r}), '
           f'{{"skills": {{"external_dirs": [{str(skills)!r}]}}}})')
    probe = ("from tools.skills_tool import skill_view; "
             f"print(skill_view({name!r}, preprocess=False))")
    packages = Packages(bundle, skills)
    packages.validate(name)
    packages.enable(name)
    loaded = json.loads(hermes(probe))
    assert loaded['success'] and loaded['content'] == (bundle / name / 'SKILL.md').read_text(), loaded
    packages.disable(name)
    assert not json.loads(hermes(probe)).get('success')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='workbench-hermes-') as temp:
        verify(Path(temp).resolve())
    print('PASS: new Hermes sessions resolve the assigned package only while assigned')
