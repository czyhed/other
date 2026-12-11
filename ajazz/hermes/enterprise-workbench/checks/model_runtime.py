"""Local-only employee model smoke test with a private login pipe and a loopback service."""
import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

REPO = Path(__file__).resolve().parents[2]
KEY = 'k' * 43  # synthetic fixture, never a provider credential


class Service(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        valid = (self.path == '/model/v1/chat/completions' and body['model'] == 'second'
                 and self.headers.get('Authorization') == 'Bearer ' + KEY)
        self.server.requests.append(valid)
        self.send_response(200 if valid else 403)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"choices":[{"message":{"role":"assistant","content":"enterprise-ok"},"finish_reason":"stop"}]}')

    def log_message(self, *args):
        pass


def check_session(online):
    sys.path.insert(0, str(REPO))
    from hermes_cli import main  # same private handoff as gateway entry
    from agent.runtime_scope import bind_profile_scope
    from agent.auxiliary_client import get_text_auxiliary_client
    from hermes_cli.inventory import ConfigContext, build_model_options_payload
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from hermes_cli.runtime_readiness import check_runtime_readiness

    root = Path(os.environ['HERMES_HOME'])
    home = root / 'profiles' / 'employee'
    with bind_profile_scope(home):
        assert 'WORKBENCH_INFERENCE_KEY' not in os.environ
        if not online:
            try:
                resolve_runtime_provider()
            except ValueError as exc:
                assert '企业模型' in str(exc)
                return
            raise AssertionError('unconfigured backend selected a model')
        ready = check_runtime_readiness(strict_profile_scope=True)
        assert ready['ok'] and ready['model'] == 'second' and KEY not in json.dumps(ready)
        ctx = ConfigContext('custom:enterprise', 'second', '', {}, [])
        options = build_model_options_payload(ctx, include_unconfigured=True)
        assert [(p['slug'], p['models']) for p in options['providers']] == [('custom:enterprise', ['primary', 'second'])]
        runtime = resolve_runtime_provider(requested='custom:enterprise', target_model='second')
        assert runtime['api_key'] == KEY
        for override in ({'explicit_base_url': 'https://other.invalid'}, {'target_model': 'other'}, {'requested': 'anthropic'}):
            try:
                resolve_runtime_provider(**override)
            except ValueError:
                continue
            raise AssertionError('accepted non-enterprise model selection')
        client, _ = get_text_auxiliary_client('title_generation')
        with client:
            response = client.chat.completions.create(model='second', messages=[{'role': 'user', 'content': 'fixture'}])
            from openai import APIConnectionError
            try:
                client.chat.completions.create(model='ungranted', messages=[{'role': 'user', 'content': 'fixture'}])
            except APIConnectionError as exc:
                assert isinstance(exc.__cause__, ValueError)
            else:
                raise AssertionError('ungranted model reached the inference service')
        assert response.choices[0].message.content == 'enterprise-ok'


def main():
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1', 0), Service) as service:
        service.requests = []
        thread = Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            root = Path(tmp) / 'workspace'
            home = root / 'profiles' / 'employee'
            home.mkdir(parents=True)
            (home / 'config.yaml').write_text('model:\n  default: second\n  provider: custom:enterprise\n', encoding='utf-8')
            policy = {'url': f'http://127.0.0.1:{service.server_port}/model/v1', 'model': 'primary', 'models': ['primary', 'second']}
            env = {**os.environ, 'HOME': tmp, 'USERPROFILE': tmp, 'HERMES_HOME': str(root),
                   'WORKBENCH_MODEL_POLICY': json.dumps(policy), 'WORKBENCH_GRANT_STDIN': '1'}
            for mode, grant in [('online', KEY), ('offline', 'unavailable')]:
                subprocess.run([sys.executable, __file__, mode], input=grant.encode('ascii') + b'\n',
                               env=env, cwd=REPO, timeout=60, check=True)
            assert service.requests == [True]
            assert not any(KEY.encode() in p.read_bytes() for p in root.rglob('*') if p.is_file())
        finally:
            service.shutdown()
            thread.join(timeout=5)
    print('PASS: private employee grant, scoped readiness, model selection and loopback inference')


if __name__ == '__main__':
    if len(sys.argv) == 1:
        main()
    else:
        check_session(sys.argv[1] == 'online')
