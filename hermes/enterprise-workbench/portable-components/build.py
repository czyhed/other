"""Build an employee-ZIP overlay and optionally retain individual, offline component packs.

prepare(full_zip, omitted, output_dir, pack_dir=None) -> {archive member: bytes}
`omitted` maps missing RC1 FILE paths to component ids; never pass changed or retained files.
The optional packs live outside the lite overlay, in pack_dir/WebSlim-RC1/*.zip.
"""
from __future__ import annotations

import hashlib
import json
import re
import runpy
import stat
import tempfile
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ARCHIVE_SHA256 = '4b3132241db5e20bca431232bf7bb4fb7394aa6889b1046dce2adaf9b0a20e69'
ARCHIVE_NAME = 'AJAZZ-Workbench-x64-WebSlim-RC1.zip'
RELEASE = 'WebSlim-RC1'
AREA = Path(__file__).resolve().parent


def _pack(source, names, destination):
    rows = []
    with ZipFile(destination, 'w', compression=ZIP_DEFLATED, compresslevel=1) as pack:
        for name in sorted(names):
            info = source.getinfo(name)
            if (info.orig_filename != name or info.external_attr & 0x400
                    or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)):
                raise ValueError(f'Not a regular source member: {name}')
            member = ZipInfo(name)  # fixed timestamp and attributes, never filesystem metadata
            member.compress_type = ZIP_DEFLATED
            member.file_size = info.file_size
            member.external_attr = 0o100644 << 16
            member.create_system = 3
            h = hashlib.sha256()
            with source.open(info) as reader, pack.open(member, 'w') as writer:
                while chunk := reader.read(1024 * 1024):
                    h.update(chunk)
                    writer.write(chunk)
            rows.append([name, info.file_size, h.hexdigest()])
    size = destination.tell()
    destination.seek(0)
    return {'files': rows, 'pack_size': size, 'pack_sha256': _digest(destination)}


def _digest(stream):
    h = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        h.update(chunk)
    return h.hexdigest()


def prepare(full_zip, omitted, output_dir, pack_dir=None):
    """Check the release anchor before deriving file lists, even for a purely offline build."""
    overlay_dir = Path(output_dir)
    if overlay_dir.exists() and any(overlay_dir.iterdir()):
        raise ValueError('overlay directory must be new or empty')
    pack_root = Path(pack_dir) / RELEASE if pack_dir is not None else None
    if pack_root and pack_root.resolve().is_relative_to(overlay_dir.resolve()):
        raise ValueError('component packs must be outside the lite overlay')
    helpers = runpy.run_path(str(AREA / 'restore.py'))
    groups = defaultdict(list)
    for name, component in omitted.items():
        helpers['check_member_name'](name)
        if not re.fullmatch('[a-z][a-z0-9-]{0,63}', component) or component == 'all':
            raise ValueError(f'Invalid component: {component}')
        groups[component].append(name)
    catalog = {'release': RELEASE, 'archive_name': ARCHIVE_NAME, 'archive_sha256': ARCHIVE_SHA256, 'components': {}}
    with Path(full_zip).open('rb') as stream:
        if _digest(stream) != ARCHIVE_SHA256:
            raise ValueError(f'Not the pinned {RELEASE} archive')
        with ZipFile(stream) as source:
            if pack_root:
                pack_root.mkdir(parents=True, exist_ok=True)
            for component, names in sorted(groups.items()):
                with ExitStack() as stack:
                    out = stack.enter_context((pack_root / (component + '.zip')).open('x+b') if pack_root else tempfile.TemporaryFile())
                    catalog['components'][component] = _pack(source, names, out)
    raw = json.dumps(catalog, sort_keys=True, separators=(',', ':')).encode('ascii')
    program = (AREA / 'restore.py').read_bytes().replace(b'@CATALOG_SHA256@', hashlib.sha256(raw).hexdigest().encode())
    launcher = (AREA / 'Restore-Components.cmd').read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    overlay = {'Restore-Components.cmd': launcher, 'portable-components/restore.py': program, 'portable-components/catalog.json': raw}
    for name, content in overlay.items():
        path = overlay_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as out:
            out.write(content)
    return overlay
