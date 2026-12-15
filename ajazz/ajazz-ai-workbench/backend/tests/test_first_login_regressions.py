"""First-login rollback and recovery with synthetic local data."""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from ajazz_admin.repositories.model_access import AdminModelAccessRepository
from ajazz_workbench.gateway_deployment import publish
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from test_admin_models import admin_models, writable_models
from test_auth_local_services import browser, scan
from test_first_login_model_group import (
    configure,
    create_group,
    employee_login,
    model_ids,
    preregister,
    synthetic_provider,
)
from test_model_access_runtime import A, B

__all__ = ["admin_models", "writable_models"]
DEFAULT_URL = "model-groups/first-login-default"


async def test_downgrade_cannot_discard_first_login_authority():
    url = os.getenv("ROSTER_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires a disposable local PostgreSQL database")
    assert make_url(url).host in {"localhost", "127.0.0.1", "::1"}
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "migrations"))
    revision = scripts.get_revision("0009_first_login_model_groups")

    def check(conn):
        # The outer transaction rolls back the entire fixture, including its schema.
        schema = "first_login_" + uuid4().hex
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        with Operations.context(MigrationContext.configure(conn)):
            for step in reversed(list(scripts.walk_revisions(head=revision.revision))):
                step.module.upgrade()
            ids = {"dept": uuid4(), "employee": uuid4(), "group_id": uuid4()}
            conn.execute(text("INSERT INTO departments VALUES (:dept,'tenant','d','Test')"), ids)
            conn.execute(
                text(
                    "INSERT INTO employees (id, enterprise_id, department_id, name, status) "
                    "VALUES (:employee,'tenant',:dept,'Test','active')"
                ),
                ids,
            )
            verified = conn.scalar(
                text(
                    "INSERT INTO enterprise_identities VALUES "
                    "('dingtalk','tenant','u',:employee,now()) RETURNING verified_at"
                ),
                ids,
            )
            conn.execute(
                text(
                    "INSERT INTO first_login_model_groups "
                    "(enterprise_id, employee_id, group_id, model_ids) "
                    "VALUES ('tenant',:employee,:group_id,'[\"test-model\"]')"
                ),
                ids,
            )
            for completed in (False, True):
                conn.execute(
                    text("UPDATE first_login_model_groups SET completed = :completed"),
                    {"completed": completed},
                )
                with pytest.raises(DBAPIError, match="first-login checkpoints"), conn.begin_nested():
                    revision.module.downgrade()

                assert conn.execute(
                    text(
                        "SELECT employee_id, verified_at, group_id, model_ids, completed "
                        "FROM enterprise_identities JOIN first_login_model_groups "
                        "USING (enterprise_id, employee_id)"
                    )
                ).one() == (ids["employee"], verified, ids["group_id"], ["test-model"], completed)

            conn.execute(text("DELETE FROM first_login_model_groups"))
            revision.module.downgrade()
            assert conn.scalar(text("SELECT to_regclass('first_login_model_groups')")) is None
            assert conn.scalar(text("SELECT verified_at FROM enterprise_identities")) == verified

    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(check)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("manual", [[], [B]])
async def test_published_employee_list_wins_on_first_verification(
    writable_models, monkeypatch, manual
):
    admin, headers, config, _, _, _, ledger, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    employee = await preregister(admin, headers, department, "published-list")
    path = config.gateway_deployment_file
    document = json.loads(path.read_text())
    document.update(version="published-list", employee_models={employee: manual})
    path.write_text(json.dumps(document))
    await publish(config, ledger, actor="fixture-operator")
    group = await create_group(admin, headers, "First login", A, B)
    await configure(admin, headers, group)

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "published-list")
        assert await model_ids(desktop, signed_in) == manual
    access = (await admin.get(f"employees/{employee}/model-access")).json()
    assert access["model_group_id"] is None
    assert access["effective_model_ids"] == manual


async def test_replay_commits_completion_of_the_persisted_selection(
    writable_models, services, monkeypatch
):
    admin, headers, _, _, _, _, ledger, prefix, _, department = writable_models
    engine, enterprise = services
    synthetic_provider(monkeypatch, enterprise)
    group = await create_group(admin, headers, "First login", B)
    await configure(admin, headers, group)
    employee = await preregister(admin, headers, department, "retry")

    async def checkpoint():
        # Read outside the login transaction so a missing completion commit is visible.
        async with engine.connect() as conn:
            return (
                await conn.execute(
                    text(
                        "SELECT group_id::text, model_ids, completed FROM first_login_model_groups "
                        "WHERE enterprise_id = :enterprise AND employee_id = :employee"
                    ),
                    {"enterprise": enterprise, "employee": employee},
                )
            ).one()

    audit = prefix + ":model-access:audit"
    async with browser() as desktop:
        await ledger.rename(audit, audit + ":saved")
        try:
            await ledger.set(audit, "synthetic audit failure")
            assert await scan(desktop, "retry") == "service_unavailable"
        finally:
            await ledger.rename(audit + ":saved", audit)
        assert await checkpoint() == (group, [B], False)
        await configure(admin, headers, None)
        signed_in = await employee_login(desktop, "retry")
        assert await checkpoint() == (group, [B], True)
        assert await model_ids(desktop, signed_in) == [B]


async def test_publish_after_validation_preserves_default_group_and_revision(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, _, ledger, *_ = writable_models
    original = await create_group(admin, headers, "Original", A)
    candidate = await create_group(admin, headers, "Candidate", B)
    before = await configure(admin, headers, original)
    save = AdminModelAccessRepository.save_first_login_default

    async def publish_then_save(repo, *args, **kwargs):
        path = config.gateway_deployment_file
        document = json.loads(path.read_text())
        path.write_text(json.dumps(document | {"version": "after-default-validation"}))
        await publish(config, ledger, actor="fixture-operator")
        return await save(repo, *args, **kwargs)

    monkeypatch.setattr(AdminModelAccessRepository, "save_first_login_default", publish_then_save)
    rejected = await admin.put(
        DEFAULT_URL,
        headers=headers,
        json={"expected_revision": before["revision"], "model_group_id": candidate},
    )
    assert rejected.status_code == 503, rejected.text
    assert rejected.json() == {"error": {"code": "model_access_unavailable"}}
    assert (await admin.get(DEFAULT_URL)).json() == before
