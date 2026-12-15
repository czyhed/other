"""Assemble an internal arm64 macOS candidate; never alter the source app or an existing build."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
ELECTRON_SHA = '00d345b061064de7e6e2c02bec7ffa1adb7ef488fe4b673bd8ad3e059a182245'  # 45.5.0 darwin-arm64
# Reuse only the accepted single-Dock launcher, branding, licenses and public loopback trust.
# Never use the prior release's desktop JS, renderer, employee data or embedded interpreter.
SHELL = {
    'Info.plist': 'c4ca2ba30b47eb8ac08dd32b169d1dc9462a9b9de1cdd83ae2601a8f14990c18',
    'MacOS/AJAZZ': 'dea54572b650c8309d3ac1ee9f7ec46beb1c6d0db7329a10554398d21b4797fb',
    'Resources/AJAZZ.icns': '2729ec3000064c9dff8b7c884e5bc9ac0196cd4d7a1aef961a72ff07c88f3092',
    'Resources/bootstrap.mjs': '5db8f4d453222d58a09262d9bb120cdc1d6e96e01ce42caaaf8b07ffdc5a0740',
    'Resources/package.json': '09ed33dec987341b67f9e25b5745ddada91012bb24af2fdeadf2e7b39d39d163',
    'Resources/licenses/Electron-LICENSE': '5154e165bd6c2cc0cfbcd8916498c7abab0497923bafcd5cb07673fe8480087d',
    'Resources/licenses/LICENSES.chromium.html': '214152f78cc0b611f63ff8faefcc6670c4605ffbff05f092bb671e6df80ce741',
    'Resources/licenses/hermes-agent.MIT': '821556e6336796450ab852d375117b48a4887e71d255794fd6318d99982a5ab6',
    'Resources/trust/loopback-ca.pem': 'af589b1379a22d46de3f0e56025d1a457788e0a0a3778843f0f7f487287bce64',
    'Resources/trust/setup-ca.mjs': '12593a30de7b41de8644da097c2f72e29ffd61801b599b060dcb90f9fdc22146',
}


DEFAULT_AUTH_ORIGIN = 'https://127.0.0.1:8443'


def validate_auth_origin(origin):
    """Accept an ASCII HTTPS authority only; never normalize away unsafe URL components."""
    error = 'Expected a bare HTTPS origin (host and optional port, without credentials, path, query or fragment)'
    match = re.fullmatch(r'https://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?', origin)
    if not match:
        raise ValueError(error)
    host, port = match.groups()
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError(error)
    try:
        if host.startswith('['):
            ipaddress.IPv6Address(host[1:-1])
        elif re.fullmatch(r'[0-9.]+', host):
            ipaddress.IPv4Address(host)
        elif len(host) > 253 or any(
            not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
            for label in host.split('.')
        ):
            raise ValueError(error)
    except ValueError as exc:
        raise ValueError(error) from exc
    return origin


def stage_shell(shell_contents, contents, auth_origin=DEFAULT_AUTH_ORIGIN):
    auth_origin = validate_auth_origin(auth_origin)
    for rel, pin in SHELL.items():
        src, dest = shell_contents / rel, contents / rel
        check_file(src, pin)
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(src, dest)
        check_file(dest, pin)
    if auth_origin == DEFAULT_AUTH_ORIGIN:
        return
    # Derive build-only settings from the verified shell. No caller env, config file or flags.
    launcher = contents / 'MacOS/AJAZZ'
    launcher.write_text(launcher.read_text().replace(
        f'AJAZZ_AUTH_ORIGIN={DEFAULT_AUTH_ORIGIN}', f'AJAZZ_AUTH_ORIGIN={shlex.quote(auth_origin)}'
    ).replace('  NODE_EXTRA_CA_CERTS="$resources/trust/loopback-ca.pem" \\\n', ''))
    bootstrap = contents / 'Resources/bootstrap.mjs'
    bootstrap.write_text(bootstrap.read_text().replace(
        repr(DEFAULT_AUTH_ORIGIN), json.dumps(auth_origin)
    ).replace("import './trust/setup-ca.mjs';\n", ''))


def sha(path):
    with path.open('rb') as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def check_file(path, pin):
    if path.is_symlink() or not path.is_file() or sha(path) != pin:
        raise ValueError(f'SHA-256 mismatch: {path.name}')


def contained_tree(root, allow_links):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f'Invalid directory: {root}')
    root = root.resolve()
    for p in root.rglob('*'):
        mode = p.lstat().st_mode
        if stat.S_ISLNK(mode):
            if not allow_links or Path(os.readlink(p)).is_absolute() or root not in p.resolve(strict=True).parents:
                raise ValueError(f'Invalid bundle link: {p.relative_to(root)}')
        elif not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError(f'Invalid bundle entry: {p.relative_to(root)}')


def stage_payload(payload, pin, resources):
    check_file(payload / 'manifest.json', pin)
    contained_tree(payload, allow_links=True)
    if not (payload / 'bin/hermes').is_file() or not os.access(payload / 'bin/hermes', os.X_OK):
        raise ValueError('Missing Hermes executable')
    copied = resources / 'agent-payload'
    shutil.copytree(payload, copied, symlinks=True)
    check_file(copied / 'manifest.json', pin)
    (resources / 'desktop').mkdir(exist_ok=True)
    with (resources / 'desktop/runtime-pin.json').open('x') as f:
        json.dump({'sha256': pin}, f)


def public_asset_index(root):
    # Vite's build manifest has keys and src entries pointing into the developer's home.
    # The desktop shell only needs the index entry and the list of emitted asset files.
    manifest = root / 'renderer-manifest.json'
    build = json.loads(manifest.read_bytes())
    public = {}
    for key, item in build.items():
        file = Path(item['file'])
        if file.is_absolute() or '..' in file.parts or not (root / file).is_file():
            raise ValueError('Invalid renderer asset')
        public['index.html' if key == 'index.html' else file.as_posix()] = {'file': file.as_posix()}
    if 'index.html' not in public:
        raise ValueError('Missing renderer entry')
    manifest.write_text(json.dumps(public, sort_keys=True, separators=(',', ':')) + '\n')


def assemble(args):
    auth_origin = validate_auth_origin(args.auth_origin)
    check_file(args.electron_zip, ELECTRON_SHA)
    with tempfile.TemporaryDirectory(prefix='.ajazz-staging-', dir=args.output_parent) as tmp:
        tmp = Path(tmp)
        bundle = tmp / 'AJAZZ AI 工作台.app'
        contents = bundle / 'Contents'
        resources = contents / 'Resources'
        stage_shell(args.shell_contents, contents, auth_origin)
        vendor = tmp / 'vendor'
        subprocess.run(['/usr/bin/ditto', '-x', '-k', args.electron_zip, vendor], check=True)
        (contents / 'Frameworks').mkdir()
        (vendor / 'Electron.app').rename(contents / 'Frameworks/Electron.app')
        renderer = REPO / 'frontend/workbench-web/dist'
        contained_tree(renderer, allow_links=False)
        for p in ('index.html', 'brand/ajazz.png', 'hermes/index.html', 'hermes/renderer-manifest.json'):
            if not (renderer / p).is_file():
                raise ValueError(f'Incomplete renderer: {p}')
        shutil.copytree(renderer, resources / 'frontend/workbench-web/dist')
        public_asset_index(resources / 'frontend/workbench-web/dist/hermes')
        host = resources / 'desktop/electron-transition'; host.mkdir(parents=True)
        subprocess.run(['node', HERE / 'bundle-host.mjs', REPO / 'desktop/electron-transition/dist', host / 'dist'], check=True)
        stage_payload(args.payload, args.payload_sha256, resources)
        # Check the actual destination, not the source or its own assertion of integrity.
        subprocess.run([sys.executable, '-I', REPO / 'local-agent/employee-runtime/manifest.py',
                        'verify', resources / 'agent-payload', args.payload_sha256], check=True)
        output = Path(tempfile.mkdtemp(prefix='AJAZZ-阶段二-', dir=args.output_parent))
        bundle.rename(output / bundle.name)
        return output / bundle.name


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('shell-contents', 'electron-zip', 'payload', 'output-parent'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--payload-sha256', required=True, help='Independent digest from the approved source build')
    parser.add_argument('--auth-origin', default=DEFAULT_AUTH_ORIGIN,
                        help='Bare trusted HTTPS FastAPI origin fixed into this candidate (default: %(default)s)')
    args = parser.parse_args()
    try:
        validate_auth_origin(args.auth_origin)
    except ValueError as exc:
        parser.error(str(exc))
    print(assemble(args))
