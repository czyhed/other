"""Offline-first employee component restoration. Run with the bundled interpreter -I -S -B."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from zipfile import BadZipFile, ZipFile

CATALOG_SHA256 = '@CATALOG_SHA256@'  # substituted by build.py after checking the release ZIP
BLOCK = 1024 * 1024
LABELS = {'git': 'Git 版本控制', 'gh': 'GitHub CLI', 'ffmpeg': '音视频处理 / Media processing',
          'chromium': '浏览器自动化 / Browser automation', 'node': 'Node.js', 'npm': 'npm',
          'pnpm': 'pnpm', 'bws': 'Bitwarden Secrets Manager CLI', 'cua-driver': '桌面自动化 / Computer use',
          'python-extras': '扩展 Python 工具库 / Optional Python libraries',
          'python-full': '完整 Python 发行文件 / Additional Python distribution files'}


def check_member_name(name):
    # Reject Windows aliases/ADS even when building/testing on Unix. Only application payload is eligible.
    if not name.startswith(('resources/agent-payload/', 'locales/')):
        raise ValueError(f'Not an application component path: {name!r}')
    for part in name.split('/'):
        if (not part or part in ('.', '..') or part.endswith((' ', '.'))
                or re.search(r'[<>:"|?*~\\\x00-\x1f]', part)
                or re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]', part.split('.')[0].rstrip().upper())):
            raise ValueError(f'Unsafe component member: {name!r}')


def digest(stream, output=None, limit=None):
    h, size = hashlib.sha256(), 0
    while data := stream.read(BLOCK):
        size += len(data)
        if limit is not None and size > limit:
            raise ValueError('Source exceeds its release size')
        h.update(data)
        if output is not None:
            output.write(data)
    return size, h.hexdigest()


def kind(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'Refusing link/reparse point: {path}')
    return stat.S_IFMT(s.st_mode)


def parents_clean(path):
    for ancestor in reversed(path.parents):
        mode = kind(ancestor)
        if mode is not None and mode != stat.S_IFDIR:
            raise ValueError(f'Not a directory: {ancestor}')


def installed(path, size, sha):
    parents_clean(path)
    mode = kind(path)
    if mode is None:
        return False
    if mode == stat.S_IFREG and path.stat().st_size == size:
        with path.open('rb') as stream:
            if digest(stream, limit=size)[1] == sha:
                return True
    raise ValueError(f'Existing file differs; nothing will overwrite it: {path}')


@contextmanager
def locked_windows_dir(path):
    # Pin a directory against replacement/reparse while writing a child. Open the link itself.
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    create = k.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = k.CloseHandle
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    handle = create(str(path), 0x80, 1, None, 3, 0x02200000, None)  # READ_ATTRIBUTES, SHARE_READ
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kind(path) != stat.S_IFDIR:
            raise ValueError(f'Not a plain directory: {path}')
        yield
    finally:
        close(handle)


@contextmanager
def pinned_dir(path, create_from):
    # Open each directory without following links. Do not create anything above the portable root.
    with ExitStack() as stack:
        current, fd = Path(path.anchor), None
        if os.name != 'nt':
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(current, flags)
            stack.callback(os.close, fd)
        for part in path.parts[1:]:
            current /= part
            if create_from in current.parents:
                try:
                    if os.name == 'nt':
                        current.mkdir()
                    else:
                        os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            if os.name == 'nt':
                stack.enter_context(locked_windows_dir(current))
            else:
                fd = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, fd)
        yield fd


def publish(staged, target, root):
    with pinned_dir(target.parent, root) as fd:
        if os.name == 'nt':
            os.rename(staged, target)  # Windows rename does not replace any existing target.
        else:
            os.link(staged, target.name, dst_dir_fd=fd, follow_symlinks=False)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Use the final HTTPS repository URL; redirects are not allowed')


def select_source(root, catalog, explicit):
    if explicit:
        return explicit
    config = root / 'portable-components' / 'source.txt'
    if kind(config) == stat.S_IFREG:
        value = config.read_text(encoding='utf-8-sig').strip()
        if value:
            return value
    for directory in (root, root.parent):
        candidate = directory / catalog['archive_name']
        if candidate.is_file():
            return str(candidate)
    raise ValueError(f"Offline: place {catalog['archive_name']} beside this workbench folder, or specify --source (full ZIP, local pack repository, or HTTPS pack repository).")


def validate_source(value):
    if not value or any(ord(c) < 32 for c in value):
        raise ValueError('Enter a full ZIP path, pack directory, or HTTPS base URL')
    if '://' in value:
        url = urlsplit(value)
        if url.scheme != 'https' or not url.hostname or '@' in url.netloc or url.query or url.fragment:
            raise ValueError('Pack repository must be a direct HTTPS base URL without credentials, query or fragment')
    elif not Path(value).is_absolute():
        raise ValueError('Use an absolute full ZIP path or pack repository directory')


def configure(root, value):
    validate_source(value)
    path = root / 'portable-components/source.txt'
    data = (value + '\n').encode('utf-8')
    if not installed(path, len(data), hashlib.sha256(data).hexdigest()):
        with tempfile.TemporaryDirectory(prefix='.restore-', dir=root) as temp:
            staged = Path(temp) / 'config'
            staged.write_bytes(data)
            publish(staged, path, root)
    print(f'Saved portable source at {path}. No components were installed.')


@contextmanager
def open_source(value, catalog, component, stage):
    validate_source(value)
    meta = catalog['components'][component]
    folder = catalog['release']
    if '://' in value:
        pack = stage / 'download.zip'
        address = f"{value.rstrip('/')}/{folder}/{component}.zip"
        with build_opener(NoRedirect()).open(address, timeout=45) as source, pack.open('xb') as out:
            digest(source, out, meta['pack_size'])
        path, expected, expected_size = pack, meta['pack_sha256'], meta['pack_size']
    else:
        path = Path(value)
        if path.is_dir():
            path, expected, expected_size = path / folder / (component + '.zip'), meta['pack_sha256'], meta['pack_size']
        else:
            expected, expected_size = catalog['archive_sha256'], None
    with path.open('rb') as source:
        if expected_size is not None and os.fstat(source.fileno()).st_size != expected_size:
            raise ValueError('Wrong component pack length; check repository version')
        if digest(source)[1] != expected:
            raise ValueError('SHA-256 mismatch; wrong release or damaged source')
        source.seek(0)
        with ZipFile(source) as archive:
            yield archive


def stage_files(archive, missing, stage):
    for index, (name, size, sha) in enumerate(missing):
        info = archive.getinfo(name)
        if (info.orig_filename != name or info.file_size != size or info.external_attr & 0x400
                or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)):
            raise ValueError(f'Unexpected member type or length: {name}')
        with archive.open(info) as source, (stage / str(index)).open('xb') as out:
            if digest(source, out, size) != (size, sha):
                raise ValueError(f'File SHA-256 mismatch: {name}')


def restore(root, catalog, component, verify_only, explicit):
    rows = catalog['components'][component]['files']
    missing = []
    for name, size, sha in rows:
        check_member_name(name)
        if not installed(root / name, size, sha):
            missing.append((name, size, sha))
    if verify_only:
        if missing:
            raise ValueError(f'{component}: {len(missing)} missing file(s)')
        return
    receipt = root / 'portable-components/receipts' / (component + '.sha256')
    content = (CATALOG_SHA256 + '\n').encode('ascii')
    has_receipt = installed(receipt, len(content), hashlib.sha256(content).hexdigest())
    if not missing and has_receipt:
        return
    value = select_source(root, catalog, explicit) if missing else None
    # A failed download or verification publishes no files. An interrupted publish is resumable.
    with tempfile.TemporaryDirectory(prefix='.restore-', dir=root) as scratch:
        stage = Path(scratch)
        if missing:
            with open_source(value, catalog, component, stage) as archive:
                stage_files(archive, missing, stage)
            for i, (name, size, sha) in enumerate(missing):
                try:
                    publish(stage / str(i), root / name, root)
                except FileExistsError:
                    if not installed(root / name, size, sha):
                        raise
        if not has_receipt:
            proof = stage / 'receipt'
            proof.write_bytes(content)
            try:
                publish(proof, receipt, root)
            except FileExistsError:
                if not installed(receipt, len(content), hashlib.sha256(content).hexdigest()):
                    raise


def menu(components):
    keys = list(components)
    for i, key in enumerate(keys, 1):
        display(key, components[key], i)
    print('0 = exit / 退出; all = restore all / 全部恢复; configure = 保存组件来源 / remember source')
    answer = input('选择组件 / Component number or ID: ').strip()
    if answer in ('', '0'):
        return None, None
    if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(keys):
        answer = keys[int(answer) - 1]
    source = input('来源 / Full ZIP path, pack directory, HTTPS base, or ENTER for configured/adjacent ZIP: ').strip().strip('"')
    return answer, source or None


def display(key, meta, index=None):
    label = LABELS.get(key, key)
    size = meta['pack_size'] / (1024 * 1024)
    installed_size = sum(x[1] for x in meta['files']) / (1024 * 1024)
    print(f'{str(index) + ". " if index else ""}{key} — {label} ({size:.1f} MiB download, {installed_size:.1f} MiB on disk)')


def main():
    parser = argparse.ArgumentParser(description='Verify or restore optional employee workbench components. Never runs an installer.')
    parser.add_argument('action', choices=['list', 'verify', 'install', 'configure', 'menu'])
    parser.add_argument('component', nargs='?', help='component ID or all')
    parser.add_argument('--source', help='absolute original ZIP path, pack directory, or direct HTTPS pack repository base')
    args = parser.parse_args()
    root = Path(__file__).absolute().parent.parent
    path = root / 'portable-components/catalog.json'
    parents_clean(path)
    if kind(path) != stat.S_IFREG:
        raise ValueError('The release catalog is missing')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CATALOG_SHA256:
        raise ValueError('Component catalog SHA-256 mismatch; re-extract the employee ZIP')
    catalog = json.loads(raw)
    components = catalog['components']
    if args.action == 'list':
        for key, value in components.items():
            display(key, value)
        return
    key, source = args.component, args.source
    if args.action == 'menu':
        key, source = menu(components)
        if key is None:
            return
    if args.action == 'configure' or (args.action == 'menu' and key == 'configure'):
        configure(root, source)
        return
    if key not in components and key != 'all':
        raise ValueError('Unknown component; run list to see available IDs')
    for chosen in components if key == 'all' else [key]:
        print(f'Checking {chosen}...', flush=True)
        restore(root, catalog, chosen, args.action == 'verify', source)
        print(f'OK: {chosen}', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, BadZipFile, KeyError, EOFError) as exc:
        sys.exit(f'Component restore stopped: {exc}')
    except KeyboardInterrupt:
        sys.exit('Cancelled. Existing files were not overwritten; rerun to resume.')
