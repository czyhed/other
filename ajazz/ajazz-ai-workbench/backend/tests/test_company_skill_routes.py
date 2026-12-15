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
from ajazz_workbench.cache import create_redis_client, get_redis_client
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.db import get_db_session
from ajazz_workbench.main import api
from ajazz_workbench.models import CompanySkillRelease, Department, EmploymentStatus
from ajazz_workbench.models.company_skill import CompanySkillSubmission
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
        # This fixture bypasses the app lifespan. The audit-disabled route only needs a client handle.
        async with (
            create_redis_client() as cache,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api), base_url="https://admin.invalid"
            ) as http,
        ):
            monkeypatch.setitem(api.dependency_overrides, get_redis_client, lambda: cache)
            yield http, row, employee, other, db, monkeypatch
        from sqlalchemy import delete

        await db.rollback()
        await db.execute(
            delete(CompanySkillSubmission).where(CompanySkillSubmission.enterprise_id == enterprise)
        )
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


ADMIN = "/api/admin/skills"
SUBMISSIONS = ADMIN + "/submissions"
EMP = "/api/workbench/skills/submissions"
HEADERS = {"Origin": "https://admin.invalid", "X-CSRF-Token": "a" * 43}


def upload(version="2.0.0"):
    return {"version": version, "package_base64": base64.b64encode(package()).decode()}


async def approve(http, path):
    for step in ("content-review", "security-review"):
        assert (
            await http.post(path + "/" + step, headers=HEADERS, json={"passed": True})
        ).status_code == 200


async def submit_and_review(admin, headers, body):
    submitted = await admin.post("skills", headers=headers, json=body)
    assert submitted.status_code == 201 and submitted.json()["release_id"] is None
    path = "skills/submissions/" + submitted.json()["id"]
    reviewed = []
    for step in ("content-review", "security-review"):
        response = await admin.post(path + "/" + step, headers=headers, json={"passed": True})
        assert response.status_code == 200
        reviewed.append(response)
    return path, submitted, *reviewed


async def publish_reviewed(admin, headers, body):
    path, *_ = await submit_and_review(admin, headers, body)
    response = await admin.post(
        path + "/publish", headers=headers, json={"department_ids": body["department_ids"]}
    )
    assert response.status_code == 200
    return response


async def test_pending_employee_and_admin_submissions(deployment):
    http, legacy, employee, _, _, monkeypatch = deployment
    mine = await http.post(EMP, json=upload())
    assert mine.status_code == 201
    body = mine.json()
    assert set(body) == {
        "id",
        "skill_name",
        "description",
        "version",
        "status",
        "size_bytes",
        "sha256",
        "submitted_at",
        "content_passed",
        "security_passed",
        "rejection_reason",
        "release_id",
    }
    assert body["status"] == "pending" and body["security_passed"] is body["content_passed"] is None
    other = await http.post(
        ADMIN, headers=HEADERS, json=upload() | {"department_ids": legacy.department_ids}
    )
    assert other.status_code == 201 and other.json()["status"] == "pending"
    assert (await http.get(EMP)).json()["items"] == [body]
    assert len((await http.get(SUBMISSIONS)).json()["items"]) == 2
    assert [r["id"] for r in (await http.get(ADMIN)).json()["items"]] == [str(legacy.id)]
    path = SUBMISSIONS + "/" + body["id"]
    archive = await http.get(path + "/package")
    assert (
        archive.status_code == 200 and hashlib.sha256(archive.content).hexdigest() == body["sha256"]
    )
    assert archive.headers["content-disposition"].startswith("attachment;")
    assert archive.headers["x-content-type-options"] == "nosniff"
    assert (
        await http.post(path + "/reject", headers=HEADERS, json={"reason": "  "})
    ).status_code == 422
    refused = await http.post(path + "/reject", headers=HEADERS, json={"reason": "Needs revision"})
    assert refused.status_code == 200 and refused.json()["status"] == "rejected"
    assert (await http.get(path + "/package")).status_code == 404
    assert (await http.get(EMP)).json()["items"][0]["rejection_reason"] == "Needs revision"
    monkeypatch.setitem(
        api.dependency_overrides, current_employee, lambda: replace(employee, employee_id=uuid4())
    )
    assert (await http.get(EMP)).json()["items"] == []


async def test_publish_returns_unavailable_without_signing_configuration(deployment, monkeypatch):
    monkeypatch.delenv("AJAZZ_COMPANY_SKILL_SIGNING_KEY", raising=False)
    http, row, *_ = deployment
    pending = (await http.post(ADMIN, headers=HEADERS, json=upload())).json()
    path = SUBMISSIONS + "/" + pending["id"]
    await approve(http, path)
    response = await http.post(
        path + "/publish", headers=HEADERS, json={"department_ids": row.department_ids}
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
    submitted = await http.post(ADMIN, headers=headers, json=upload())
    path = SUBMISSIONS + "/" + submitted.json()["id"]
    await approve(http, path)
    response = await http.post(
        path + "/publish", headers=headers, json={"department_ids": row.department_ids}
    )
    assert response.status_code == 404


async def test_publish_signs_native_package_and_version_cannot_be_replaced(deployment, signing_key):
    http, row, *_ = deployment
    body = upload()
    audience = {"department_ids": row.department_ids}
    response = await http.post(EMP, json=body)
    assert response.status_code == 201
    path = SUBMISSIONS + "/" + response.json()["id"]
    assert (
        await http.post(path + "/content-review", headers=HEADERS, json={"passed": True})
    ).status_code == 200
    assert (await http.post(path + "/publish", headers=HEADERS, json=audience)).status_code == 409
    assert (
        await http.post(path + "/security-review", headers=HEADERS, json={"passed": False})
    ).status_code == 200
    assert (await http.post(path + "/publish", headers=HEADERS, json=audience)).status_code == 409
    await approve(http, path)
    published = await http.post(path + "/publish", headers=HEADERS, json=audience)
    assert published.status_code == 200 and published.json()["status"] == "published"
    rid = published.json()["release_id"]
    assert (await http.get(path + "/package")).status_code == 404
    assert (await http.get(f"/api/workbench/skills/{rid}/download")).content == base64.b64decode(
        body["package_base64"]
    )
    result = next(r for r in (await http.get(ADMIN)).json()["items"] if r["id"] == rid)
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
    duplicate = (await http.post(EMP, json=body)).json()
    duplicate_path = SUBMISSIONS + "/" + duplicate["id"]
    assert duplicate["content_passed"] is duplicate["security_passed"] is None
    await approve(http, duplicate_path)
    assert (
        await http.post(duplicate_path + "/publish", headers=HEADERS, json=audience)
    ).status_code == 409
    assert (await http.post(f"{ADMIN}/{rid}/withdraw", headers=HEADERS)).status_code == 200
    assert {r["status"] for r in (await http.get(EMP)).json()["items"]} == {"pending", "withdrawn"}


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


async def test_staged_bytes_are_immutable_and_erased_on_rejection(deployment):
    from uuid import UUID

    from sqlalchemy import select, update
    from sqlalchemy.exc import DBAPIError

    http, _, _, _, db, _ = deployment
    submitted = (await http.post(EMP, json=upload())).json()
    resource = UUID(submitted["id"])
    with pytest.raises(DBAPIError, match="immutable skill submission"):
        async with db.begin_nested():
            await db.execute(
                update(CompanySkillSubmission)
                .where(CompanySkillSubmission.id == resource)
                .values(content=b"replacement")
            )
    path = SUBMISSIONS + "/" + str(resource)
    assert (
        await http.post(path + "/reject", headers=HEADERS, json={"reason": "Revision required"})
    ).status_code == 200
    assert (
        await db.execute(
            select(CompanySkillSubmission.content).where(CompanySkillSubmission.id == resource)
        )
    ).one() == (None,)
