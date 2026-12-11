"""Exercise the shipped restore CLI against isolated, packaged release fixtures."""
import hashlib
import ipaddress
import runpy
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest


AREA = Path(__file__).resolve().parents[2] / 'enterprise-workbench' / 'portable-components'
NAME = 'AJAZZ-Workbench-x64-WebSlim-RC1.zip'
FIRST = 'resources/agent-payload/tools/git/bin/git.exe'
LAST = 'resources/agent-payload/tools/git/doc/manual.txt'
OTHER = 'resources/agent-payload/venv/Lib/extra.py'


@pytest.fixture
def packaged(tmp_path):
    archive = tmp_path / NAME
    with ZipFile(archive, 'x') as z:
        for path, content in [(FIRST, b'MZfixture'), (LAST, b'manual'), (OTHER, b'python')]:
            z.writestr(path, content)
    prepare = runpy.run_path(str(AREA / 'build.py'))['prepare']
    prepare.__globals__['ARCHIVE_SHA256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
    root, packs = tmp_path / 'lite', tmp_path / 'packs'
    overlay = prepare(archive, {FIRST: 'git', LAST: 'git', OTHER: 'python-extras'}, root, packs)
    assert overlay['portable-components/catalog.json'] == (root / 'portable-components/catalog.json').read_bytes()
    return root, archive, packs


def cli(root, *args):
    return subprocess.run([sys.executable, '-I', '-B', '-S', str(root / 'portable-components/restore.py'), *map(str, args)], cwd=root.parent, text=True, capture_output=True, check=False)


def test_packager_rejects_release_links_and_traversal(tmp_path):
    prepare = runpy.run_path(str(AREA / 'build.py'))['prepare']
    for i, name in enumerate([FIRST, 'resources/agent-payload/../escape.txt']):
        archive = tmp_path / f'test-{i}.zip'
        with ZipFile(archive, 'x') as z:
            info = ZipInfo(name)
            info.external_attr = (0o120755 if i == 0 else 0o100644) << 16
            z.writestr(info, b'outside')
        prepare.__globals__['ARCHIVE_SHA256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
        with pytest.raises(ValueError):
            prepare(archive, {name: 'git'}, tmp_path / 'lite')
        assert not (tmp_path / 'lite/portable-components/catalog.json').exists()


def test_offline_component_restore_then_idempotent_without_source(packaged):
    root, archive, _ = packaged
    assert cli(root, 'verify', 'git').returncode != 0
    result = cli(root, 'install', 'git')
    assert result.returncode == 0, result.stderr
    assert (root / FIRST).read_bytes() == b'MZfixture'
    assert (root / LAST).read_bytes() == b'manual'
    assert not (root / OTHER).exists()
    assert (root / 'portable-components/receipts/git.sha256').read_text().strip() == hashlib.sha256((root / 'portable-components/catalog.json').read_bytes()).hexdigest()
    archive.unlink()
    assert cli(root, 'verify', 'git').returncode == cli(root, 'install', 'git').returncode == 0
    assert cli(root, 'install', 'python-extras').returncode != 0


def test_packs_ignore_unselected_components_and_reject_tampered_source(packaged):
    root, archive, packs = packaged
    archive.unlink()
    (packs / 'WebSlim-RC1/python-extras.zip').unlink()
    result = cli(root, 'install', 'git', '--source', packs)
    assert result.returncode == 0, result.stderr
    (root / FIRST).unlink()
    pack = packs / 'WebSlim-RC1/git.zip'
    with ZipFile(pack, 'w') as z:
        z.writestr(FIRST, b'incorrect')
        z.writestr(LAST, b'manual')
        z.writestr('../outside', b'bad')
    assert cli(root, 'install', 'git', '--source', packs).returncode != 0
    assert not (root / FIRST).exists() and not (root.parent / 'outside').exists()


def test_restore_preserves_modified_files_and_rejects_directory_link(packaged, tmp_path):
    root, _, _ = packaged
    last = root / LAST
    last.parent.mkdir(parents=True)
    last.write_bytes(b'employee edits')
    assert cli(root, 'install', 'git').returncode != 0
    assert last.read_bytes() == b'employee edits' and not (root / FIRST).exists()
    last.unlink()
    target = tmp_path / 'outside'
    target.mkdir()
    (root / FIRST).parent.symlink_to(target, target_is_directory=True)
    assert cli(root, 'install', 'git').returncode != 0
    assert not list(target.iterdir())
    assert not (root / 'portable-components/receipts/git.sha256').exists()


def test_https_fetches_only_selected_pack_and_checks_server_identity(packaged, tmp_path, monkeypatch):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    root, archive, packs = packaged
    archive.unlink()
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'test loopback')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem, keyfile = tmp_path / 'ca.pem', tmp_path / 'key.pem'
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    actual = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            actual.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write((packs / 'WebSlim-RC1/git.zip').read_bytes())

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(pem, keyfile)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'https://127.0.0.1:{server.server_port}'
        try:
            assert cli(root, 'install', 'git', '--source', url).returncode != 0
            assert not (root / FIRST).exists()
            monkeypatch.setenv('SSL_CERT_FILE', str(pem))
            result = cli(root, 'install', 'git', '--source', url)
            assert result.returncode == 0, result.stderr
        finally:
            server.shutdown()
            thread.join()
    assert actual == ['/WebSlim-RC1/git.zip']
    assert (root / FIRST).read_bytes() == b'MZfixture' and not (root / OTHER).exists()


def test_remember_local_pack_repository_without_mutating_existing_config(packaged):
    root, archive, packs = packaged
    archive.unlink()
    assert cli(root, 'configure', '--source', 'http://example.invalid').returncode != 0
    config = root / 'portable-components/source.txt'
    assert not config.exists()
    r = cli(root, 'configure', '--source', packs)
    assert r.returncode == 0, r.stderr
    assert cli(root, 'install', 'git').returncode == 0
    first = config.read_bytes()
    assert cli(root, 'configure', '--source', 'https://elsewhere.invalid').returncode != 0
    assert config.read_bytes() == first


def test_bad_archive_or_manifest_never_installs(packaged):
    root, archive, _ = packaged
    with archive.open('ab') as f:
        f.write(b'mismatch')
    assert cli(root, 'install', 'git').returncode != 0
    catalog = root / 'portable-components/catalog.json'
    catalog.write_bytes(catalog.read_bytes().replace(FIRST.encode(), b'../escape'))
    assert cli(root, 'list').returncode != 0
    assert not (root / FIRST).exists()
