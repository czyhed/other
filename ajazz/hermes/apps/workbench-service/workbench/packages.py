"""A projection contains links, never copies. Only the operator curates the bundle."""
import os
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import yaml


class PackageError(ValueError):
    pass


def check_name(name: str) -> None:
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64 or name in {'venv', 'site-packages'}:
        raise PackageError('Expected a direct skill package name (lowercase letters, digits and hyphens)')


@dataclass(frozen=True)
class Packages:
    bundle: Path
    skills: Path

    def document(self, name: str) -> str:
        check_name(name)
        # Open each untrusted component without following links. O_NONBLOCK avoids blocking on a FIFO.
        directory = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        try:
            with ExitStack() as stack:
                root = os.open(self.bundle, directory)
                stack.callback(os.close, root)
                package = os.open(name, directory, dir_fd=root)
                stack.callback(os.close, package)
                doc = os.open('SKILL.md', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=package)
                with os.fdopen(doc, 'rb') as stream:
                    info = os.fstat(doc)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise PackageError('SKILL.md must be a regular, unlinked file')
                    content = stream.read(512 * 1024 + 1)
                    if len(content) > 512 * 1024:
                        raise PackageError('SKILL.md exceeds 512 KiB')
                    return content.decode('utf-8')
        except (OSError, UnicodeError) as exc:
            raise PackageError('SKILL.md is missing, unreadable, linked, or not UTF-8') from exc

    def validate(self, name: str) -> str:
        content = self.document(name)
        parts = re.split(r'^---[ \t]*\r?$', content, maxsplit=2, flags=re.MULTILINE)
        if len(parts) != 3 or parts[0] or not parts[2].strip():
            raise PackageError('Expected YAML frontmatter followed by skill instructions')
        try:
            meta = yaml.safe_load(parts[1])
        except yaml.YAMLError as exc:
            raise PackageError('Invalid SKILL.md frontmatter') from exc
        if not isinstance(meta, dict) or meta.get('name') != name or not isinstance(meta.get('description'), str) or not meta['description'].strip():
            raise PackageError('Package directory must match the skill name and have a description')
        package = self.bundle / name
        for entry in package.rglob('*'):
            info = entry.lstat()
            nested_skill = entry.name == 'SKILL.md' and entry.parent != package
            if nested_skill or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
                raise PackageError('Nested skills, links and special files are not approved package contents')
        return meta['description'].strip()

    def target(self, name: str) -> Path:
        check_name(name)
        # Same relative layout on the host (where Hermes runs) and in the container.
        return Path('..', self.bundle.name, name)

    def linked(self, name: str) -> bool:
        expected = self.target(name)
        dest = self.skills / name
        return dest.is_symlink() and dest.readlink() == expected

    def enable(self, name: str) -> None:
        expected = self.target(name)
        try:
            (self.skills / name).symlink_to(expected, target_is_directory=True)
        except FileExistsError as exc:
            if not self.linked(name):
                raise PackageError('Projection path occupied; refusing to replace it') from exc

    def disable(self, name: str) -> None:
        check_name(name)
        dest = self.skills / name
        if self.linked(name):
            dest.unlink()
        elif os.path.lexists(dest):
            raise PackageError('Projection path changed; refusing to remove it')
