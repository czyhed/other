import argparse
import os
from pathlib import Path
import stat
from uuid import UUID

from .config import Settings
from .store import MAX_SKILL_BYTES, Store


def skill_text(path):
    if path.name != 'SKILL.md':
        raise ValueError('expected a SKILL.md file')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError('expected a regular file')
        data = file.read(MAX_SKILL_BYTES + 1)
    if len(data) > MAX_SKILL_BYTES:
        raise ValueError('skill exceeds size limit')
    return data.decode('utf-8')


def dispatch(argv, store, settings):
    parser = argparse.ArgumentParser(description='Enterprise Workbench operator CLI')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init-db')
    commands.add_parser('prune')
    enroll = commands.add_parser('enroll')
    enroll.add_argument('union_id')
    enroll.add_argument('display_name')
    commands.add_parser('remove-employee').add_argument('union_id')
    for command in ('assign', 'revoke'):
        sub = commands.add_parser(command)
        sub.add_argument('workspace_id', type=UUID)
        sub.add_argument('name')
        if command == 'assign':
            sub.add_argument('file', type=Path)
    args = parser.parse_args(argv)
    store.check_realm(settings, initialize=args.command == 'init-db')
    if args.command == 'enroll':
        print(store.enroll(args.union_id, args.display_name))
    elif args.command == 'remove-employee':
        store.remove_employee(args.union_id)
    elif args.command == 'assign':
        store.assign(str(args.workspace_id), args.name, skill_text(args.file))
    elif args.command == 'revoke':
        store.revoke(str(args.workspace_id), args.name)
    elif args.command == 'prune':
        store.prune()


def main():
    from .database import Database

    db = Database.from_env()
    try:
        dispatch(None, Store(db), Settings.from_env())
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
    finally:
        db.engine.dispose()


if __name__ == '__main__':
    main()
