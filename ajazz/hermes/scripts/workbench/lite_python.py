"""Build only the employee Python component from WebSlim RC1 (no extraction/download).

Run using build-host Python >=3.11 with packaging (or pip's vendored packaging):
  python -I lite_python.py SOURCE.zip --manifest MANIFEST.json [--zip COMPONENT.zip]
Merge exact RC1 member names in `retain` plus UTF-8 text in `generated` unchanged.
`--add DIST` extends the same target-specific locked closure without pip/install.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import posixpath
import tomllib
import zipfile
from collections import defaultdict, deque
from email.parser import BytesHeaderParser
from pathlib import Path

try:
    from packaging.markers import Marker
    from packaging.utils import canonicalize_name
except ImportError:
    from pip._vendor.packaging.markers import Marker
    from pip._vendor.packaging.utils import canonicalize_name

RC1 = '4b3132241db5e20bca431232bf7bb4fb7394aa6889b1046dce2adaf9b0a20e69'
BASE = 'resources/agent-payload/'
PY = BASE + 'tools/python-3.14.9+20261021-win32-x64/'
VENV = BASE + 'venv/'
SITE = VENV + 'Lib/site-packages/'
LOCK = BASE + 'hermes-agent/uv.lock'
WINDOWS = dict(os_name='nt', sys_platform='win32', platform_machine='AMD64',
               platform_release='10', platform_system='Windows', platform_version='10.0.19045',
               python_version='3.14', python_full_version='3.14.9', implementation_name='cpython',
               implementation_version='3.14.9', platform_python_implementation='CPython', extra='')
# Employee policy: file, skills, memory, managed Exa search. No browser/remote
# control, local model, image-generation tooling, platform adapter or developer SDKs.
OMIT_CORE = {'browser-harness', 'nemo-relay', 'resvg-py', 'pillow-heif'}
# aiohttp is loaded lazily by the API/GUI gateway, not by the core wheel. The
# enterprise identity service (not the client) talks to the DingTalk platform.
EXTRA_ROOTS = {'aiohttp', 'exa-py'}


def locked_closure(archive, added):
    packages = defaultdict(dict)
    for p in tomllib.loads(archive.read(LOCK).decode())['package']:
        packages[p['name']][p['version']] = p
    installed = {}
    for path in archive.namelist():
        if path.startswith(SITE) and path.endswith('.dist-info/METADATA'):
            meta = BytesHeaderParser().parsebytes(archive.read(path))
            name = canonicalize_name(meta['Name'])
            if name in installed:
                raise ValueError(f'Duplicate installed distribution: {name}')
            installed[name] = (meta['Version'], path.rsplit('/', 1)[0])
    selected = {}
    queue = deque((name, '') for name in sorted({'hermes-agent'} | EXTRA_ROOTS | set(added)))
    seen = set()
    while queue:
        name, extra = queue.popleft()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        version, info = installed[name]
        package = packages[name][version]  # Missing/mismatched lock entry fails the build.
        selected[name] = (version, info)
        deps = package.get('dependencies', []) if not extra else package['optional-dependencies'][extra]
        for dep in deps:
            child = dep['name']
            if name == 'hermes-agent' and child in OMIT_CORE:
                continue
            if 'marker' in dep and not Marker(dep['marker']).evaluate(WINDOWS):
                continue
            if dep.get('version', installed[child][0]) != installed[child][0]:
                raise ValueError(f'Lock mismatch: {name} -> {child}')
            queue.extend((child, e) for e in ['', *dep.get('extra', [])])
    return selected


def keep_python(path):
    parts = path.split('/')
    if '__pycache__' in parts or path.endswith(('.pdb', '.pyc')):
        return False
    if parts[0] == 'DLLs':
        return path.endswith(('.dll', '.pyd')) and not parts[-1].startswith(('_test', '_ctypes_test'))
    if parts[0] == 'Lib':
        # Keep importable stdlib source and resources, including pkgutil, codecs,
        # venv/zipfile/ensurepip, Tcl/Tk and all native non-test stdlib extensions.
        return parts[1] not in {'site-packages', 'test', 'idlelib', 'turtledemo'}
    return parts[0] == 'tcl' or path in {'python.exe', 'pythonw.exe', 'python3.exe', 'python314.dll',
                                       'python3.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'}


def wheel_files(archive, dist, info):
    record = archive.read(info + '/RECORD').decode()
    for row in csv.reader(io.StringIO(record)):
        path = posixpath.normpath(SITE + row[0])
        if not path.startswith(SITE):
            # Pip entry-point launchers encode build-machine paths and are never
            # called. External runtime data/DLLs must not be silently discarded.
            if path.startswith(VENV + 'Scripts/') and path.endswith(('.py', '.exe')):
                continue
            if path == VENV + 'COPYING':
                yield path
                continue
            raise ValueError(f'Unclassified out-of-site RECORD file: {path}')
        rel = path[len(SITE):]
        if dist == 'hermes-agent' and rel == '__editable__.hermes_agent-0.0.0.pth':
            # Existing bundle relocator replaced setuptools' editable hook.
            yield SITE + 'hermes-agent.pth'
            continue
        parts = rel.lower().split('/')
        if '__pycache__' in parts or rel.endswith(('.pyc', '.pdb')):
            continue
        if dist == 'pywin32' and ('test' in parts or 'demos' in parts or parts[0] in {
                'pythonwin', 'isapi', 'adodbapi', 'pywin32.chm'}):
            continue
        yield path


def measure(archive, paths):
    infos = [archive.getinfo(path) for path in paths]
    return dict(files=len(infos), raw_bytes=sum(i.file_size for i in infos),
                rc1_compressed_bytes=sum(i.compress_size for i in infos))


def manifest(archive, added):
    chosen = locked_closure(archive, added)
    files = {i.filename for i in archive.infolist() if i.filename.startswith(PY)
             and not i.is_dir() and keep_python(i.filename[len(PY):])}
    report = {'cpython': measure(archive, files)}
    venv = {VENV + 'COPYING', VENV + 'pyvenv.cfg'}
    dists = {}
    for dist, (version, info) in sorted(chosen.items()):
        paths = set(wheel_files(archive, dist, info))
        dists[dist] = dict(version=version, **measure(archive, paths))
        venv.update(paths)
    report['venv'] = measure(archive, venv)
    files.update(venv)
    # PYTHONPATH alone doesn't run pywin32.pth. Anchor to the pinned interpreter,
    # not cwd, a user site, or the stale CI home in the original venv/pyvenv.cfg.
    generated = {PY + 'Lib/site-packages/workbench_runtime.pth':
                 "import os, site, sys; site.addsitedir(os.path.join(sys.base_prefix, '..', '..', 'venv', 'Lib', 'site-packages'))\n"}
    return dict(schema=1, source_sha256=RC1, retain=sorted(files), generated=generated,
                accounting=report, distributions=dists, omitted_core=sorted(OMIT_CORE - set(chosen)),
                explicit_additions=sorted(set(added) | EXTRA_ROOTS))


def emit(archive, result, dest):
    with zipfile.ZipFile(dest, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for path in sorted(result['retain'] + list(result['generated'])):
            data = result['generated'][path].encode() if path in result['generated'] else archive.read(path)
            # Fixed metadata for deterministic output and no inherited path flags.
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3  # Use the same ZIP creator attributes on Windows build hosts.
            out.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--zip', type=Path)
    parser.add_argument('--add', action='append', default=[], type=canonicalize_name)
    args = parser.parse_args()
    if args.manifest.resolve() == args.source.resolve() or (args.zip and args.zip.resolve() == args.manifest.resolve()):
        parser.error('Source, manifest and component must be distinct')
    with args.source.open('rb') as src:
        if hashlib.file_digest(src, 'sha256').hexdigest() != RC1:
            parser.error('Expected exact WebSlim RC1 input')
        with zipfile.ZipFile(src) as archive:
            result = manifest(archive, args.add)
            args.manifest.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
            if args.zip:
                emit(archive, result, args.zip)
                print(f'Component ZIP: {args.zip.stat().st_size} bytes')
    print(json.dumps(result['accounting'], indent=2))


if __name__ == '__main__':
    main()
