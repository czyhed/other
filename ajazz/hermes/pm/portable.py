"""First-use restoration of release-pinned components in a marked employee ZIP.

Only action paths may start the restorer. A receipt selects its original PM fact
in memory; the shipped lite facts stay true before restoration and never need
concurrent rewrites. Other distributions use the normal PM store and resolver.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from pm import paths
from pm.package import InstallError

_NATIVE = frozenset({'chromium', 'ffmpeg', 'git', 'gh', 'bws', 'node', 'npm', 'pnpm', 'cua-driver'})


def _verified(path: Path, digest: str) -> bytes:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise InstallError('portable', 'component metadata differs from this release', 're-extract the lite ZIP')
    return data


@dataclass(frozen=True)
class Portable:
    parts: Path
    store: Path
    python: Path
    site: Path
    catalog_digest: str
    restore_digest: str
    original: dict

    @staticmethod
    def windows_abi() -> tuple[str, str]:
        """The PM target and PEP 508 machine of this release's interpreter."""
        from hermes_platform.host.facts import process_arch

        # _distribution only accepts the win32-x64 release. A foreign interpreter
        # must not acquire its binary identity from some other install's manifest.
        if process_arch() != 'amd64':
            raise InstallError('portable', 'the win32-x64 release requires an x64 interpreter')
        return 'win32-x64', 'AMD64'

    def complete(self, name: str) -> bool:
        try:
            return (self.parts / 'receipts' / (name + '.sha256')).read_bytes() == (self.catalog_digest + '\n').encode()
        except FileNotFoundError:
            return False

    def restore(self, component: str) -> None:
        from pm.install import lazy_installs_allowed

        if not lazy_installs_allowed():
            raise InstallError(component, 'automatic installation disabled by security policy')
        helper = self.parts / 'restore.py'
        _verified(helper, self.restore_digest)
        # No profile, grant, proxy credentials, query, or media is supplied to the downloader.
        env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP') if k in os.environ}
        command = [self.python, '-I', '-S', '-B', helper, 'install', component]
        result = subprocess.run(command, cwd=self.parts, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800)
        if result.returncode or not self.complete(component):
            raise InstallError(component, 'verified component could not be restored',
                               'configure the matching full ZIP or component source and retry')

    def ensure_extra(self, extra: str) -> None:
        from pm.environments import refuse_dependency_change, selected_venv
        from pm.extras import available, declined_extras

        refuse_dependency_change()
        extras = self.original['venv']['extras']
        if extra not in extras:
            raise InstallError(extra, 'not included in the full employee release')
        if set(extras) & declined_extras():
            raise InstallError(extra, 'the Python component includes an explicitly declined extra')
        if (selected_venv(paths.repo_root()).resolve() != self.store.parent / 'venv'
                or not any(Path(p).resolve() == self.site for p in sys.path if p)):
            raise InstallError(extra, 'current process is not using the employee payload environment')
        self.restore('python-extras')
        importlib.invalidate_caches()
        if not available(extra):
            raise InstallError(extra, 'component restored but this process cannot load the feature', 'restart the workbench')

    def ensure_native(self, name: str) -> None:
        from pm.install import is_installed
        from pm.registry import walk

        for package in walk([name]):
            if is_installed(package.name):
                continue
            if package.name not in _NATIVE or package.name not in self.original:
                raise InstallError(package.name, 'no on-demand component in the employee release')
            self.restore(package.name)
            if not is_installed(package.name):
                raise InstallError(package.name, 'restored tool does not match the active package lock')

    def facts(self, shipped):
        if shipped.path.parent != self.store:
            return shipped
        for name in _NATIVE | {'python', 'venv'}:
            component = {'python': 'python-full', 'venv': 'python-extras'}.get(name, name)
            if name in self.original and self.complete(component):
                shipped = shipped.selected(name, self.original[name])
        return shipped


@lru_cache(maxsize=4)
def _distribution(project: Path) -> Portable | None:
    payload = project.parent
    if (project.name, payload.name, payload.parent.name) != ('hermes-agent', 'agent-payload', 'resources'):
        return None
    try:
        raw = json.loads((payload / 'manifest.json').read_bytes())
    except FileNotFoundError:
        return None
    if raw.get('edition') != 'employee-lite':
        return None
    if (raw.get('target'), raw.get('repo'), raw.get('store'), raw.get('venv')) != ('win32-x64', 'hermes-agent', 'tools', 'venv'):
        raise InstallError('portable', 'unsupported employee payload layout')
    parts = payload.parent.parent / 'portable-components'
    if parts.resolve() != parts or any(not re.fullmatch('[0-9a-f]{64}', str(raw.get(key, ''))) for key in
            ('componentCatalogSha256', 'componentRestoreSha256', 'componentFactsSha256', 'fullPythonTreeDigest')):
        raise InstallError('portable', 'invalid employee component manifest')
    store = payload / 'tools'
    python = (payload / raw['runtime']['storePython']).resolve()
    if not python.is_relative_to(store) or python.name != 'python.exe':
        raise InstallError('portable', 'invalid bundled interpreter')
    original = json.loads(_verified(parts / 'rc1-facts.json', raw['componentFactsSha256']))['packages']
    # Even after full restoration the portable launcher's site bootstrap remains.
    original['python']['digest'] = raw['fullPythonTreeDigest']
    return Portable(parts, store, python, payload / 'venv/Lib/site-packages', raw['componentCatalogSha256'],
                    raw['componentRestoreSha256'], original)


def distribution() -> Portable | None:
    return _distribution(paths.repo_root())
