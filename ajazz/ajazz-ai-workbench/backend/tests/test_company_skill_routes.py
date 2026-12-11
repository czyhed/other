"""HTTP seams on a dedicated migrated PostgreSQL fixture, no shared services."""

import base64
import hashlib
import os
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from ajazz_admin.api.dependencies import AdminPolicy, AdminSession, current_admin
from ajazz_workbench.api.routes.workbench_auth import current_employee
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.db import get_db_session
from ajazz_workbench.main import api
from ajazz_workbench.models import CompanySkillRelease, Department, EmploymentStatus
from ajazz_workbench.repositories.roster import RosterEntry
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from test_company_skills import package


@pytest.fixture
async def deployment(monkeypatch):
    url = os.getenv("CAPS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("CAPS_TEST_DATABASE_URL must point to own migrated disposable PostgreSQL")
    engine = create_async_engine(url)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        enterprise = f"caps-{uuid4()}"
        dept = Department(enterprise_id=enterprise, external_id="one", name="一部")
        other = Department(enterprise_id=enterprise, external_id="two", name="二部")
        db.add_all([dept, other])
        await db.flush()
        content = package()
        row = CompanySkillRelease(
            id=uuid4(),
            enterprise_id=enterprise,
            skill_name="report-helper",
            description="Prepare a report",
            version="1.0.0",
            department_ids=[str(dept.id)],
            status="published",
            content=content,
            sha256=hashlib.sha256(content).hexdigest(),
            signature="fixture-not-crypto",
            signing_key_id="fixture",
            public_key="fixture",
            size_bytes=len(content),
            published_at=datetime.now(UTC),
        )
        db.add(row)
        await db.flush()

        async def session():
            yield db

        admin = AdminSession(
            AdminPolicy(
                enterprise, "https://admin.invalid", "fixture", b"", b"", "fixture", "fixture"
            ),
            "key",
            "a" * 43,
        )
        employee = RosterEntry(uuid4(), "员工", EmploymentStatus.ACTIVE, dept.id, dept.name, True)
        monkeypatch.setitem(api.dependency_overrides, get_db_session, session)
        monkeypatch.setitem(
            api.dependency_overrides,
            get_settings,
            lambda: Settings(_env_file=None, dingtalk_corp_id=enterprise),
        )
        monkeypatch.setitem(api.dependency_overrides, current_admin, lambda: admin)
        monkeypatch.setitem(api.dependency_overrides, current_employee, lambda: employee)
        # Routes may commit. Keep this fixture's namespace unique and remove on exit.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="https://admin.invalid"
        ) as http:
            yield http, row, employee, other, db, monkeypatch
        from sqlalchemy import delete

        await db.rollback()
        await db.execute(
            delete(CompanySkillRelease).where(CompanySkillRelease.enterprise_id == enterprise)
        )
        await db.execute(delete(Department).where(Department.enterprise_id == enterprise))
        await db.commit()
    await engine.dispose()


async def test_authorized_employee_downloads_native_package_and_departments_are_rechecked(
    deployment,
):
    http, row, employee, other, _db, monkeypatch = deployment
    catalog = await http.get("/api/workbench/skills")
    assert catalog.status_code == 200
    assert [item["id"] for item in catalog.json()["items"]] == [str(row.id)]
    result = await http.get(f"/api/workbench/skills/{row.id}/download")
    assert result.status_code == 200 and result.content == row.content
    transferred = RosterEntry(
        employee.employee_id, employee.employee_name, employee.status, other.id, other.name, True
    )
    monkeypatch.setitem(api.dependency_overrides, current_employee, lambda: transferred)
    assert (await http.get("/api/workbench/skills")).json() == {"items": []}
    assert (await http.get(f"/api/workbench/skills/{row.id}/download")).status_code == 404


async def test_catalog_reads_metadata_and_download_fetches_only_requested_package(deployment):
    from sqlalchemy import event, inspect

    http, row, _, other, db, _ = deployment
    second = CompanySkillRelease(
        **{k: v for k, v in vars(row).items() if not k.startswith("_")},
    )
    second.id, second.version = uuid4(), "1.1.0"
    other_department = CompanySkillRelease(
        **{k: v for k, v in vars(row).items() if not k.startswith("_")},
    )
    other_department.id, other_department.version = uuid4(), "2.0.0"
    other_department.department_ids = [str(other.id)]
    db.add_all([second, other_department])
    await db.flush()
    wanted, also_visible, outside = row.id, second.id, other_department.id
    db.expunge_all()
    reads = []

    def record_read(session, instance):
        if isinstance(instance, CompanySkillRelease):
            reads.append((instance.id, "content" not in inspect(instance).unloaded))

    event.listen(db.sync_session, "loaded_as_persistent", record_read)
    try:
        catalog = await http.get("/api/workbench/skills")
        assert catalog.status_code == 200
        assert {item["id"] for item in catalog.json()["items"]} == {str(wanted), str(also_visible)}
        assert set(reads) == {(wanted, False), (also_visible, False)}
        reads.clear()
        assert (await http.get(f"/api/workbench/skills/{wanted}/download")).status_code == 200
        assert reads == [(wanted, True)]
        reads.clear()
        assert (await http.get(f"/api/workbench/skills/{outside}/download")).status_code == 404
        assert reads == []
    finally:
        event.remove(db.sync_session, "loaded_as_persistent", record_read)


async def test_withdraw_requires_origin_csrf_and_revokes_download(deployment):
    http, row, *_ = deployment
    path = f"/api/admin/skills/{row.id}/withdraw"
    assert (await http.post(path)).status_code == 403
    assert (await http.post(path, headers={"Origin": "https://admin.invalid"})).status_code == 403
    response = await http.post(
        path, headers={"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43}
    )
    assert response.status_code == 200 and response.json()["status"] == "withdrawn"
    admin_catalog = await http.get("/api/admin/skills")
    assert admin_catalog.status_code == 200 and admin_catalog.json()["items"] == [response.json()]
    assert (await http.get("/api/workbench/skills")).json() == {"items": []}
    assert (await http.get(f"/api/workbench/skills/{row.id}/download")).status_code == 404
    assert (
        await http.post(path, headers={"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43})
    ).status_code == 200


async def test_publish_returns_unavailable_without_signing_configuration(deployment, monkeypatch):
    monkeypatch.delenv("AJAZZ_COMPANY_SKILL_SIGNING_KEY", raising=False)
    http, row, *_ = deployment
    response = await http.post(
        "/api/admin/skills",
        json={
            "version": "2.0.0",
            "department_ids": row.department_ids,
            "package_base64": base64.b64encode(package()).decode(),
        },
        headers={"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43},
    )
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "skill_signing_not_configured"}}


@pytest.fixture
def signing_key(monkeypatch):
    crypto = pytest.importorskip(
        "cryptography.hazmat.primitives.asymmetric.ed25519",
        reason="cryptography installation not authorized in worker environment",
    )
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    key = crypto.Ed25519PrivateKey.generate()
    monkeypatch.setenv(
        "AJAZZ_COMPANY_SKILL_SIGNING_KEY",
        base64.b64encode(
            key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        ).decode(),
    )
    return key


async def test_skill_routes_enforce_enterprise_scope(deployment, signing_key):
    http, row, _, _, _, monkeypatch = deployment
    foreign_enterprise = f"caps-{uuid4()}"
    admin = api.dependency_overrides[current_admin]()
    monkeypatch.setitem(
        api.dependency_overrides,
        current_admin,
        lambda: replace(admin, policy=replace(admin.policy, enterprise=foreign_enterprise)),
    )
    monkeypatch.setitem(
        api.dependency_overrides,
        get_settings,
        lambda: Settings(_env_file=None, dingtalk_corp_id=foreign_enterprise),
    )
    headers = {"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43}
    assert (await http.get("/api/admin/skills")).json() == {"items": []}
    assert (await http.get("/api/workbench/skills")).json() == {"items": []}
    assert (await http.get(f"/api/workbench/skills/{row.id}/download")).status_code == 404
    assert (
        await http.post(f"/api/admin/skills/{row.id}/withdraw", headers=headers)
    ).status_code == 404
    response = await http.post(
        "/api/admin/skills",
        json={
            "version": "2.0.0",
            "department_ids": row.department_ids,
            "package_base64": base64.b64encode(package()).decode(),
        },
        headers=headers,
    )
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found"}}


async def test_publish_signs_native_package_and_version_cannot_be_replaced(deployment, signing_key):
    http, row, *_ = deployment
    body = {
        "version": "2.0.0",
        "department_ids": row.department_ids,
        "package_base64": base64.b64encode(package()).decode(),
    }
    headers = {"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43}
    response = await http.post("/api/admin/skills", json=body, headers=headers)
    assert response.status_code == 201
    result = response.json()
    descriptor = {
        key: result[key]
        for key in [
            "department_ids",
            "enterprise_id",
            "id",
            "sha256",
            "size_bytes",
            "skill_name",
            "version",
        ]
    }
    import json

    signing_key.public_key().verify(
        base64.b64decode(result["signature"]),
        json.dumps(descriptor, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(),
    )
    assert (await http.post("/api/admin/skills", json=body, headers=headers)).status_code == 409


async def test_database_prevents_rewriting_a_published_version(deployment):
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    _http, row, _employee, _other, db, _monkeypatch = deployment
    with pytest.raises(DBAPIError, match="immutable company skill release"):
        async with db.begin_nested():
            await db.execute(
                update(CompanySkillRelease)
                .where(CompanySkillRelease.id == row.id)
                .values(version="forged")
            )
