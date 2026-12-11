"""Local operator entry point. Never creates a profile or edits its configuration."""
import argparse
import os
from pathlib import Path
import secrets
import stat
import subprocess


def binding() -> dict[str, str]:
    root = Path(os.getenv('WORKBENCH_ROOT', str(Path.home() / 'Library/Application Support/Hermes Validation')))
    if not root.is_absolute() or root.resolve(strict=True) != root or root in {Path('/'), Path.home()}:
        raise ValueError('Expected a real, absolute, dedicated edition root')
    # Refuse to let Docker implicitly create directories, follow host symlinks, or publish into an unrelated home.
    for rel in ('hermes/profiles/validation', 'skills', 'files'):
        path = root / rel
        if path.resolve(strict=True) != path or not path.is_dir():
            raise ValueError(f'Expected a native validation directory at {path}')
    config = root / 'hermes/profiles/validation/config.yaml'
    if config.is_symlink() or not config.is_file():
        raise ValueError('Initialize the native validation profile first')
    bundle = root / 'bundle'
    bundle.mkdir(mode=0o700, exist_ok=True)
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError('Expected a real bundle directory')
    secret = root / '.workbench-db-password'
    try:
        fd = os.open(secret, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, 'w') as stream:
            stream.write(secrets.token_hex(32))
    info = secret.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Expected a private employee-owned regular database secret (0600)')
    password = secret.read_text()
    if len(password) != 64 or not all(c in '0123456789abcdef' for c in password):
        raise ValueError('Unexpected database secret; refusing to replace it')
    return dict(WORKBENCH_ROOT=str(root), WORKBENCH_DB_PASSWORD=password,
                WORKBENCH_UID=str(os.getuid()), WORKBENCH_GID=str(os.getgid()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('up', 'down', 'status', 'assign', 'unassign'):
        command = commands.add_parser(name)
        if name in {'assign', 'unassign'}:
            command.add_argument('name')
    args = parser.parse_args()
    try:
        env = dict(os.environ, **binding())
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    # An invalid formerly-assigned bundle may stop API startup. The offline CLI can still revoke it.
    cli = ['run', '--rm', '--no-deps', '-T', 'api', 'python', '-m', 'workbench.cli']
    action = {'up': ['up', '-d', '--build', '--wait'], 'down': ['down'], 'status': ['ps'],
              'assign': cli + ['assign', getattr(args, 'name', '')],
              'unassign': cli + ['unassign', getattr(args, 'name', '')]}[args.command]
    directory = Path(__file__).resolve().parent
    raise SystemExit(subprocess.call(['docker', 'compose', '-f', str(directory / 'compose.yaml'), *action],
                                     cwd=directory, env=env))


if __name__ == '__main__':
    main()
