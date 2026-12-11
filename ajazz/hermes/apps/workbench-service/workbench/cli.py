"""Run with docker compose exec api python -m workbench.cli assign|unassign NAME."""
import argparse
import asyncio

from .store import Store


def main():
    parser = argparse.ArgumentParser(description='Change skills for this local validation edition only')
    parser.add_argument('action', choices=['assign', 'unassign'])
    parser.add_argument('name')
    args = parser.parse_args()
    async def apply():
        store = Store.configured()
        try:
            await store.change(args.name, enable=args.action == 'assign')
        finally:
            await store.engine.dispose()

    try:
        asyncio.run(apply())
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
