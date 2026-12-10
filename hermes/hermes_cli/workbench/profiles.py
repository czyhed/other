"""Public employee configuration shared at login and before a new bot becomes visible to the gateway."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

from hermes_cli.config import atomic_config_replace, require_readable_config_before_write
from hermes_cli.config_defaults import DEFAULT_CONFIG
from hermes_cli.observability.shared_metrics_consent import consent_state, set_answer
from hermes_cli.tools_config import _configurable_keys, _get_plugin_toolset_keys
from hermes_constants import get_default_hermes_root
from toolsets import CLIENT_SURFACE_TOOLSETS


# The launcher sets these public workspace defaults. Never use its .env, auth store,
# identity, model stanza or an arbitrary plugin configuration as a bot template.
_TEMPLATE_FIELDS = {
    'terminal': ('cwd',), 'skills': ('external_dirs', 'inline_shell'),
}

BASE_TOOLSETS = ('file', 'skills', 'memory')
EMPLOYEE_TOOLSETS = (*BASE_TOOLSETS, 'search')


def tool_preferences(*, employee: bool) -> dict:
    """One allowlist for login and bot creation; never copy a legacy bot's web credentials."""
    prefs = {
        'platform_toolsets': {'cli': [*(EMPLOYEE_TOOLSETS if employee else BASE_TOOLSETS), 'no_mcp']},
        'known_builtin_toolsets': {'cli': sorted(_configurable_keys())},
        'known_plugin_toolsets': {'cli': sorted(_get_plugin_toolset_keys())},
        'agent': {'coding_context': 'off', 'disabled_toolsets': sorted(CLIENT_SURFACE_TOOLSETS | {'onboarding'})},
    }
    if employee:
        prefs['web'] = {'search_backend': 'exa', 'provider_tier': {'exa': 'free'},
                        'keyless_fallback': False, 'keyless_rescue': False, 'cache_enabled': False}
        prefs['agent']['disabled_toolsets'] += ['terminal', 'code_execution']
        public_search_hint = (
            '需要查实时公开信息（例如天气）时，使用 web_search，只向外部 Exa 提交必要的公开关键词。'
            '不要发送内部文档、员工或客户标识、凭据或聊天原文；无法脱敏时不要搜索。'
            '用提问者的语言回答，引用来源链接，注明来源给出的时间；没有可靠的实时结果时明确说明，不要猜测。')
        prefs['platform_hints'] = {surface: public_search_hint for surface in ('desktop', 'bot_room')}
    return prefs


def _apply_policy(config, url, default, models, *, host, selected=None):
    # Managed workspaces default to no metrics and keep any explicit sharing preference.
    if not consent_state(config)['decided']:
        set_answer(config, enabled=False, send=False)
    previous = config.get('model')
    if selected is None and isinstance(previous, dict) and previous.get('provider') == 'custom:enterprise':
        selected = previous.get('default')
    model = selected if selected in models else default
    config['model'] = {'provider': 'custom:enterprise', 'default': model, 'base_url': url,
                       'api_mode': 'chat_completions'}
    config['providers'] = {'enterprise': {'api': url, 'transport': 'chat_completions',
        'discover_models': False,
        'default_model': default, 'models': {m: {} for m in models}}}
    gateway = config.setdefault('gateway', {})
    gateway.pop('standalone', None)
    gateway.pop('managed_workers', None)  # A separate turn worker does not own this login's grant.
    if host:
        gateway['multiplex_profiles'] = True
    else:
        gateway.pop('multiplex_profiles', None)
    if sys.platform == 'win32':
        config.setdefault('local_runtime', {})['enabled'] = False
    config.pop('custom_providers', None)
    config.pop('fallback_model', None)
    config['fallback_providers'] = []
    config['auxiliary'] = {k: {'provider': 'main'} for k, v in DEFAULT_CONFIG['auxiliary'].items() if isinstance(v, dict)}
    return config


def set_model_policy(home: Path, policy: dict, *, host: bool = False) -> None:
    path = home / 'config.yaml'
    config = require_readable_config_before_write(path)
    atomic_config_replace(path, _apply_policy(config, policy['url'], policy['model'], policy['models'], host=host))


def create_settings(request, policy):
    """Use a fresh identity even for the Desktop's implicit 'clone default + share accounts'."""
    if request.provider and request.provider != 'custom:enterprise' or request.model and request.model not in policy.models:
        raise ValueError('请选择企业授权的模型。')
    template = require_readable_config_before_write(get_default_hermes_root() / 'config.yaml')
    seed = {section: {k: template[section][k] for k in keys if k in template[section]}
            for section, keys in _TEMPLATE_FIELDS.items() if isinstance(template.get(section), dict)}
    seed.update(tool_preferences(employee=True))
    seed.setdefault('skills', {})['inline_shell'] = False
    _apply_policy(seed, policy.url, policy.model, policy.models, host=False, selected=request.model)
    return replace(request, clone_from=None, clone_config=False, clone_all=False, clone_channels=False,
                   sync_imports=False, mirror_credentials=False, share_auth=False, provider='', model=''), seed
