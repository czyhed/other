"""Exercise an employee payload's first use without external downloads."""
import hashlib
import json
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

import pm
from pm import paths
from pm.features import read_features
from pm.packages import Venv
from pm.store import current_target


def digest(value):
    return hashlib.sha256(value).hexdigest()


@pytest.fixture
def portable(tmp_path, monkeypatch):
    root = tmp_path / 'resources/agent-payload'
    project = root / 'hermes-agent'
    tools = root / 'tools'
    parts = tmp_path / 'portable-components'
    site = root / 'venv/Lib/site-packages'
    for directory in (project, tools, parts / 'receipts', site):
        directory.mkdir(parents=True)
    python = tools / 'python/python.exe'
    python.parent.mkdir()
    python.touch()
    # The fixture package materializer is local stdlib-only code. A real subprocess
    # exercises the argv, import isolation and environment of the first-use boundary.
    helper = parts / 'restore.py'
    helper.write_text('''import os, sys
from pathlib import Path
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert not any(k in os.environ for k in ('WORKBENCH_INFERENCE_KEY','HERMES_HOME','HTTP_PROXY'))
assert sys.stdin.read() == ''
base = Path(__file__).parent
payload = base.parent / 'resources/agent-payload'
action, component = sys.argv[1:]
assert action == 'install'
if component == 'python-extras':
    (payload / 'venv/Lib/site-packages/portable_sample.py').write_text('answer = 17')
    (payload / 'venv/Lib/site-packages/faster_whisper.py').touch()
else:
    binary = payload / 'tools' / (base / 'binary').read_text()
    binary.parent.mkdir(parents=True)
    binary.touch(mode=0o755)
(base / 'receipts' / (component + '.sha256')).write_bytes(b'a'*64+b'\\n')
''')
    from pm.registry import get_package
    from pm.lock import Lockfile
    lock = Lockfile(paths.lockfile_path())
    target = current_target()
    entry = 'ffmpeg-release'
    binary = get_package('ffmpeg').binary(tools / entry, target).relative_to(tools)
    (parts / 'binary').write_text(str(binary))
    original = {'schema': 1, 'packages': {'ffmpeg': {'entry': entry, 'target': target, 'version': lock.version('ffmpeg'),
        'artifacts': [row['sha256'] for row in lock.artifacts('ffmpeg', target)], 'digest': 'b'*64,
        'env': {'PATH': ['{{store}}/' + binary.parent.as_posix()]}}, 'venv': {'extras': ['portable-sample'], 'stamp': 'full'}}}
    original['packages']['python'] = {'digest': '0'*64}
    source = parts / 'rc1-facts.json'
    source.write_text(json.dumps(original))
    (tools / 'facts.json').write_text(json.dumps({'schema': 1, 'packages': {'venv': {'extras': [], 'stamp': 'lite'}}}))
    (root / 'enabled-features.json').write_text('{"schema":1,"extras":[]}')
    (root / 'manifest.json').write_text(json.dumps({'edition': 'employee-lite', 'target':'win32-x64',
        'fullPythonTreeDigest': 'c'*64, 'componentCatalogSha256': 'a'*64, 'componentRestoreSha256': digest(helper.read_bytes()),
        'componentFactsSha256': digest(source.read_bytes()), 'repo': project.name, 'venv':'venv','store':'tools',
        'runtime': {'storePython':'tools/python/python.exe','sitePackages':'venv/Lib/site-packages'}}))
    monkeypatch.setattr(paths, 'repo_root', lambda: project)
    monkeypatch.delenv('HERMES_RUNTIME_DIR', raising=False)
    monkeypatch.setenv('WORKBENCH_INFERENCE_KEY', 'fixture-only')
    monkeypatch.setenv('HTTP_PROXY', 'http://unused.invalid')
    monkeypatch.delenv('HERMES_DISABLE_LAZY_INSTALLS', raising=False)
    monkeypatch.syspath_prepend(str(site))
    real_run = subprocess.run
    def host_python(argv, **kwargs):
        assert Path(argv[0]) == python
        return real_run([sys.executable, *argv[1:]], **kwargs)
    monkeypatch.setattr(subprocess, 'run', host_python)
    return parts, site


def test_missing_extra_is_restored_on_first_use_not_probe(portable, monkeypatch):
    parts, site = portable
    assert not pm.available('portable-sample') and read_features() == []
    monkeypatch.setenv('HERMES_DISABLE_LAZY_INSTALLS', '1')
    with pytest.raises(pm.InstallError):
        pm.ensure_import('portable-sample')
    assert not (site / 'portable_sample.py').exists()
    monkeypatch.delenv('HERMES_DISABLE_LAZY_INSTALLS')
    pm.ensure_import('portable-sample')
    assert pm.available('portable-sample') and read_features() == ['portable-sample']
    assert pm.enabled_extras() == ['portable-sample']
    (parts / 'restore.py').unlink()
    pm.ensure_import('portable-sample')  # a warm call never launches the installer


def test_native_first_use_exposes_only_verified_pinned_facts(portable):
    parts, _ = portable
    assert pm.installed_package('ffmpeg') is None
    command = pm.ensure('ffmpeg', base_env={'PATH': ''})
    binary = pm.installed_package('ffmpeg').binary
    assert binary.is_file() and str(binary.parent) in command.env['PATH']
    (parts / 'receipts/ffmpeg.sha256').write_text('different release')
    assert pm.installed_package('ffmpeg') is None


def test_desktop_local_recording_restores_missing_backend_without_cloud_fallback(portable, monkeypatch, tmp_path):
    from pm import extras
    from tools import transcription_tools as voice

    parts, _ = portable
    # Only the inference backend is synthetic; exercise the employee action and
    # its actual PM selection, receipt, subprocess isolation and anchor recheck.
    baseline = parts / 'rc1-facts.json'
    data = json.loads(baseline.read_bytes())
    data['packages']['venv']['extras'] = ['stt-whisper']
    baseline.write_text(json.dumps(data))
    manifest_path = paths.repo_root().parent / 'manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    manifest['componentFactsSha256'] = digest(baseline.read_bytes())
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setitem(extras.ANCHORS, 'stt-whisper', 'portable_sample')
    monkeypatch.setattr(voice, '_HAS_FASTER_WHISPER', False)
    monkeypatch.setattr(voice, '_has_local_command', lambda: False)
    monkeypatch.setattr(voice, '_CLOUD_PROVIDER_SPECS', {'unrelated': (None, lambda: True, '', '')})
    monkeypatch.setattr(voice, '_load_stt_config', lambda: {'enabled': True, 'provider': 'local'})
    class Model:
        def transcribe(self, *args, **kwargs):
            assert pm.available('stt-whisper')
            return [SimpleNamespace(text='local result')], SimpleNamespace(language='en', duration=1)
    monkeypatch.setattr(voice, '_get_or_load_local_model', lambda *args: Model())
    wav = tmp_path / 'clip.wav'
    wav.write_bytes(b'RIFFaudio')
    assert voice._get_provider({'provider': 'local'}) == 'none'
    result = voice.transcribe_audio(str(wav), source='voice_mode')
    assert result.get('transcript') == 'local result', result


def test_lite_missing_whisper_weights_do_not_request_hub_credentials(portable, monkeypatch):
    from tools import transcription_local as local
    def uncached(*args, local_files_only, **kwargs):
        if not local_files_only:
            pytest.fail('a first-use restore must not fetch an unpinned model using ambient Hub credentials')
        raise OSError('not in the local cache')
    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=uncached))
    def cached(model, *, local_files_only, use_auth_token):
        assert local_files_only and use_auth_token is False
        raise OSError('not cached')
    monkeypatch.setitem(sys.modules, 'faster_whisper.utils', SimpleNamespace(download_model=cached))
    monkeypatch.setattr(local, '_hub_cache_miss_error', lambda: OSError)
    with pytest.raises(RuntimeError, match='administrator'):
        local._create_whisper_model('base', device='cpu', compute_type='int8')


def test_lite_incomplete_model_never_enters_sdk_tokenizer_download(portable, monkeypatch, tmp_path):
    from tools import transcription_local as local

    model_dir = tmp_path / 'model'
    model_dir.mkdir()
    (model_dir / 'model.bin').touch()
    def whisper(model, **kwargs):
        assert Path(model, 'tokenizer.json').is_file(), 'the SDK would try from_pretrained() here'
        return 'ready'
    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=whisper))
    with pytest.raises(RuntimeError, match='administrator'):
        local._create_whisper_model(str(model_dir), device='cpu', compute_type='int8')
    (model_dir / 'tokenizer.json').touch()
    assert local._create_whisper_model(str(model_dir), device='cpu', compute_type='int8') == 'ready'


def test_restored_python_fact_uses_this_editions_interpreter_tree_digest(portable):
    from pm.install import _facts

    parts, _ = portable
    assert _facts().get('python') is None
    (parts / 'receipts/python-full.sha256').write_bytes(b'a'*64+b'\n')
    assert _facts().get('python')['digest'] == 'c'*64


@pytest.mark.parametrize('row_target, expected', [('win32-x64', True), ('win32-arm64', False)])
def test_emulated_x64_payload_resolves_only_its_pinned_bws_artifact(portable, monkeypatch, row_target, expected):
    from hermes_platform.host import facts as host_facts
    from pm import store
    from pm.lock import Lockfile

    parts, _ = portable
    lock = Lockfile(paths.lockfile_path())
    original = parts / 'rc1-facts.json'
    data = json.loads(original.read_bytes())
    data['packages']['bws'] = {'entry': 'bws-win32-x64', 'version': lock.version('bws'), 'target': 'win32-x64',
                               'artifacts': [a['sha256'] for a in lock.artifacts('bws', row_target)], 'env': {}}
    original.write_text(json.dumps(data))
    manifest = paths.repo_root().parent / 'manifest.json'
    attrs = json.loads(manifest.read_bytes())
    attrs['componentFactsSha256'] = digest(original.read_bytes())
    manifest.write_text(json.dumps(attrs))
    (parts / 'binary').write_text('bws-win32-x64/bws.exe')
    # Supply the two independently measured facts as inputs to target selection.
    # No host API or subprocess is made to believe it's running Windows.
    monkeypatch.setattr(store, '_native_target', lambda: 'win32-arm64', raising=False)
    monkeypatch.setattr(host_facts, 'process_arch', lambda: 'amd64')
    assert current_target() == 'win32-x64'
    if expected:
        pm.ensure('bws')
        assert pm.installed_package('bws').binary.name == 'bws.exe'
    else:
        with pytest.raises(pm.InstallError):
            pm.ensure('bws')
        assert pm.installed_package('bws') is None
    monkeypatch.setattr(host_facts, 'process_arch', lambda: 'arm64')
    with pytest.raises(pm.InstallError, match='interpreter'):
        current_target()
    monkeypatch.setattr(paths, 'repo_root', lambda: parts)
    assert current_target() == 'win32-arm64'  # an unmarked install still targets the native host


def test_cross_pack_stamp_matches_native_and_distinguishes_target():
    package = Venv()
    native = package.expected_stamp([], plugin_dirs=[])
    assert package.expected_stamp([], target=current_target(), plugin_dirs=[]) == native
    other = 'win32-x64' if current_target() != 'win32-x64' else 'linux-x64'
    assert package.expected_stamp([], target=other, plugin_dirs=[]) != native
