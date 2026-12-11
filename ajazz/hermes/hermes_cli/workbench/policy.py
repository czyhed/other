"""Verified employee model routes. Only the gateway process owns the login-time bearer."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

_POLICY = 'WORKBENCH_MODEL_POLICY'
_KEY = 'WORKBENCH_INFERENCE_KEY'
_DENIED = '此员工会话只能使用已授权的企业模型。'
_UNAVAILABLE = '企业模型未就绪，请联系管理员，修复后重新打开工作台。'
PROVIDER = 'custom:enterprise'


class WorkbenchModelUnavailable(ValueError):
    error_code = 'workbench_model_unavailable'


@dataclass(frozen=True)
class WorkbenchPolicy:
    url: str
    model: str
    models: tuple[str, ...]

    def inventory(self, selected: str) -> dict:
        return {'provider': PROVIDER, 'model': selected if selected in self.models else self.model,
                'providers': [{'slug': PROVIDER, 'name': '企业模型', 'models': list(self.models),
                               'is_current': True, 'is_user_defined': True, 'api_url': self.url}]}


@dataclass(frozen=True)
class _Session:
    policy: WorkbenchPolicy
    root: Path
    owner: int
    key: str = field(repr=False)


_session: _Session | None = None


def _parse(raw: str) -> WorkbenchPolicy:
    try:
        data = json.loads(raw)
        url, model, aliases = data['url'], data['model'], data['models']
        address = urlsplit(url)
        allowed_scheme = address.scheme == 'https' or (
            address.scheme == 'http' and address.hostname in {'127.0.0.1', 'localhost', '::1'})
        if (not allowed_scheme or not address.hostname or address.username is not None
                or address.path != '/model/v1' or address.query or address.fragment
                or not isinstance(aliases, list) or not 1 <= len(aliases) <= 64
                or not all(isinstance(a, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', a) for a in aliases)
                or len(set(aliases)) != len(aliases) or model not in aliases):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise WorkbenchModelUnavailable(_UNAVAILABLE) from None
    return WorkbenchPolicy(url, model, tuple(aliases))


def capture_workbench_launch() -> None:
    """Consume the supervisor handoff before dotenv, plugins or child spawns. Never refresh from profile state."""
    global _session
    if _POLICY not in os.environ:
        return
    os.environ.pop(_KEY, None)  # never adopt a legacy or profile-provided env credential
    private_pipe = os.environ.pop('WORKBENCH_GRANT_STDIN', None) == '1'
    if _session is None:
        root = os.environ.get('HERMES_HOME', '')  # verified supervisor's launch root, before profile selection
        if not Path(root).is_absolute():
            raise WorkbenchModelUnavailable(_UNAVAILABLE)
        policy = _parse(os.environ[_POLICY])
        key = ''
        if private_pipe:
            line = sys.stdin.buffer.readline(46)
            if re.fullmatch(rb'[A-Za-z0-9_-]{43}\n', line):
                key = line[:-1].decode('ascii')
        _session = _Session(policy, Path(root).resolve(), os.getpid(), key)


def workbench_policy() -> WorkbenchPolicy | None:
    if _session is None:
        # Alternate Python entrypoints may see the public restriction, never a private credential.
        return _parse(os.environ[_POLICY]) if _POLICY in os.environ else None
    return _session.policy


def switch_selection(raw_input, provider, current_provider, is_global):
    from hermes_cli.model_switch import ModelSwitchResult
    try:
        runtime = workbench_runtime(provider, raw_input.strip())
    except WorkbenchModelUnavailable as exc:
        return ModelSwitchResult(success=False, error_message=str(exc))
    if runtime:
        return ModelSwitchResult(success=True, new_model=runtime['model'], target_provider=PROVIDER,
                                 provider_changed=current_provider != PROVIDER, provider_label='企业模型',
                                 base_url=runtime['base_url'], api_mode=runtime['api_mode'], is_global=is_global)
    return None


def _windows_model_proxy(endpoint: str) -> str | None:
    """Resolve this HTTPS destination using the same current-user proxy as desktop login."""
    import subprocess
    import win32api

    # Resolve only a public URL. No grant, profile environment, or chat body goes to the helper.
    system = Path(win32api.GetSystemDirectory())
    shell = system / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    resolve = """
$ErrorActionPreference = 'Stop'
$uri = [Uri][Console]::ReadLine()
if ($uri.IsLoopback) { [Console]::Write('DIRECT'); exit 0 }
$proxy = [Net.WebRequest]::GetSystemWebProxy().GetProxy($uri)
if ($null -eq $proxy -or $proxy -eq $uri) { [Console]::Write('DIRECT'); exit 0 }
if ($proxy.Scheme -notin 'http','https' -or $proxy.UserInfo) { exit 1 }
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::Write($proxy.GetLeftPart([UriPartial]::Authority))
"""
    try:
        result = subprocess.run(
            [str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', resolve],
            input=endpoint.encode('ascii') + b'\n', stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'SystemRoot': str(system.parent), 'WINDIR': str(system.parent), 'PATH': str(system)},
            cwd=system, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=20,
        )
        route = result.stdout.decode('utf-8')
        if route == 'DIRECT':
            return None
        proxy = urlsplit(route)
        if proxy.scheme in {'http', 'https'} and proxy.hostname and proxy.username is None:
            return route
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise WorkbenchModelUnavailable('无法读取 Windows 为企业模型设置的代理，请检查系统代理后重试。')


def inference_client(runtime: dict, *, async_mode=False, timeout=None):
    """Use the employee route with verified TLS and request-scoped authorization."""
    import httpx
    from openai import AsyncOpenAI, OpenAI
    endpoint = httpx.URL(runtime['base_url'] + '/chat/completions')

    def authorize(request):
        # SDK clients are reusable: authorize the final URL and model, not just their construction.
        if request.method != 'POST' or request.url != endpoint:
            raise WorkbenchModelUnavailable(_DENIED)
        body = json.loads(request.content)
        if not isinstance(body, dict) or not body.get('model'):
            raise WorkbenchModelUnavailable(_DENIED)
        workbench_runtime(model=body['model'], base_url=runtime['base_url'], api_key=runtime['api_key'])
        request.headers['Authorization'] = 'Bearer ' + runtime['api_key']

    async def authorize_async(request):
        authorize(request)

    proxy = _windows_model_proxy(str(endpoint)) if sys.platform == 'win32' else None
    http = (httpx.AsyncClient if async_mode else httpx.Client)(
        proxy=proxy, trust_env=False, follow_redirects=False,
        event_hooks={'request': [authorize_async if async_mode else authorize]},
    )
    options = {'timeout': timeout} if timeout is not None else {}
    return (AsyncOpenAI if async_mode else OpenAI)(api_key=runtime['api_key'], base_url=runtime['base_url'],
                                                  http_client=http, max_retries=0, **options)


def workbench_runtime(requested=None, model=None, base_url=None, api_key=None) -> dict | None:
    policy = workbench_policy()
    if policy is None:
        return None
    from agent.secret_scope import current_secret_scope_home
    from hermes_constants import get_hermes_home
    if _session is None or _session.owner != os.getpid() or not re.fullmatch(r'[A-Za-z0-9_-]{43}', _session.key):
        raise WorkbenchModelUnavailable(_UNAVAILABLE)
    home = get_hermes_home().resolve()
    if home != _session.root:
        stamped = current_secret_scope_home()
        if home.parent != _session.root / 'profiles' or not stamped or Path(stamped).resolve() != home:
            raise WorkbenchModelUnavailable(_DENIED)
    if (requested not in (None, '', 'auto', 'main', 'custom', PROVIDER, 'enterprise')
            or model and model not in policy.models or base_url and base_url.rstrip('/') != policy.url
            or api_key and api_key != _session.key):
        raise WorkbenchModelUnavailable(_DENIED)
    return {'provider': 'custom', 'model': model or policy.model, 'api_mode': 'chat_completions',
            'base_url': policy.url, 'api_key': _session.key, 'source': 'enterprise-session'}
