"""Prepare a win32-x64 employee payload from the verified upstream Windows dependencies.

Run with Python 3.13+ from the v2 checkout. The three platform-independent products
are the outputs of scripts/build/{tui,web,webapp}.mjs, built from this checkout.
The output must be a new directory. It becomes visible only after validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build.agent import plant_surfaces, write_metadata
from scripts.build.inputs import project_entries, validate_frontends
from scripts.build.launchers import render_wrapper
from scripts.bundles.payload import INERT_SNAPSHOT_DIRS, employee_windows_facts, snapshot, verify_employee_windows_tools
from scripts.workbench.windows_portable import x64_pe

UPSTREAM_SHA = '78a654302ee354bc34bd76d753deba9222cd4e0288f90803bbe81782a30b7097'
UPSTREAM_REF = '93dd2a4efb0709ceac09969b85d306e768b53815'
PREFIX = 'app/resources/agent-payload/'
LOCKS = ('pyproject.toml', 'uv.lock', 'pm/pyproject.toml', 'pm/uv.lock', 'pm/lock.json')
DEPENDENCIES = {'tools', 'venv', 'pm-runtime', 'uv-cache'}


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_launcher(path: Path, entry: str, runtime: dict) -> None:
    x64_pe(path)
    # A distlib launcher is a relocatable PE stub, a shebang and a ZIP with
    # its Python entrypoint. Reuse it only if both still match today's contract.
    shebang = '<launcher_dir>\\..\\' + runtime['storePython'].replace('/', '\\')
    if shebang.encode() not in path.read_bytes():
        raise ValueError(f'Launcher uses a different interpreter: {path}')
    expected = render_wrapper(entry, '../' + runtime['repoDir'], '../' + runtime['sitePackages'])
    with zipfile.ZipFile(path) as launcher:
        actual = launcher.read('__main__.py').decode('utf-8-sig').replace('\r\n', '\n')
    if actual.strip() != expected.strip():
        raise ValueError(f'Launcher template or entrypoint has changed: {path}')


def copy_dependencies(source: zipfile.ZipFile, work: Path, commands: dict[str, str]) -> None:
    facts, omitted = employee_windows_facts(source.read(PREFIX + 'tools/facts.json'))
    for item in source.infolist():
        if item.is_dir() or not item.filename.startswith(PREFIX):
            continue
        # OPC escapes literal '+' (and other characters) in ZIP part names.
        # Decode exactly once, using URI path semantics, never form semantics.
        relative = PurePosixPath(unquote(item.filename[len(PREFIX):], errors='strict'))
        if relative.is_absolute() or '..' in relative.parts or '\\' in str(relative) or ':' in str(relative):
            raise ValueError(f'Invalid MSIX part: {item.filename}')
        if relative.parts[0] not in DEPENDENCIES and str(relative) not in (*commands.values(), 'enabled-features.json'):
            continue
        if relative.parts[0] == 'tools' and relative.parts[1] in omitted:
            continue
        path = work / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative.as_posix() == 'tools/facts.json':
            path.write_bytes(facts)
            continue
        with source.open(item) as src, path.open('xb') as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
    verify_employee_windows_tools(work)


def materialize(package: Path, work: Path, products: dict[str, Path]) -> dict:
    ref = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, timeout=60).strip()
    with zipfile.ZipFile(package) as source:
        old = json.loads(source.read(PREFIX + 'manifest.json'))
        if old['target'] != 'win32-x64' or old['ref'] != UPSTREAM_REF or old['repo'] != 'hermes-agent':
            raise ValueError('Unexpected upstream manifest')
        for lock in LOCKS:
            if source.read(PREFIX + 'hermes-agent/' + lock) != (ROOT / lock).read_bytes():
                raise ValueError(f'The prepared Windows dependencies do not match {lock}')
        runtime = dict(old['runtime'])
        repo = work / runtime['repoDir']
        entries = project_entries(ROOT / 'pyproject.toml')
        commands = {name: f'bin/{name}.exe' for name in entries}
        copy_dependencies(source, work, commands)
    x64_pe(work / runtime['storePython'])
    marker = json.loads((work / 'pm-runtime/pm-runtime.json').read_text())
    if (work / 'pm-runtime' / marker['python']).resolve() != (work / runtime['storePython']).resolve():
        raise ValueError('PM and agent interpreters differ')
    for required in (work / runtime['sitePackages'], work / 'pm-runtime' / marker['sitePackages'], work / 'uv-cache'):
        if not required.is_dir():
            raise ValueError(f'Missing prepared directory: {required}')
    for name, entry in entries.items():
        verify_launcher(work / commands[name], entry, runtime)

    # The official dependency package includes unchecked-hash bytecode. Never
    # overlay new .py onto that application tree: build it into a fresh path.
    os.environ['WORKBENCH_WINDOWS_BUILD'] = '1'
    snapshot(ROOT, ref, repo, exclude=INERT_SNAPSHOT_DIRS)
    for name in LOCKS:
        if (repo / name).read_bytes() != (ROOT / name).read_bytes():
            raise ValueError(f'The selected Git revision differs from the worktree in {name}')
    for name in ('hermes_cli/inventory.py', 'hermes_cli/runtime_provider.py'):
        if digest(repo / name) != digest(ROOT / name):
            raise ValueError(f'Employee module mismatch: {name}')
    plant_surfaces(repo, products)
    write_metadata(repo / 'pyproject.toml', repo)
    # Browser surfaces are static, so these replacements do not touch their JS
    # entrypoints. Source-build receipts contain host paths and no longer apply.
    webapp = repo / 'apps/desktop/dist-webapp'
    for name in ('apple-touch-icon.png', 'nous-girl.png', 'nous-girl-dark.png'):
        shutil.copyfile(ROOT / 'enterprise-workbench/branding/ajazz.png', webapp / name)
    shutil.copyfile(ROOT / 'enterprise-workbench/branding/ajazz.ico', repo / 'hermes_cli/web_dist/favicon.ico')
    for surface in (repo / 'hermes_cli/tui_dist', repo / 'hermes_cli/web_dist', webapp):
        (surface / 'hermes-build.json').unlink(missing_ok=True)
        (surface / '.hermes-product').unlink(missing_ok=True)
    if next(repo.rglob('*.pyc'), None) is not None:
        raise ValueError('Unexpected precompiled application code')
    site = work / runtime['sitePackages']
    (site / 'hermes-agent.pth').write_text(Path(os.path.relpath(repo, site)).as_posix() + '\n', encoding='utf-8')
    runtime['commands'] = commands
    manifest = {**old, 'ref': ref, 'runtime': runtime, 'launchers': list(commands)}
    (work / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--products', required=True, type=Path, help='Parent of freshly built tui/, web/ and webapp/')
    parser.add_argument('--out', type=Path, default=ROOT / 'apps/desktop/build/agent-payload')
    args = parser.parse_args()
    products = {name: args.products.resolve() / name for name in ('tui', 'web', 'webapp')}
    validate_frontends(products)
    if args.out.exists():
        raise FileExistsError(args.out)
    if digest(args.package) != UPSTREAM_SHA:
        raise ValueError('Upstream MSIX SHA-256 mismatch')
    print('Verified upstream Windows x64 dependency package', flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.employee-x64-', dir=args.out.parent) as scratch:
        working = Path(scratch) / 'agent-payload'
        working.mkdir()
        manifest = materialize(args.package, working, products)
        working.rename(args.out)
    print(f"Prepared {manifest['target']} at {args.out} from checkout {manifest['ref']}", flush=True)


if __name__ == '__main__':
    main()
