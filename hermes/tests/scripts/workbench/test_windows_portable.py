import hashlib
import json
import runpy
import subprocess
import sys
import zipfile

import pytest

from scripts.bundles.payload import verify_employee_windows_tools
from scripts.workbench import windows_portable


@pytest.fixture
def packaged(tmp_path):
    app, payload = tmp_path / 'packaged app', tmp_path / 'agent-payload'
    runtime = dict(storePython='tools/python-x64/python.exe', toolsDir='tools', repoDir='hermes-agent',
                   sitePackages='venv/Lib/site-packages', commands={'hermes': 'bin/hermes.exe'})
    engines = {f'llamacpp-{backend}' for backend in ('cpu', 'cuda', 'hip', 'vulkan')}
    packages = {'venv': {'extras': ['web']}, 'python': {'entry': 'python-x64'}}
    pe = b'MZ' + bytes(58) + (64).to_bytes(4, 'little') + b'PE\0\0\x64\x86'
    stamp = json.dumps({'payload': 'bundled', 'runtime': runtime}).encode()
    desktop = {'AJAZZWorkbench.exe': pe, 'resources/install-stamp.json': stamp, 'vulkan-1.dll': b'Electron'}
    for name in ['app.asar', 'enterprise/config.json', 'enterprise/validation_profile.py', 'enterprise/owned_gateway.py']:
        desktop['resources/' + name] = b'desktop'
    agent = {'manifest.json': json.dumps({'target': 'win32-x64', 'runtime': runtime}).encode(),
             'hermes-agent/install-stamp.json': stamp, runtime['storePython']: pe, 'bin/hermes.exe': pe,
             'venv/Lib/site-packages/hermes-agent.pth': b'../../../hermes-agent\n',
             'enabled-features.json': b'{"schema":1,"extras":["web"]}', 'hermes-agent/pm/lock.json': b'catalog'}
    for name in engines:
        entry = name + '-12144-win32-x64'
        packages[name] = dict(entry=entry, version='12144', target='win32-x64')
        agent[f'tools/{entry}/llama-server.exe'] = pe
    agent['tools/facts.json'] = json.dumps({'schema': 1, 'packages': packages}).encode()
    for root, content in [(app, desktop), (payload, agent)]:
        for key, data in content.items():
            path = root / key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
    return app, payload, desktop, agent


@pytest.mark.platforms('windows', 'macos', 'linux')
def test_split_release_inventory_and_relocated_embedded_package(tmp_path, packaged):
    app, payload, desktop, agent = packaged
    desktop_list = [{'relative': k.replace('/', '\\'), 'sha256': hashlib.sha256(v).hexdigest()} for k, v in desktop.items()]
    agent_list = {k: hashlib.sha256(v).hexdigest() for k, v in agent.items()}
    inventories = [tmp_path / name for name in ('desktop-inputs.json', 'runtime-inputs.json')]
    for path, data in zip(inventories, [desktop_list, agent_list]):
        path.write_text(json.dumps(data), encoding='utf-8')
    archive = tmp_path / 'first.zip'
    command = [sys.executable, '-I', windows_portable.__file__, '--app', str(app), '--payload', str(payload),
               '--desktop-inventory', str(inventories[0]), '--payload-inventory', str(inventories[1]), '--out', str(archive)]
    subprocess.run(command, cwd=tmp_path, check=True, timeout=30)
    moved = tmp_path / 'moved employee app'
    prefix = 'resources/agent-payload/'
    with zipfile.ZipFile(archive) as source:
        retained = {prefix + k: v for k, v in agent.items() if not k.startswith('tools/llamacpp-')}
        result = {i.filename: source.read(i) for i in source.infolist() if not i.is_dir()}
        new = json.loads(result.pop(prefix + 'tools/facts.json'))
        original = json.loads(retained.pop(prefix + 'tools/facts.json'))
        assert new['packages'] == {k: v for k, v in original['packages'].items() if not k.startswith('llamacpp-')}
        assert result == desktop | retained
        source.extractall(moved)
    verify_employee_windows_tools(moved / prefix)
    second = tmp_path / 'second.zip'
    windows_portable.package(moved, moved / prefix, second)
    assert second.read_bytes() == archive.read_bytes()
    archive.unlink()
    (app / 'resources/app.asar').write_bytes(b'changed after inventory')
    failed = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False, timeout=30)
    assert failed.returncode and b'Inventory mismatch: resources/app.asar' in failed.stderr
    assert not archive.exists()


@pytest.mark.platforms('windows', 'macos', 'linux')
def test_slim_repack_preserves_runtime_and_hidden_files_and_applies_pinned_delta(tmp_path, packaged):
    app, payload, _, _ = packaged
    prefix = 'resources/agent-payload/'
    for root, name in [(payload, 'uv-cache/archive-v0/copy'), (payload, 'uv-cache-extra/data'),
                       (payload, 'pm-runtime/pm-runtime.json'), (payload, 'tools/uv-pin/uv.exe'),
                       (app, 'resources/app.asar.unpacked/dist/.hermes-product')]:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'keep unless in cache')
    base, out = tmp_path / 'original.zip', tmp_path / 'new.zip'
    windows_portable.package(app, payload, base)
    replacement = tmp_path / 'verified.txt'
    replacement.write_bytes(b'verified overlay')
    def sha(data):
        return hashlib.sha256(data).hexdigest()

    changes = {'Readme.txt': {'old': None, 'new': sha(replacement.read_bytes()), 'source': str(replacement)},
               'resources/enterprise/owned_gateway.py': {'old': sha(b'desktop'), 'new': sha(replacement.read_bytes()),
                                                       'source': str(replacement)},
               prefix + 'uv-cache-extra/data': {'old': sha(b'keep unless in cache'), 'new': None}}
    spec = tmp_path / 'delta.json'
    spec.write_text(json.dumps({'baseSha256': sha(base.read_bytes()), 'members': changes}), encoding='utf-8')
    command = [sys.executable, '-I', windows_portable.__file__, '--base-zip', str(base),
               '--overlay', str(spec), '--out', str(out)]
    subprocess.run(command, cwd=tmp_path, check=True, timeout=30)
    with zipfile.ZipFile(base) as original, zipfile.ZipFile(out) as slim:
        expected = {i.filename: original.read(i) for i in original.infolist()
                    if not i.filename.startswith(prefix + 'uv-cache/') and i.filename not in changes}
        expected.update({n: replacement.read_bytes() for n, row in changes.items() if row['new']})
        assert {i.filename: slim.read(i) for i in slim.infolist()} == expected
        assert slim.getinfo('resources/app.asar.unpacked/dist/.hermes-product').external_attr & 2
    saved = out.read_bytes()
    assert subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=30).returncode
    assert out.read_bytes() == saved
    out.unlink()
    replacement.write_bytes(b'unreviewed drift')
    failed = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=30)
    assert failed.returncode and b'SHA-256 mismatch' in failed.stderr
    assert not out.exists()


@pytest.mark.parametrize('mode', ['package', 'repack'])
def test_employee_portable_release_rejects_zip_at_size_limit(tmp_path, packaged, monkeypatch, mode):
    app, payload, _, _ = packaged
    baseline = tmp_path / 'original.zip'
    windows_portable.package(app, payload, baseline)
    overlay = tmp_path / 'delta.json'
    overlay.write_text(json.dumps({
        'baseSha256': hashlib.sha256(baseline.read_bytes()).hexdigest(),
        'members': {},
    }), encoding='utf-8')
    build = windows_portable.package if mode == 'package' else windows_portable.repack
    inputs = (app, payload) if mode == 'package' else (baseline, overlay)
    candidate = tmp_path / 'candidate.zip'
    build(*inputs, candidate)
    size = candidate.stat().st_size

    monkeypatch.setattr(windows_portable, 'MAX_BYTES', size + 1, raising=False)
    allowed = tmp_path / 'under-limit.zip'
    build(*inputs, allowed)
    assert allowed.read_bytes() == candidate.read_bytes()

    monkeypatch.setattr(windows_portable, 'MAX_BYTES', size, raising=False)
    rejected = tmp_path / 'at-limit.zip'
    with pytest.raises(ValueError, match='exceeds budget'):
        build(*inputs, rejected)
    assert not rejected.exists()


def test_upstream_dependency_copy_omits_only_engine_entries(tmp_path, packaged):
    from pathlib import Path

    script = Path(windows_portable.__file__).resolve().parents[2] / 'enterprise-workbench/prepare-windows-payload.py'
    prepare = runpy.run_path(str(script))
    _, _, _, agent = packaged
    archive = tmp_path / 'prepared.msix'
    agent['tools/node-1%2B2-win32-x64/node.exe'] = b'node'
    with zipfile.ZipFile(archive, 'w') as package:
        for name, data in agent.items():
            package.writestr(prepare['PREFIX'] + name, data)
    out = tmp_path / 'prepared'
    with zipfile.ZipFile(archive) as package:
        prepare['copy_dependencies'](package, out, {'hermes': 'bin/hermes.exe'})
    verify_employee_windows_tools(out)
    assert (out / 'tools/node-1+2-win32-x64/node.exe').read_bytes() == b'node'
    assert (out / 'enabled-features.json').read_bytes() == agent['enabled-features.json']
    assert (out / 'bin/hermes.exe').read_bytes() == agent['bin/hermes.exe']


def test_employee_prepared_payload_rejects_old_facts_and_orphan_engine_dirs(packaged):
    _, payload, _, _ = packaged
    with pytest.raises(ValueError, match='Rebuild the employee payload'):
        verify_employee_windows_tools(payload)
    (payload / 'tools/facts.json').write_text('{"packages":{}}', encoding='utf-8')
    with pytest.raises(ValueError, match='llamacpp-hip'):
        verify_employee_windows_tools(payload)


@pytest.mark.platforms('windows', arch='x64')
def test_employee_windows_profile_disables_previous_local_runtime(tmp_path):
    from hermes_cli.config import atomic_config_write, require_readable_config_before_write
    from scripts.workbench.validation_profile import set_model_policy

    path = tmp_path / 'config.yaml'
    atomic_config_write(path, {'local_runtime': {'enabled': True, 'port': 2345}})
    set_model_policy(tmp_path, {'model': 'staff', 'models': ['staff'], 'url': 'https://example.invalid/model/v1'})
    config = require_readable_config_before_write(path)
    assert config['local_runtime'] == {'enabled': False, 'port': 2345}
    assert config['model']['provider'] == 'custom:enterprise'
