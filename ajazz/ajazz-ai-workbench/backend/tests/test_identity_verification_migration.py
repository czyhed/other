"""Check the migration against populated PostgreSQL tables, never the app schema."""

import os
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


async def test_existing_identity_keeps_its_owner_and_starts_unverified():
    url = os.getenv("ROSTER_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires a disposable local PostgreSQL database")
    assert make_url(url).host in {"localhost", "127.0.0.1", "::1"}
    versions = Path(__file__).resolve().parents[1] / "migrations" / "versions"

    def check(conn):
        # All DDL and data are in a new schema in a transaction rolled back on exit.
        schema = "migration_fixture_" + uuid4().hex
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        with Operations.context(MigrationContext.configure(conn)):

            def migration(name):
                spec = spec_from_file_location(name, versions / f"{name}.py")
                module = module_from_spec(spec)
                spec.loader.exec_module(module)
                return module

            migration("0001_roster_identity").upgrade()
            dept, employee = uuid4(), uuid4()
            conn.execute(
                text("INSERT INTO departments VALUES (:id,'tenant','dept','Test')"), {"id": dept}
            )
            conn.execute(
                text("INSERT INTO employees VALUES (:id,'tenant',:dept,'Test','disabled')"),
                {"id": employee, "dept": dept},
            )
            conn.execute(
                text("INSERT INTO enterprise_identities VALUES ('dingtalk','tenant','u',:id)"),
                {"id": employee},
            )
            second = migration("0002_identity_verification")
            for pass_number in range(2):
                second.upgrade()
                assert conn.execute(
                    text(
                        "SELECT employee_id, verified_at, status FROM enterprise_identities "
                        "JOIN employees ON employee_id = employees.id"
                    )
                ).one() == (employee, None, "disabled")
                if pass_number == 0:
                    second.downgrade()
                    assert (
                        conn.scalar(text("SELECT employee_id FROM enterprise_identities"))
                        == employee
                    )

    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(check)
    finally:
        await engine.dispose()
