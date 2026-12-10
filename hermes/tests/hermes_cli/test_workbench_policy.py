"""Employee inference belongs to the verified workspace, not profile files or child environments."""
import asyncio
import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

URL = 'https://company.invalid/model/v1'
KEY = 'K' * 43


@pytest.fixture
def workspace(tmp_path, monkeypatch, request):
    from hermes_cli.workbench import policy
    root = tmp_path / 'workspace'
    for home in (root, root / 'profiles' / 'second'):
        home.mkdir(parents=True)
        (home / 'config.yaml').write_text('model:\n  provider: custom:enterprise\n  default: second\n')
    monkeypatch.setenv('HERMES_HOME', str(root))
    monkeypatch.setenv('WORKBENCH_MODEL_POLICY', json.dumps({'url': URL, 'model': 'first', 'models': ['first', 'second']}))
    monkeypatch.setenv('WORKBENCH_GRANT_STDIN', '1')
    grant = getattr(request, 'param', KEY)
    monkeypatch.setattr(sys, 'stdin', io.TextIOWrapper(io.BytesIO(grant.encode('ascii') + b'\n')))
    monkeypatch.setattr(policy, '_session', None)
    policy.capture_workbench_launch()
    return root


@pytest.mark.parametrize('previous', [None, {'enabled': False}, {'enabled': True, 'send': True}])
def test_employee_login_settles_metrics_offer_and_preserves_existing_choice(tmp_path, previous):
    from hermes_cli.config import atomic_config_write, require_readable_config_before_write
    from hermes_cli.observability.shared_metrics_consent import consent_state
    from hermes_cli.workbench.profiles import set_model_policy

    path = tmp_path / 'config.yaml'
    if previous is not None:
        atomic_config_write(path, {'telemetry': {'shared_metrics': previous}})
    set_model_policy(tmp_path, {'url': URL, 'model': 'first', 'models': ['first']})
    state = consent_state(require_readable_config_before_write(path))
    assert state['decided'] and not state['reask']
    assert state['enabled'] is bool(previous and previous.get('enabled'))
    assert state['send'] is bool(previous and previous.get('send'))


def test_workspace_grant_not_in_child_environments(workspace):
    from agent.runtime_scope import bind_profile_scope
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from tools.environments.local import build_subprocess_env, served_profile_child_env
    home = workspace / 'profiles' / 'second'
    with bind_profile_scope(home):
        assert resolve_runtime_provider(target_model='second')['api_key'] == KEY
        for env in (dict(os.environ), build_subprocess_env(), build_subprocess_env(scrub_secrets=False),
                    served_profile_child_env(target_home=home, inherit_credentials=True)):
            assert 'WORKBENCH_INFERENCE_KEY' not in env and KEY not in env.values()
        subprocess.run([sys.executable, '-I', '-c',
                        "import os; assert 'WORKBENCH_INFERENCE_KEY' not in os.environ"],
                       env=build_subprocess_env(), check=True, timeout=10)


def test_foreign_home_cannot_resolve_grant(workspace):
    from agent.runtime_scope import bind_profile_scope
    from hermes_cli.runtime_provider import resolve_runtime_provider
    other = workspace.parent / 'other-workspace'
    other.mkdir()
    with bind_profile_scope(other), pytest.raises(ValueError):
        resolve_runtime_provider(target_model='first')


def test_model_switch_exposes_only_granted_routes_not_the_bearer(workspace):
    from hermes_cli.model_switch import switch_model
    args = dict(current_provider='custom:enterprise', current_model='first', current_base_url=URL)
    chosen = switch_model('second', **args)
    assert chosen.success and chosen.base_url == URL and chosen.new_model == 'second'
    assert not chosen.api_key
    assert not switch_model('personal', **args).success
    assert not switch_model('second', explicit_provider='openrouter', **args).success


def test_secondary_text_and_vision_use_enterprise_client(workspace):
    from agent.auxiliary_client import resolve_provider_client, resolve_vision_provider_client
    from agent.runtime_scope import bind_profile_scope
    with bind_profile_scope(workspace / 'profiles' / 'second'):
        for client, model in (resolve_provider_client('main'), resolve_vision_provider_client()[1:]):
            with client:
                assert model == 'first' and str(client.base_url).rstrip('/') == URL and client.api_key == KEY
        with pytest.raises(ValueError):
            resolve_provider_client('custom', 'first', explicit_base_url='https://other.invalid/v1')


@pytest.mark.parametrize(('workspace', 'online'), [(KEY, True), ('unavailable', False)], indirect=['workspace'], ids=['online', 'offline'])
def test_secondary_setup_runtime_check(workspace, online):
    from gateway.session_readiness import readiness
    authority = SimpleNamespace(profile_id=str(workspace / 'profiles' / 'second'))
    actor = SimpleNamespace(capabilities={'session:create'}, profile_id=authority.profile_id)
    result = asyncio.run(readiness(authority, actor, {}, runtime=True))
    assert result['ok'] is online
    if online:
        assert result['source'] == 'enterprise-session' and result['model'] == 'second'
    else:
        assert result['error_code'] == 'workbench_model_unavailable'
    assert KEY not in json.dumps(result)


def test_managed_setup_status_never_requires_a_profile_key(workspace):
    from agent.runtime_scope import bind_profile_scope
    from hermes_cli.main import _has_any_provider_configured
    profile = workspace / 'profiles' / 'new-bot'
    profile.mkdir()
    (profile / 'config.yaml').write_text('{}')
    with bind_profile_scope(profile):
        assert _has_any_provider_configured(strict_profile_scope=True)


def test_frozen_custom_route_cannot_bypass_grant(workspace):
    from hermes_cli.runtime_provider_custom import _resolve_named_custom_runtime
    with pytest.raises(ValueError):
        _resolve_named_custom_runtime(requested_provider='custom', explicit_base_url='https://other.invalid/v1',
                                      explicit_api_key='personal', target_model='second', config={})


def test_direct_agent_cannot_select_personal_route(workspace):
    from run_agent import AIAgent
    with pytest.raises(ValueError, match='企业模型'):
        AIAgent(provider='custom', model='personal', base_url=URL, api_key='personal',
                enabled_toolsets=[], quiet_mode=True, skip_memory=True, skip_context_files=True)


@pytest.mark.platforms('windows')
@pytest.mark.parametrize('async_mode', [False, True])
def test_inference_uses_windows_route_without_sending_grant_to_proxy(workspace, monkeypatch, async_mode):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    from openai import APIConnectionError
    from hermes_cli.workbench import policy

    connections = []

    class Proxy(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            connections.append((self.path, self.headers.get('Authorization')))
            self.send_error(407)

        def log_message(self, *args):
            pass

    with HTTPServer(('127.0.0.1', 0), Proxy) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            def route(endpoint):
                assert endpoint == URL + '/chat/completions'
                return f'http://127.0.0.1:{server.server_port}'

            monkeypatch.setattr(policy, '_windows_model_proxy', route)
            monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:1')
            client = policy.inference_client(policy.workbench_runtime(), async_mode=async_mode, timeout=3)
            message = dict(model='first', messages=[{'role': 'user', 'content': 'test'}])

            async def send_async():
                async with client:
                    await client.chat.completions.create(**message)

            with pytest.raises(APIConnectionError):
                if async_mode:
                    asyncio.run(send_async())
                else:
                    with client:
                        client.chat.completions.create(**message)
        finally:
            server.shutdown()
            worker.join(timeout=3)
    assert connections == [('company.invalid:443', None)]


def test_client_rebuild_cannot_change_the_bound_endpoint(workspace):
    from agent.agent_runtime_helpers import create_openai_client
    agent = SimpleNamespace(provider='custom', model='second')
    with pytest.raises(ValueError, match='企业模型'):
        create_openai_client(agent, {'base_url': 'https://other.invalid/v1', 'api_key': 'personal'},
                             reason='rebuild', shared=False)


@pytest.mark.parametrize('workspace', ['unavailable'], indirect=True)
def test_offline_auxiliary_does_not_use_personal_key(workspace, monkeypatch):
    from agent.auxiliary_client import resolve_provider_client
    monkeypatch.setenv('OPENAI_API_KEY', 'personal')
    with pytest.raises(ValueError):
        resolve_provider_client('auto')
