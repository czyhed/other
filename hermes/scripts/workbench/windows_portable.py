"""Create an employee x64 ZIP from packaged Windows files. Requires Python 3.13+."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import ntpath
import os
import shutil
import stat
import struct
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.bundles.payload import EMPLOYEE_WINDOWS_ENGINE_PACKAGES, employee_windows_facts

PREFIX = 'resources/agent-payload/'
MAX_BYTES = 500_000_000


def check_size_budget(archive: Path) -> None:
    size = archive.stat().st_size
    if size >= MAX_BYTES:
        raise ValueError(f'Candidate exceeds budget: {size:,} bytes (must be below {MAX_BYTES:,})')


def x64_pe(path: Path) -> None:
    with path.open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise ValueError(f'Not a Windows executable: {path}')
        stream.seek(60)
        stream.seek(struct.unpack('<I', stream.read(4))[0])
        if stream.read(6) != b'PE\0\0\x64\x86':
            raise ValueError(f'Expected an AMD64 executable: {path}')


def relative_path(value: str) -> str:
    if PureWindowsPath(value).anchor or any(
        part in ('', '.', '..') or '\\' in part or ntpath.isreserved(part) for part in value.split('/')
    ):
        raise ValueError(f'Invalid portable path: {value}')
    return value


def check_layout(app: Path, payload: Path) -> None:
    manifest = json.loads((payload / 'manifest.json').read_bytes())
    runtime = manifest['runtime']
    stamp = json.loads((app / 'resources/install-stamp.json').read_bytes())
    if manifest['target'] != 'win32-x64' or stamp['runtime'] != runtime or stamp['payload'] != 'bundled':
        raise ValueError('Expected matching bundled Windows x64 desktop and agent runtime')
    x64_pe(app / 'AJAZZWorkbench.exe')
    x64_pe(payload / relative_path(runtime['storePython']))
    for value in (runtime['repoDir'], runtime['toolsDir'], runtime['sitePackages']):
        if not (payload / relative_path(value)).is_dir():
            raise ValueError(f'Missing runtime directory: {value}')
    features = json.loads((payload / 'enabled-features.json').read_bytes())['extras']
    packages = json.loads((payload / 'tools/facts.json').read_bytes())['packages']
    if packages['venv']['extras'] != features:
        raise ValueError('Enabled Python extras disagree with the installed venv facts')
    for row in packages.values():
        if 'entry' in row and not (payload / 'tools' / relative_path(row['entry'])).is_dir():
            raise ValueError(f"Missing selected tool directory: {row['entry']}")
    for value in runtime['commands'].values():
        if not (payload / relative_path(value)).is_file():
            raise ValueError(f'Missing runtime launcher: {value}')
    for value in ('resources/app.asar', 'resources/enterprise/config.json',
                  'resources/enterprise/owned_gateway.py', 'resources/enterprise/validation_profile.py'):
        if not (app / value).is_file():
            raise ValueError(f'Missing employee desktop resource: {value}')


def write_file(archive, info, path, replacement, expected):
    info.compress_type = zipfile.ZIP_DEFLATED
    with path.open('rb') as src, archive.open(info, 'w') as dst:
        if replacement is None and expected is None:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
            return
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024 * 1024), b''):
            digest.update(block)
            if replacement is None:
                dst.write(block)
        if expected is not None and digest.hexdigest() != expected.pop(info.filename, None):
            raise ValueError(f'Inventory mismatch: {info.filename}')
        if replacement is not None:
            dst.write(replacement)


def write_tree(archive, root, prefix, skip, replacements, seen, expected):
    for directory, folders, files in os.walk(root, onerror=raise_walk_error):
        base = Path(directory)
        for name in sorted(folders + files):
            path = base / name
            relative = path.relative_to(root).as_posix()
            if relative in skip:
                folders.remove(name)
                continue
            key = prefix + relative_path(relative)
            mode = path.lstat()
            if path.is_symlink() or getattr(mode, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f'Linked input: {path}')
            if key.casefold() in seen:
                raise ValueError(f'Duplicate Windows path: {key}')
            seen.add(key.casefold())
            is_dir = stat.S_ISDIR(mode.st_mode)
            info = zipfile.ZipInfo(key + ('/' if is_dir else ''))
            info.create_system = 0
            info.external_attr = 16 if is_dir else 2 if name == '.hermes-product' else 32
            if is_dir:
                archive.writestr(info, b'')
                continue
            if not stat.S_ISREG(mode.st_mode):
                raise ValueError(f'Unexpected file type: {path}')
            info.file_size = mode.st_size
            write_file(archive, info, path, replacements.get(relative), expected)
        folders.sort()


def raise_walk_error(error):
    raise error


def package(app: Path, payload: Path, output: Path, expected=None) -> None:
    app, payload, output = app.resolve(), payload.resolve(), output.absolute()
    if output.exists() or any(output.resolve().is_relative_to(root) for root in (app, payload)):
        raise ValueError('Choose a new ZIP outside both input directories')
    embedded = app / PREFIX.rstrip('/')
    if payload != embedded and (embedded.exists() or app.is_relative_to(payload) or payload.is_relative_to(app)):
        raise ValueError('Provide one complete payload, embedded or separate')
    check_layout(app, payload)
    facts, omitted = employee_windows_facts((payload / 'tools/facts.json').read_bytes())
    prefixes = tuple(name + '-' for name in EMPLOYEE_WINDOWS_ENGINE_PACKAGES)
    found = {p.name for p in (payload / 'tools').iterdir() if p.name.startswith(prefixes)}
    if found != omitted:
        raise ValueError('Installed engine facts disagree with packaged engine directories')
    skip = {f'tools/{entry}' for entry in omitted}
    if expected is not None:
        expected = {k: v for k, v in expected.items() if not any(k.startswith(PREFIX + d + '/') for d in skip)}
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        pending = Path(temp) / 'portable.zip'
        seen = set()
        with zipfile.ZipFile(pending, 'x', allowZip64=True) as archive:
            write_tree(archive, app, '', {PREFIX.rstrip('/')}, {}, seen, expected)
            write_tree(archive, payload, PREFIX, skip, {'tools/facts.json': facts}, seen, expected)
        if expected:
            raise ValueError(f'Missing inventory file: {next(iter(expected))}')
        check_size_budget(pending)
        os.link(pending, output)


@dataclass(frozen=True)
class MemberChange:
    old: str | None
    new: str | None
    source: Path | None


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate key in overlay')
    return result


def load_overlay(path):
    spec = json.loads(path.read_bytes(), object_pairs_hook=unique_keys)
    changes = {}
    for name, row in spec['members'].items():
        relative_path(name)
        old, new = row['old'], row['new']
        if old == new or name.casefold().split('/')[:3] == ['resources', 'agent-payload', 'uv-cache']:
            raise ValueError(f'Not a retained member change: {name}')
        source = Path(row['source']) if new is not None else None
        if source is not None and (not source.is_absolute() or not source.is_file()):
            raise ValueError(f'Expected absolute overlay source file: {name}')
        changes[name] = MemberChange(old, new, source)
    return spec['baseSha256'], changes


def checked_digest(actual, expected, label):
    if actual != expected:
        raise ValueError(f'SHA-256 mismatch: {label}')


def zip_namespace(names):
    """Include implicit directories: adding a/B under a file A is invalid on Windows."""
    seen = {}
    for name in names:
        value = relative_path(name.removesuffix('/'))
        while value:
            key = value.casefold()
            previous = seen.setdefault(key, name)
            if previous != name:
                raise ValueError(f'Conflicting Windows paths: {previous}, {name}')
            value = value.rpartition('/')[0]
            name = value + '/'


def copy_digest(src, dst):
    digest = hashlib.sha256()
    for block in iter(lambda: src.read(1024 * 1024), b''):
        dst.write(block)
        digest.update(block)
    return digest.hexdigest()


def write_change(dest, info, row):
    info.file_size = row.source.stat().st_size
    with row.source.open('rb') as src, dest.open(info, 'w') as dst:
        actual = copy_digest(src, dst)
    checked_digest(actual, row.new, info.filename)
    return actual


def copy_slim(base, dest, changes):
    # The installed venv is ready to launch offline. uv-cache seeds *future*
    # cold PM rebuilds, which on this portable edition need network or the original seed.
    cache = PREFIX + 'uv-cache/'
    names = set(base.namelist())
    if len(names) != len(base.infolist()):
        raise ValueError('Duplicate baseline ZIP member')
    for name, row in changes.items():
        if (name in names) != (row.old is not None):
            raise ValueError(f'Overlay baseline membership mismatch: {name}')
    zip_namespace(names | changes.keys())
    expected = {}
    dest.comment = base.comment
    for member in base.infolist():
        name = member.filename
        if name != member.orig_filename or stat.S_ISLNK(member.external_attr >> 16) or member.external_attr & 0x400:
            raise ValueError(f'Invalid or linked baseline member: {name}')
        if name.startswith(cache):
            continue
        info = copy.copy(member)  # ZipFile.open(..., 'w') mutates its ZipInfo.
        if member.is_dir():
            dest.writestr(info, b'')
        elif name in changes:
            row = changes[name]
            with base.open(member) as src:
                checked_digest(hashlib.file_digest(src, 'sha256').hexdigest(), row.old, name)
            if row.source is not None:
                expected[name] = write_change(dest, info, row)
        else:
            with base.open(member) as src, dest.open(info, 'w') as dst:
                expected[name] = copy_digest(src, dst)
    for name in sorted(changes.keys() - names):
        info = zipfile.ZipInfo(name)
        info.create_system = 0
        info.external_attr = 2 if name.rsplit('/', 1)[-1] == '.hermes-product' else 32
        info.compress_type = zipfile.ZIP_DEFLATED
        expected[name] = write_change(dest, info, changes[name])
    return expected


def repack(base_zip: Path, overlay: Path, output: Path) -> None:
    """Omit only the cold repair cache plus an explicitly frozen add/replace/delete delta."""
    if output.exists():
        raise ValueError('Choose a new output ZIP')
    digest, changes = load_overlay(overlay)
    with base_zip.open('rb') as stream, tempfile.TemporaryDirectory(dir=output.parent) as temp:
        checked_digest(hashlib.file_digest(stream, 'sha256').hexdigest(), digest, base_zip)
        pending = Path(temp) / 'portable.zip'
        with zipfile.ZipFile(stream) as base, zipfile.ZipFile(pending, 'x') as dest:
            expected = copy_slim(base, dest, changes)
        check_size_budget(pending)
        with zipfile.ZipFile(pending) as result:
            for member in result.infolist():
                if not member.is_dir():
                    with result.open(member) as src:
                        checked_digest(hashlib.file_digest(src, 'sha256').hexdigest(), expected.pop(member.filename), member.filename)
        if expected:
            raise ValueError(f'Missing output member: {next(iter(expected))}')
        os.link(pending, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--app', type=Path, help='Packaged directory containing AJAZZWorkbench.exe')
    mode.add_argument('--base-zip', type=Path, help='Slim a verified employee portable ZIP; omit the cold uv repair cache')
    parser.add_argument('--overlay', type=Path, help='Required with --base-zip: JSON {baseSha256, members: {path: '
                        '{old, new, source}}}; hashes are SHA-256 (null for absent), sources are absolute paths')
    parser.add_argument('--payload', type=Path, help='Extracted agent-payload directory for split inputs')
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--desktop-inventory', type=Path, help='desktop-inputs.json from release verification')
    parser.add_argument('--payload-inventory', type=Path, help='runtime-inputs.json from release verification')
    args = parser.parse_args()
    if args.base_zip:
        if not args.overlay or args.payload or args.desktop_inventory or args.payload_inventory:
            parser.error('--base-zip requires --overlay rather than directory inputs or inventories')
        repack(args.base_zip, args.overlay, args.out)
        return
    if args.overlay:
        parser.error('--overlay requires --base-zip')
    if bool(args.desktop_inventory) != bool(args.payload_inventory):
        parser.error('supply both SHA-256 inventories together')
    expected = None
    if args.desktop_inventory:
        rows = json.loads(args.desktop_inventory.read_bytes())
        runtime = json.loads(args.payload_inventory.read_bytes())
        expected = {row['relative'].replace('\\', '/'): row['sha256'].lower() for row in rows}
        expected.update({PREFIX + name: digest.lower() for name, digest in runtime.items()})
        if len(expected) != len(rows) + len(runtime):
            raise ValueError('Duplicate inventory entry')
    package(args.app, args.payload or args.app / PREFIX.rstrip('/'), args.out, expected)


if __name__ == '__main__':
    main()
