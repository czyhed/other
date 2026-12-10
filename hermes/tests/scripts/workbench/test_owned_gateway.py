"""A signed-in workspace owns one foreground host; a second desktop does not adopt it."""
import json
import os
from pathlib import Path
import subprocess
import sys
from queue import Queue
from threading import Thread

import pytest

from hermes_cli.gateway_runtime import discover_gateway_endpoint
from hermes_cli.gateway_runtime_discovery import query_identify

REPO = Path(__file__).resolve().parents[3]
SUPERVISOR = REPO / 'enterprise-workbench/runtime/owned_gateway.py'


@pytest.mark.platforms('posix')
def test_bound_cli_and_pm_do_not_admit_an_external_profile_alias(tmp_path, monkeypatch):
    from hermes_cli.profiles import list_profile_names, resolve_profile_env
    from pm.plugins_state import dependency_homes

    root = tmp_path / 'workspace' / 'hermes'
    employee = root / 'profiles' / 'employee'
    foreign = tmp_path / 'other' / 'hermes' / 'profiles' / 'bot'
    for home in (employee, foreign):
        home.mkdir(parents=True)
        (home / 'config.yaml').write_text('{}')
    alias = employee.parent / 'external'
    alias.symlink_to(foreign, target_is_directory=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'user'))
    monkeypatch.setenv('HERMES_HOME', str(employee))
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', '{}')
    assert list_profile_names() == ['default', 'employee']
    assert dependency_homes() == [root, employee]
    with pytest.raises(FileNotFoundError):
        resolve_profile_env('external')
    assert discover_gateway_endpoint(alias).reason_code == 'profile_mismatch'


def test_packaged_pm_does_not_move_its_dependency_inventory_to_a_foreign_scope(tmp_path, monkeypatch):
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    from pm.environments import store_root
    from pm.plugins_state import dependency_homes

    payload = tmp_path / 'installation' / 'agent-payload'
    repo = payload / 'hermes-agent'
    repo.mkdir(parents=True)
    (payload / 'manifest.json').write_text(json.dumps({'repo': 'hermes-agent', 'store': 'tools'}))
    monkeypatch.delenv('HERMES_RUNTIME_DIR', raising=False)
    root = tmp_path / 'workspace' / 'hermes'
    bot = root / 'profiles' / 'bot'
    bot.mkdir(parents=True)
    (bot / 'config.yaml').write_text('{}')
    monkeypatch.setenv('HOME', str(tmp_path / 'user'))
    monkeypatch.setenv('HERMES_HOME', str(bot))
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', '{}')
    token = set_hermes_home_override(tmp_path / 'foreign' / 'profiles' / 'bot')
    try:
        assert store_root(repo) == payload / 'tools'
        assert dependency_homes() == [root, bot]
    finally:
        reset_hermes_home_override(token)


def test_employee_ensure_never_replaces_the_supervisors_stopped_host(tmp_path, monkeypatch):
    from hermes_cli.gateway_runtime import ensure_gateway_runtime
    # If a client elects itself owner, even looking for an OS service is already too late.
    from hermes_cli import gateway_runtime_service
    monkeypatch.setattr(gateway_runtime_service, 'discover_existing_gateway_service',
                        lambda *args, **kwargs: pytest.fail('client tried to start a service'))
    monkeypatch.setenv('HOME', str(tmp_path / 'user'))
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', '{}')
    assert ensure_gateway_runtime(tmp_path, timeout=2).state == 'absent'


@pytest.mark.spawns_gateway_lookalike
def test_supervisor_owns_root_and_serves_only_its_workspace(tmp_path, monkeypatch):
    root = tmp_path / 'verified' / 'hermes'
    employee = root / 'profiles' / 'employee'
    bot = root / 'profiles' / 'bot'
    foreign = tmp_path / 'other' / 'hermes' / 'profiles' / 'employee'
    for home in (root, employee, bot, foreign):
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        (home / 'config.yaml').write_text(json.dumps({
            'gateway': {'multiplex_profiles': True}, 'local_runtime': {'enabled': False},
            'model': {'provider': 'custom', 'default': 'offline', 'base_url': 'http://127.0.0.1:1/v1'},
        }))
    (root / 'active_profile').write_text('employee\n')
    user = tmp_path / 'user'
    user.mkdir()
    files = root.parent / 'files'
    files.mkdir()
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'PATH', 'LANG', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TMP', 'TEMP', 'TMPDIR'}}
    env['WORKBENCH_MODEL_POLICY'] = json.dumps({'url': 'http://127.0.0.1:1/model/v1', 'model': 'offline', 'models': ['offline']})
    env.update(HOME=str(user), USERPROFILE=str(user), LOCALAPPDATA=str(user / 'local'),
               APPDATA=str(user / 'roaming'), HERMES_HOME=str(root), PYTHONPATH=str(REPO),
               PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', HF_HUB_OFFLINE='1')
    cmd = [sys.executable, '-P', str(SUPERVISOR)]
    with (tmp_path / 'runtime.log').open('w+') as log, subprocess.Popen(
            cmd, env=env, cwd=files, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log) as owner:
        try:
            owner.stdin.write(b'G' * 43 + b'\n')
            owner.stdin.flush()
            lines = Queue()
            Thread(target=lambda: lines.put(owner.stdout.readline()), daemon=True).start()
            line = lines.get(timeout=100)
            log.seek(0)
            assert line.strip() == b'ready', log.read()[-1500:]
            # Discovery is a separate desktop CLI invocation under the same public binding, no grant.
            monkeypatch.setenv('HERMES_HOME', str(root))
            monkeypatch.setenv('WORKBENCH_MODEL_POLICY', env['WORKBENCH_MODEL_POLICY'])
            host = query_identify(root, timeout=2)
            for home in (root, employee, bot):
                found = discover_gateway_endpoint(home)
                assert found.state == 'ready' and found.endpoint.instance_id == host['instance_id']
                assert Path(found.endpoint.profile_id) == home.resolve()
            assert discover_gateway_endpoint(foreign).reason_code == 'profile_mismatch'
            with monkeypatch.context() as other_desktop:
                other_desktop.setenv('HERMES_HOME', str(foreign.parent.parent))
                assert discover_gateway_endpoint(employee).reason_code == 'profile_mismatch'
                assert discover_gateway_endpoint(foreign).state == 'absent'
            duplicate = subprocess.run(cmd, env=env, cwd=files, input=b'', capture_output=True, timeout=15, check=False)
            assert duplicate.returncode == 73 and duplicate.stdout == b''
            assert query_identify(root, timeout=2)['instance_id'] == host['instance_id']
        finally:
            owner.stdin.close()
            owner.wait(timeout=25)
    assert discover_gateway_endpoint(root).state == 'absent'
