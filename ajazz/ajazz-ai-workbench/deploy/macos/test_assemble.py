import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


# Accepted launcher/bootstrap bytes, independently bound to the production shell pins.
LAUNCHER = '''#!/bin/sh
set -eu
umask 077
contents=$(CDPATH='' cd -P "$(/usr/bin/dirname "$0")/.." && pwd -P)
resources="$contents/Resources"
profile="$HOME/Library/Application Support/cn.ajazz.workbench.phase1"
# Start a single Electron main directly. Use fixed production settings and no caller credentials or flags.
exec /usr/bin/env -i HOME="$HOME" USER="$(/usr/bin/id -un)" LOGNAME="$(/usr/bin/id -un)" \\
  PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$(/usr/bin/getconf DARWIN_USER_TEMP_DIR)" \\
  AJAZZ_AUTH_MODE=server AJAZZ_AUTH_ORIGIN=https://127.0.0.1:8443 \\
  NODE_EXTRA_CA_CERTS="$resources/trust/loopback-ca.pem" \\
  "$contents/Frameworks/Electron.app/Contents/MacOS/Electron" \\
  "--user-data-dir=$profile/AJAZZ Company Workbench" "$resources"
'''
BOOTSTRAP = '''import { app } from 'electron';
import { mkdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import './trust/setup-ca.mjs';
import { fileURLToPath } from 'node:url';

if (process.env.AJAZZ_AUTH_MODE !== 'server' || process.env.AJAZZ_AUTH_ORIGIN !== 'https://127.0.0.1:8443') {
  throw new Error('请通过公司应用入口启动。');
}
const base = join(homedir(), 'Library', 'Application Support', 'cn.ajazz.workbench.phase1');
for (const [name, path] of Object.entries({ appData: base, userData: join(base, 'AJAZZ Company Workbench'), sessionData: join(base, 'sessionData'), crashDumps: join(base, 'crashDumps') })) {
  mkdirSync(path, { recursive: true, mode: 0o700 });
  app.setPath(name, path);
}
app.setAppLogsPath(join(base, 'logs'));
app.setName('AJAZZ AI 工作台');
void app.whenReady().then(() => app.dock?.setIcon(fileURLToPath(new URL('./frontend/workbench-web/dist/brand/ajazz.png', import.meta.url))));
await import('./desktop/electron-transition/dist/main.js');
'''

# Execute the generated bootstrap with controlled Electron/OS boundaries, without a GUI.
BOOTSTRAP_RUNNER = r'''
const { SourceTextModule, SyntheticModule } = require('node:vm');
const { readFileSync } = require('node:fs');
const { pathToFileURL } = require('node:url');
const events = [];
const app = {
  setPath() {}, setAppLogsPath() {}, setName() {},
  whenReady: () => Promise.resolve(), dock: { setIcon: () => events.push('dock') },
};
const moduleFrom = async (exports) => {
  const mod = new SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
  });
  await mod.link(() => {}); await mod.evaluate(); return mod;
};
(async () => {
  const mod = new SourceTextModule(readFileSync(process.argv[1], 'utf8'), {
    initializeImportMeta: meta => { meta.url = pathToFileURL(process.argv[1]).href; },
    importModuleDynamically: async name => {
      if (name !== './desktop/electron-transition/dist/main.js') throw Error(name);
      events.push('main'); return moduleFrom({});
    },
  });
  await mod.link(async name => {
    if (name === 'electron') return moduleFrom({ app });
    if (name === 'node:fs') return moduleFrom({ mkdirSync() {} });
    if (name === 'node:os') return moduleFrom({ homedir: () => '/fixture-home' });
    if (name === './trust/setup-ca.mjs') { events.push('loopback-ca'); return moduleFrom({}); }
    if (['node:path', 'node:url'].includes(name)) return moduleFrom(require(name));
    throw Error(name);
  });
  try { await mod.evaluate(); console.log(JSON.stringify({ events })); }
  catch (error) { console.log(JSON.stringify({ events, error: error.message })); }
})().catch(error => { console.error(error); process.exitCode = 1; });
'''


class AssembleFixture(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('assemble', Path(__file__).with_name('assemble.py'))
        self.assertTrue(Path(spec.origin).is_file(), 'no release payload staging step')
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.payload, self.resources = root / 'build', root / 'Resources'
        self.resources.mkdir(); (self.payload / 'bin').mkdir(parents=True)
        exe = self.payload / 'bin/hermes'; exe.write_text('fixture'); exe.chmod(0o755)
        manifest = self.payload / 'manifest.json'; manifest.write_text('{}')
        self.pin = hashlib.sha256(manifest.read_bytes()).hexdigest()


class StagePayload(AssembleFixture):
    def test_embeds_offline_entry_and_separate_release_pin(self):
        self.mod.stage_payload(self.payload, self.pin, self.resources)
        self.assertEqual((self.resources / 'agent-payload/bin/hermes').read_text(), 'fixture')
        self.assertEqual(json.loads((self.resources / 'desktop/runtime-pin.json').read_text()), {'sha256': self.pin})

    def test_replaced_manifest_cannot_supply_its_own_release_pin(self):
        (self.payload / 'manifest.json').write_text('{"replaced":true}')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.mod.stage_payload(self.payload, self.pin, self.resources)
        self.assertEqual(list(self.resources.iterdir()), [])

    def test_refuses_link_to_external_interpreter_even_if_manifest_hash_matches(self):
        exe = self.payload / 'bin/hermes'; exe.unlink(); exe.symlink_to('/bin/sh')
        with self.assertRaises(ValueError):
            self.mod.stage_payload(self.payload, self.pin, self.resources)

    def test_employee_asset_manifest_keeps_files_not_build_machine_paths(self):
        root = self.resources / 'hermes'; root.mkdir()
        (root / 'chunk.js').write_text('/* asset */')
        index = root / 'renderer-manifest.json'
        key = '../../Users/developer/sources/dependency.ts'
        index.write_text(json.dumps({key: {'src': key, 'file': 'chunk.js'}, 'index.html': {'file':'chunk.js', 'imports':[key]}}))
        self.mod.public_asset_index(root)
        self.assertEqual(json.loads(index.read_text())['index.html']['file'], 'chunk.js')
        self.assertNotIn('Users/developer', index.read_text())

class AuthOriginPackaging(AssembleFixture):
    def stage_shell(self, origin=None):
        self.assertTrue(callable(getattr(self.mod, 'stage_shell', None)), 'missing build-time shell configuration')
        shell, contents = Path(self.temp.name) / 'accepted', Path(self.temp.name) / 'candidate/Contents'
        fixtures = {'MacOS/AJAZZ': LAUNCHER, 'Resources/bootstrap.mjs': BOOTSTRAP}
        pins = {}
        for rel, pin in self.mod.SHELL.items():
            source = shell / rel
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(fixtures.get(rel, 'public fixture'))
            source.chmod(0o755 if rel == 'MacOS/AJAZZ' else 0o644)
            pins[rel] = hashlib.sha256(source.read_bytes()).hexdigest()
            if rel in fixtures:
                self.assertEqual(pins[rel], pin, 'fixture must match the accepted shell')
        self.mod.SHELL = pins
        if origin is None:
            self.mod.stage_shell(shell, contents)
        else:
            self.mod.stage_shell(shell, contents, origin)
        self.assertEqual((shell / 'MacOS/AJAZZ').read_text(), LAUNCHER)
        self.assertEqual((shell / 'Resources/bootstrap.mjs').read_text(), BOOTSTRAP)
        return contents

    def test_accepts_only_bare_https_origins(self):
        validate = getattr(self.mod, 'validate_auth_origin', None)
        self.assertTrue(callable(validate), 'missing strict auth-origin validation')
        for origin in ('https://workbench.example.com', 'https://api.example.com:9443',
                       'https://127.0.0.1:8443', 'https://localhost:8443',
                       'https://[::1]:8443', 'https://[2001:db8::1]'):
            with self.subTest(origin=origin):
                self.assertEqual(validate(origin), origin)

    def test_rejects_url_components_ambiguous_hosts_and_shell_injection(self):
        validate = getattr(self.mod, 'validate_auth_origin', None)
        self.assertTrue(callable(validate), 'missing strict auth-origin validation')
        invalid = (
            '', 'http://api.example.com', '//api.example.com', 'https://',
            'https://api.example.com/', 'https://api.example.com/api',
            'https://api.example.com?', 'https://api.example.com?token=secret',
            'https://api.example.com#', 'https://api.example.com#fragment',
            'https://user:password@api.example.com', 'https://@api.example.com',
            'https://api.example.com:', 'https://api.example.com:0',
            'https://api.example.com:65536', 'https://api.example.com:port',
            ' https://api.example.com', 'https://api.example.com\n',
            'https://api.\texample.com', r'https://api.example.com\\@evil.example.com',
            'https://api.example.com;touch injected', 'https://$(touch injected)',
            'https://`touch injected`', "https://api.example.com'", 'https://api.example.com\"',
            'https://%61pi.example.com', 'https://api..example.com',
            'https://-api.example.com', 'https://api-.example.com',
            'https://a_b.example.com', 'https://例子.example.com',
            'https://127.1', 'https://2130706433', 'https://999.0.0.1',
            'https://[::1', 'https://[not-ipv6]', 'https://[fe80::1%25en0]',
        )
        for origin in invalid:
            with self.subTest(origin=origin):
                with self.assertRaisesRegex(ValueError, 'HTTPS origin'):
                    validate(origin)

    def run_launcher(self, contents):
        root = Path(self.temp.name)
        env_output, argv_output = root / 'env.txt', root / 'argv.txt'
        electron = contents / 'Frameworks/Electron.app/Contents/MacOS/Electron'
        electron.parent.mkdir(parents=True)
        electron.write_text('#!/bin/sh\n/usr/bin/env > ' + shlex.quote(str(env_output)) +
                            '\n/usr/bin/printf \'%s\\n\' "$@" > ' + shlex.quote(str(argv_output)) + '\n')
        electron.chmod(0o755)
        hostile = {
            **os.environ, 'HOME': str(root / 'home with spaces'),
            'AJAZZ_AUTH_MODE': 'mock', 'AJAZZ_AUTH_ORIGIN': 'https://attacker.invalid',
            'AJAZZ_MOCK_AUTH_ORIGIN': 'http://127.0.0.1:9999',
            'NODE_EXTRA_CA_CERTS': '/untrusted.pem', 'NODE_TLS_REJECT_UNAUTHORIZED': '0',
            'NODE_OPTIONS': '--require=/untrusted.js', 'ELECTRON_RUN_AS_NODE': '1',
            'HTTPS_PROXY': 'http://proxy.invalid', 'MAGPIE_API_KEY': 'synthetic-secret',
        }
        subprocess.run([contents / 'MacOS/AJAZZ', '--ignore-certificate-errors', '--inspect'],
                       env=hostile, check=True, capture_output=True, text=True)
        env = dict(line.split('=', 1) for line in env_output.read_text().splitlines())
        self.assertEqual(env['AJAZZ_AUTH_MODE'], 'server')
        for name in ('AJAZZ_MOCK_AUTH_ORIGIN', 'NODE_TLS_REJECT_UNAUTHORIZED', 'NODE_OPTIONS',
                     'ELECTRON_RUN_AS_NODE', 'HTTPS_PROXY', 'MAGPIE_API_KEY'):
            self.assertNotIn(name, env)
        self.assertEqual(argv_output.read_text().splitlines(), [
            f'--user-data-dir={root}/home with spaces/Library/Application Support/cn.ajazz.workbench.phase1/AJAZZ Company Workbench',
            str(contents.resolve() / 'Resources'),
        ])
        return env

    def run_bootstrap(self, contents, origin, mode='server'):
        result = subprocess.run(['node', '--no-warnings', '--experimental-vm-modules', '-e',
                                 BOOTSTRAP_RUNNER, str(contents / 'Resources/bootstrap.mjs')],
                                env={**os.environ, 'AJAZZ_AUTH_MODE': mode, 'AJAZZ_AUTH_ORIGIN': origin},
                                check=True, capture_output=True, text=True)
        return json.loads(result.stdout)

    def test_default_keeps_pinned_launcher_bootstrap_and_loopback_ca(self):
        contents = self.stage_shell()
        self.assertEqual((contents / 'MacOS/AJAZZ').read_text(), LAUNCHER)
        self.assertEqual((contents / 'Resources/bootstrap.mjs').read_text(), BOOTSTRAP)
        env = self.run_launcher(contents)
        self.assertEqual(env['AJAZZ_AUTH_ORIGIN'], 'https://127.0.0.1:8443')
        self.assertEqual(env['NODE_EXTRA_CA_CERTS'], str(contents.resolve() / 'Resources/trust/loopback-ca.pem'))
        result = self.run_bootstrap(contents, 'https://127.0.0.1:8443')
        self.assertNotIn('error', result)
        self.assertCountEqual(result['events'], ['loopback-ca', 'dock', 'main'])

    def test_remote_launcher_fixes_origin_cleans_env_and_uses_system_trust(self):
        contents = self.stage_shell('https://api.example.com:9443')
        env = self.run_launcher(contents)
        self.assertEqual(env['AJAZZ_AUTH_ORIGIN'], 'https://api.example.com:9443')
        self.assertNotIn('NODE_EXTRA_CA_CERTS', env)
        result = self.run_bootstrap(contents, 'https://api.example.com:9443')
        self.assertNotIn('error', result)
        self.assertCountEqual(result['events'], ['dock', 'main'])

    def test_remote_bootstrap_refuses_alternate_origin_or_mock_mode(self):
        contents = self.stage_shell('https://api.example.com')
        for origin, mode in (('https://attacker.invalid', 'server'),
                             ('https://127.0.0.1:8443', 'server'),
                             ('https://api.example.com', 'mock')):
            with self.subTest(origin=origin, mode=mode):
                result = self.run_bootstrap(contents, origin, mode)
                self.assertIn('error', result)
                self.assertEqual(result['events'], [])

    def test_shell_staging_rejects_invalid_origin_before_creating_candidate(self):
        self.assertTrue(callable(getattr(self.mod, 'stage_shell', None)), 'missing build-time shell configuration')
        contents = Path(self.temp.name) / 'invalid/Contents'
        with self.assertRaisesRegex(ValueError, 'HTTPS origin'):
            self.mod.stage_shell(Path(self.temp.name) / 'missing', contents, 'https://api.example.com/path')
        self.assertFalse(contents.exists())

    def test_shell_staging_still_rejects_modified_pinned_launcher(self):
        contents = self.stage_shell('https://api.example.com')
        shell = Path(self.temp.name) / 'accepted'
        (shell / 'MacOS/AJAZZ').write_text(LAUNCHER + '# tampered\n')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.mod.stage_shell(shell, contents.parent / 'tampered/Contents', 'https://api.example.com')

    def test_cli_rejects_invalid_origin_before_reading_build_inputs(self):
        output = Path(self.temp.name) / 'not-created'
        result = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).with_name('assemble.py')),
                                 '--shell-contents', '/missing', '--electron-zip', '/missing',
                                 '--payload', '/missing', '--payload-sha256', '0' * 64,
                                 '--output-parent', str(output), '--auth-origin', 'https://api.example.com/path'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('HTTPS origin', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
