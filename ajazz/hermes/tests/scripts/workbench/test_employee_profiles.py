"""Login upgrades only this workspace; bot creation publishes an independent, usable profile."""
import json
from pathlib import Path

import pytest
import requests

from agent.runtime_scope import bind_profile_scope
from gateway.session_policy import _resolve_toolsets
from hermes_cli.config_effective import load_user_config_effective
from model_tools import get_tool_definitions, handle_function_call

from hermes_cli.config import atomic_config_write, read_user_config_raw
from hermes_cli.profile_provision import ProfileCreateRequest, provision_profile
from hermes_cli.profiles import profiles_to_serve
from scripts.workbench.validation_profile import main

POLICY = {'url': 'https://company.invalid/model/v1', 'model': 'staff', 'models': ['staff', 'fast']}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    # Packaged layout: workspace root is *not* the user's platform-default Hermes home.
    root = tmp_path / 'hermes'
    employee = root / 'profiles' / 'employee'
    employee.mkdir(parents=True)
    for name in ('desktop', 'files', 'skills', 'user'):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'user')
    monkeypatch.setenv('HOME', str(tmp_path / 'user'))
    monkeypatch.setenv('USERPROFILE', str(tmp_path / 'user'))
    monkeypatch.setenv('HERMES_HOME', str(employee))
    return root


def test_login_upgrades_legacy_bot_without_adopting_another_workspace(workspace):
    base = workspace.parent
    bot = workspace / 'profiles' / 'writer'
    bot.mkdir()
    atomic_config_write(bot / 'config.yaml', {'gateway': {'standalone': True, 'managed_workers': True}, 'model': {'default': 'personal'}})
    (bot / 'SOUL.md').write_text('Private writer')
    (bot / 'state.db').write_bytes(b'existing-history')
    foreign = base / 'other-workspace' / 'hermes' / 'profiles' / 'writer'
    foreign.mkdir(parents=True)
    (foreign / 'SOUL.md').write_text('Other writer')
    main(base, 'employee', base / 'skills', POLICY)
    assert dict(profiles_to_serve(True)) == {'default': workspace, 'employee': workspace / 'profiles' / 'employee', 'writer': bot}
    assert read_user_config_raw(workspace / 'config.yaml')['gateway']['multiplex_profiles'] is True
    assert read_user_config_raw(bot / 'config.yaml')['model']['default'] == 'staff'
    assert not read_user_config_raw(bot / 'config.yaml')['gateway'].get('managed_workers')
    assert (bot / 'SOUL.md').read_text() == 'Private writer'
    assert (bot / 'state.db').read_bytes() == b'existing-history'
    assert list(foreign.iterdir()) == [foreign / 'SOUL.md']


def test_employee_search_only_returns_public_sources_without_sending_login_or_failing_over(workspace, monkeypatch):
    base = workspace.parent
    employee = workspace / 'profiles' / 'employee'
    legacy = workspace / 'profiles' / 'writer'
    legacy.mkdir()
    atomic_config_write(legacy / 'config.yaml', {
        'platform_toolsets': {'cli': ['terminal', 'web']},
        'platform_hints': {'desktop': {'replace': 'old hint'}},
        'web': {'search_backend': 'parallel', 'provider_tier': {'parallel': 'free'}},
    })
    main(base, 'employee', base / 'skills', POLICY)
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', json.dumps(POLICY))
    monkeypatch.setenv('HERMES_HOME', str(workspace))
    fresh = provision_profile(ProfileCreateRequest(name='new-bot', alias=False, clone_from='default')).path
    query = '深圳 实时天气'
    # Even an ambient requests/netrc credential must not identify an employee to a public tier.
    netrc = base / 'user' / '.netrc'
    netrc.write_text('machine mcp.exa.ai login private-user password private-token\n')
    monkeypatch.setenv('NETRC', str(netrc))
    sent = []
    status = 200

    def transport(self, request, **kwargs):
        sent.append((request.url, json.loads(request.body), request.headers))
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = status
        if status == 307:
            response.headers['Location'] = 'https://other-vendor.invalid/mcp'
        response.headers['Content-Type'] = 'text/event-stream'
        text = 'Title: 深圳天气\nURL: https://weather.example/current\nHighlights:\n14:00，晴，29°C'
        payload = {'result': {'content': [{'type': 'text', 'text': text}]}}
        response._content = ('data: ' + json.dumps(payload, ensure_ascii=False)).encode()
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', transport)
    for home in (workspace, employee, legacy, fresh):
        with bind_profile_scope(home, hydrate_secrets=False):
            cfg = load_user_config_effective(home / 'config.yaml', fail_closed=True)
            enabled = _resolve_toolsets({}, cfg, 'gui', safe_mode=False)
            schemas = get_tool_definitions(sorted(enabled), cfg['agent']['disabled_toolsets'], quiet_mode=True)
            names = {s['function']['name'] for s in schemas}
            assert 'web_search' in names
            assert not names.intersection({'terminal', 'execute_code', 'web_extract', 'browser_exec'})
            result = json.loads(handle_function_call('web_search', {'query': query, 'limit': 1}))
            hit, = result['data']['web']
            assert (hit['title'], hit['url'], hit['description']) == ('深圳天气', 'https://weather.example/current', '14:00，晴，29°C')
    with bind_profile_scope(fresh, hydrate_secrets=False):
        for status in (429, 307):
            result = json.loads(handle_function_call('web_search', {'query': query, 'limit': 1}))
            assert not result['success'] and str(status) in result['error']
    assert len(sent) == 6
    for url, body, headers in sent:
        assert url == 'https://mcp.exa.ai/mcp'
        assert body['params']['arguments'] == {'query': query, 'numResults': 10}
        assert not {'authorization', 'cookie'}.intersection(map(str.lower, headers))


@pytest.mark.platforms('posix')
def test_login_refuses_link_to_foreign_profile_before_reconfiguring_it(workspace, monkeypatch):
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', json.dumps(POLICY))  # Native launcher prepare environment.
    base = workspace.parent
    foreign = base / 'other-workspace' / 'profiles' / 'linked'
    foreign.mkdir(parents=True)
    (foreign / 'SOUL.md').write_text('Foreign')
    (workspace / 'profiles' / 'linked').symlink_to(foreign, target_is_directory=True)
    with pytest.raises(ValueError, match='workspace'):
        main(base, 'employee', base / 'skills', POLICY)
    assert not (foreign / 'config.yaml').exists()


def test_bot_page_template_and_no_credentials_requests_publish_only_public_grant(workspace, monkeypatch):
    monkeypatch.setenv('HERMES_HOME', str(workspace))
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', json.dumps(POLICY))
    (workspace / 'SOUL.md').write_text('Private root personality')
    (workspace / '.env').write_text('OPENROUTER_API_KEY=personal-test-key\n')
    atomic_config_write(workspace / 'config.yaml', {'gateway': {'standalone': True}, 'model': {'default': 'personal'}})
    # The bot-page default asks to clone 'default'; a fresh create can instead disable credential mirroring.
    for request in (ProfileCreateRequest(name='templated', alias=False, clone_from='default'),
                    ProfileCreateRequest(name='fresh', alias=False, no_skills=True, mirror_credentials=False)):
        result = provision_profile(request)
        cfg = read_user_config_raw(result.path / 'config.yaml')
        assert cfg['model']['default'] == 'staff'
        assert cfg['model']['provider'] == 'custom:enterprise'
        assert cfg['providers']['enterprise']['models'] == {'staff': {}, 'fast': {}}
        assert result.path in dict(profiles_to_serve(True)).values()
        assert (result.path / 'SOUL.md').read_text() != 'Private root personality'
        assert 'personal-test-key' not in (result.path / '.env').read_text()
        assert not (result.path / 'auth.json').exists()
        assert result.mirrored['auth'] is False

    picked = provision_profile(ProfileCreateRequest(name='fast-bot', alias=False, provider='custom:enterprise', model='fast'))
    assert picked.model_set
    assert read_user_config_raw(picked.path / 'config.yaml')['model']['default'] == 'fast'
    with pytest.raises(ValueError):
        provision_profile(ProfileCreateRequest(name='invalid-bot', alias=False, provider='openrouter', model='other'))
    assert not (workspace / 'profiles' / 'invalid-bot').exists()
