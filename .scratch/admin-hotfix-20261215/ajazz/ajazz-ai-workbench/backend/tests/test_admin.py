"""Admin and employee credentials never cross domains. Service tests opt into disposable DB/Redis."""

import hashlib
import logging
import os
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from ajazz_workbench.api.routes import workbench_auth
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.db import get_db_session
from ajazz_workbench.dingtalk import VerifiedDepartment, VerifiedEmployee
from ajazz_workbench.main import api, app
from ajazz_workbench.models import AdminAccount, Department, Employee, EmploymentStatus
from ajazz_workbench.repositories import roster
from redis.asyncio import Redis
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_auth_local_services import scan_profile

ORIGIN = "https://admin.invalid"
URL = ORIGIN + "/api/admin/"
USER = "roster-operator"
PASSWORD = "test-only-passphrase"
SALT = secrets.token_bytes(16)
DK = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), SALT, 600_000)
HASH = f"pbkdf2_sha256$600000${SALT.hex()}${DK.hex()}"


def settings(corp, **patch):
    defaults = {
        "dingtalk_corp_id": corp,
        "admin_enterprise_id": corp,
        "admin_superuser_username": USER,
        "admin_superuser_password_hash": HASH,
        "admin_origin": ORIGIN,
        "dingtalk_app_key": "test",
        "dingtalk_app_secret": "test",
        "dingtalk_callback_url": ORIGIN + "/api/workbench/auth/callback",
    }
    return Settings(_env_file=None, **(defaults | patch))


def configured(value):
    return lambda: value


def client(peer="127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 123)), base_url=URL)


async def login(http, *, password=PASSWORD, origin=ORIGIN, username=USER):
    return await http.post(
        "auth/login", headers={"Origin": origin}, json={"username": username, "password": password}
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"admin_superuser_username": ""},
        {"admin_superuser_password_hash": ""},
        {"admin_superuser_password_hash": PASSWORD},
        {"admin_enterprise_id": "other"},
        {"admin_origin": "http://admin.invalid"},
    ],
)
async def test_unconfigured_deployment_never_accepts_login_or_roster(monkeypatch, patch):
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: settings("unit", **patch))
    monkeypatch.setitem(api.dependency_overrides, get_redis_client, object)
    async with client() as http:
        result = await login(http)
        assert (
            result.status_code == 503 and result.json()["error"]["code"] == "admin_not_configured"
        )
        assert PASSWORD not in result.text and "set-cookie" not in result.headers
        assert (await http.get("employees")).status_code == 503


async def test_employee_bearer_and_browser_binding_are_not_admin_credentials(monkeypatch):
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: settings("unit"))
    monkeypatch.setitem(api.dependency_overrides, get_redis_client, object)
    async with client() as http:
        http.headers.update(
            {"Authorization": "Bearer desktop-only", "Cookie": "__Host-workbench-oauth=employee"}
        )
        for path in ["auth/me", "employees", "departments"]:
            result = await http.get(path)
            assert result.status_code == 401
            assert result.headers["cache-control"] == "no-store"


@pytest.fixture
async def deployment(monkeypatch):
    db_url, redis_url = os.getenv("ROSTER_TEST_DATABASE_URL"), os.getenv("AUTH_TEST_REDIS_URL")
    if not db_url or not redis_url:
        pytest.skip("Requires disposable migrated PostgreSQL and Redis on loopback")
    assert all(urlsplit(url).hostname == "127.0.0.1" for url in (db_url, redis_url))
    from ajazz_workbench.models import EnterpriseIdentity

    corp, other = uuid4().hex, uuid4().hex
    cfg = settings(corp)
    redis = Redis.from_url(redis_url, decode_responses=True)
    engine = create_async_engine(db_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def db():
        async with sessions() as session:
            yield session

    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: cfg)
    monkeypatch.setitem(api.dependency_overrides, get_redis_client, lambda: redis)
    monkeypatch.setitem(api.dependency_overrides, get_db_session, db)
    try:
        yield cfg, other, sessions
    finally:
        async with sessions.begin() as session:
            for model in (AdminAccount, EnterpriseIdentity, Employee, Department):
                await session.execute(delete(model).where(model.enterprise_id.in_([corp, other])))
        await redis.aclose()
        await engine.dispose()


async def test_workbench_scan_appears_in_the_admin_roster_and_keeps_manual_transfer(
    deployment, monkeypatch
):
    cfg, other, sessions = deployment
    cfg = cfg.model_copy(update={"app_env": "production"})
    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(cfg))
    async with sessions.begin() as db:
        # Only the company and external ID identify the mapping, even across a rename.
        mapped = Department(enterprise_id=cfg.dingtalk_corp_id, external_id="901", name="原质检部")
        same_name = Department(enterprise_id=cfg.dingtalk_corp_id, external_id="902", name="质检部")
        manual = Department(enterprise_id=cfg.dingtalk_corp_id, external_id="manual", name="客服部")
        foreign = Department(enterprise_id=other, external_id="901", name="外企部门")
        db.add_all([same_name, mapped, manual, foreign])
        await db.flush()

    department = VerifiedDepartment("901", "质检部")

    class OfflineDirectory:
        def authorization_url(self, state):
            return "https://directory.invalid/?state=" + state

        async def employee_identity(self, code):
            return VerifiedEmployee(
                cfg.dingtalk_corp_id, "stable-test-employee", "扫码验收员工", department,
            )

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, OfflineDirectory)
    async with client() as admin, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN + "/api/workbench/"
    ) as desktop:
        auth = await login(admin)
        assert auth.status_code == 200
        assert (await admin.get("employees")).json() == {"items": [], "total": 0}
        first = await scan_profile(desktop)
        refreshed = (await admin.get("employees")).json()
        assert refreshed["total"] == 1
        (employee,) = refreshed["items"]
        assert employee["id"] == first["id"] == first["workspace_id"]
        assert (employee["department_id"], employee["department"], employee["verification_status"]) == (
            str(mapped.id), "质检部", "verified",
        )

        department = VerifiedDepartment("901", "质量管理部")
        assert await scan_profile(desktop) == first | {"department": "质量管理部"}
        assert (await admin.get("employees")).json()["items"] == [
            employee | {"department": "质量管理部"}
        ]

        change = await admin.patch(
            "employees/" + employee["id"],
            headers={"Origin": ORIGIN, "X-CSRF-Token": auth.json()["csrf_token"]},
            json={"department_id": str(manual.id)},
        )
        assert change.status_code == 200
        expected = employee | {"department_id": str(manual.id), "department": "客服部"}
        assert change.json() == expected
        assert await scan_profile(desktop) == first | {"department": "客服部"}

        department = VerifiedDepartment("903", "未映射部门")
        assert await scan_profile(desktop) == first | {"department": "客服部"}
        assert (await admin.get("employees")).json() == {"items": [expected], "total": 1}
        departments = (await admin.get("departments")).json()["items"]
        assert {row["id"]: row["name"] for row in departments} == {
            str(mapped.id): "质量管理部", str(same_name.id): "质检部", str(manual.id): "客服部",
        }

    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(other)))
    async with client() as other_admin:
        assert (await login(other_admin)).status_code == 200
        assert (await other_admin.get("departments")).json()["items"] == [
            {"id": str(foreign.id), "name": "外企部门", "source": "dingtalk"}
        ]


async def test_create_local_department_keeps_dingtalk_namesakes_and_members(deployment, monkeypatch):
    cfg, other, sessions = deployment
    async with sessions.begin() as db:
        mapped = Department(enterprise_id=cfg.dingtalk_corp_id, external_id="901", name="质检部")
        db.add(mapped)
        await db.flush()
        db.add(
            Employee(
                enterprise_id=cfg.dingtalk_corp_id,
                name="测试员工",
                status=EmploymentStatus.ACTIVE,
                department_id=mapped.id,
            )
        )

    async with client() as admin:
        auth = await login(admin)
        headers = {"Origin": ORIGIN, "X-CSRF-Token": auth.json()["csrf_token"]}
        before = (await admin.get("employees")).json()
        assert before["items"][0]["department_id"] == str(mapped.id)
        payload = {"name": " 质检部 "}
        denied = await admin.post("departments", json=payload, headers={"Origin": ORIGIN})
        assert denied.status_code == 403
        for invalid in [
            {"name": " "},
            {"name": "待分配"},
            {"name": "x" * 129},
            {"name": "x\ny"},
            payload | {"external_id": "901"},
            payload | {"enterprise_id": other},
        ]:
            assert (await admin.post("departments", json=invalid, headers=headers)).status_code == 422
        result = await admin.post("departments", json=payload, headers=headers)
        assert result.status_code == 201
        local = result.json()
        assert local == {"id": local["id"], "name": "质检部", "source": "local"}
        assert local["id"] != str(mapped.id)
        duplicate = await admin.post("departments", json={"name": "质检部"}, headers=headers)
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "department_name_conflict"
        items = (await admin.get("departments")).json()["items"]
        assert len(items) == 2 and local in items
        assert {"id": str(mapped.id), "name": "质检部", "source": "dingtalk"} in items
        assert (await admin.get("employees")).json() == before

    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(other)))
    async with client() as admin:
        auth = await login(admin)
        headers = {"Origin": ORIGIN, "X-CSRF-Token": auth.json()["csrf_token"]}
        assert (await admin.get("departments")).json() == {"items": []}
        assert (await admin.post("departments", json=payload, headers=headers)).status_code == 201


async def test_admin_session_csrf_revocation_and_logout(deployment, monkeypatch):
    cfg, _, _ = deployment
    async with client() as http:
        assert (await login(http, origin="https://elsewhere.invalid")).status_code == 403
        assert (
            await http.post("auth/login", json={"username": USER, "password": PASSWORD})
        ).status_code == 403
        assert (await login(http, password="wrong")).status_code == 401
        assert (await login(http, username="regular-admin")).status_code == 401
        good = await login(http)
        assert good.status_code == 200
        cookie = good.headers["set-cookie"]
        assert cookie.startswith("__Host-admin-session=")
        assert (
            all(s in cookie for s in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"))
            and "Domain=" not in cookie
        )
        token = good.json()["csrf_token"]
        me = await http.get("auth/me")
        assert me.status_code == 200
        session = me.json()
        assert set(session) == {"csrf_token", "role"}
        assert session["role"] == "superadmin"
        if session["csrf_token"] != token:
            pytest.fail("Session check returned a different CSRF token")
        for path, body in [
            ("auth/logout", None),
            ("employees", {"name": "test", "stable_user_id": "unit"}),
        ]:
            assert (await http.post(path, headers={"Origin": ORIGIN}, json=body)).status_code == 403
        headers = {"Origin": ORIGIN, "X-CSRF-Token": token}
        assert (
            await http.post(
                "auth/logout", headers=headers | {"Origin": "https://elsewhere.invalid"}
            )
        ).status_code == 403
        for patch in (
            {"admin_superuser_username": "another"},
            {"admin_superuser_password_hash": ""},
            {"admin_enterprise_id": "changed", "dingtalk_corp_id": "changed"},
        ):
            with monkeypatch.context() as changed:
                config = settings(cfg.admin_enterprise_id, **patch)
                changed.setitem(api.dependency_overrides, get_settings, configured(config))
                assert (await http.get("employees")).status_code in {401, 503}
        assert (await http.post("auth/logout", headers=headers)).status_code == 204
        assert (
            await http.get("auth/me", headers={"Cookie": cookie.split(";", 1)[0]})
        ).status_code == 401


async def test_admin_login_limit_cannot_be_reset_by_changing_input(deployment):
    async with client() as http:
        for n in range(5):
            http.headers["X-Forwarded-For"] = f"192.0.2.{n}"
            assert (await login(http, username=f"guess-{n}", password="invalid")).status_code == 401
        assert (await login(http)).status_code == 429


async def test_roster_contract_before_after(deployment, monkeypatch, caplog):
    cfg, other, sessions = deployment
    async with sessions.begin() as db:
        own = Department(enterprise_id=cfg.dingtalk_corp_id, external_id="a", name="本企业部门")
        foreign = Department(enterprise_id=other, external_id="a", name="不可见部门")
        db.add_all([own, foreign])
        await db.flush()
        hidden = Employee(
            enterprise_id=other,
            name="不可见员工",
            department_id=foreign.id,
            status=EmploymentStatus.ACTIVE,
        )
        db.add(hidden)
        await db.flush()

    # Pre-registration has no upstream dependency and must not confer verified identity.
    offline = settings(cfg.dingtalk_corp_id, dingtalk_app_key="", dingtalk_app_secret="")
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: offline)
    with caplog.at_level(logging.INFO, logger="uvicorn.error.admin.audit"):
        async with client() as http:
            result = await login(http)
            assert result.status_code == 200
            headers = {"Origin": ORIGIN, "X-CSRF-Token": result.json()["csrf_token"]}
            assert (await http.get("departments")).json() == {
                "items": [{"id": str(own.id), "name": own.name, "source": "unknown"}]
            }
            assert (await http.get("employees")).json() == {"items": [], "total": 0}

            async def create(uid, name, **extra):
                return await http.post(
                    "employees",
                    json={"stable_user_id": uid, "name": name, **extra},
                    headers=headers,
                )

            for extra in [
                {"verified": True},
                {"verification_status": "verified"},
                {"verified_at": None},
                {"enterprise_id": other},
            ]:
                assert (await create("test-stable-1", "不入日志姓名", **extra)).status_code == 422
            outside = await create("test-stable-1", "不入日志姓名", department_id=str(foreign.id))
            assert (outside.status_code, outside.json()) == (404, {"error": {"code": "not_found"}})
            assert (await http.get("employees")).json()["total"] == 0
            first = await create("test-stable-1", "不入日志姓名")
            assert first.status_code == 201
            employee = first.json()
            assert employee["department"] == "待分配" and employee["status"] == "active"
            assert employee["verification_status"] == "pending"
            assert set(employee) == {
                "id",
                "name",
                "department_id",
                "department",
                "status",
                "verification_status",
            }
            assert "set-cookie" not in first.headers
            assert (
                await http.patch(
                    "employees/" + employee["id"],
                    headers={"Origin": ORIGIN},
                    json={"status": "disabled"},
                )
            ).status_code == 403
            for eid, department, audit_object in [
                (str(hidden.id), own.id, "-"),
                (employee["id"], foreign.id, employee["id"]),
            ]:
                rejected = await http.patch(
                    "employees/" + eid,
                    json={"department_id": str(department), "status": "disabled"},
                    headers=headers,
                )
                assert (rejected.status_code, rejected.json()) == (
                    404, {"error": {"code": "not_found"}}
                )
                assert f"object={audit_object} result=404" in caplog.records[-1].getMessage()
            assert (await http.get("employees")).json() == {"items": [employee], "total": 1}
            update = await http.patch(
                "employees/" + employee["id"],
                json={"department_id": str(own.id), "status": "disabled"},
                headers=headers,
            )
            assert update.json() == employee | {
                "department_id": str(own.id),
                "department": own.name,
                "status": "disabled",
            }
            for invalid in (
                {},
                {"department_id": None},
                {"status": None},
                {"enterprise_id": other},
                {"verified": True},
                {"verification_status": "verified"},
                {"verified_at": None},
            ):
                assert (
                    await http.patch("employees/" + employee["id"], json=invalid, headers=headers)
                ).status_code == 422
            duplicate = await create("test-stable-1", "不同的名字")
            assert duplicate.status_code == 200 and duplicate.json() == update.json()
            duplicate_outside = await create(
                "test-stable-1", "不同的名字", department_id=str(foreign.id)
            )
            assert duplicate_outside.status_code == 404
            same_name = await create("test-stable-2", employee["name"], department_id=str(own.id))
            assert same_name.status_code == 201
            second = same_name.json()
            assert second["name"] == employee["name"] and second["id"] != employee["id"]
            pages = [
                (await http.get("employees", params={"page": n, "page_size": 1})).json()
                for n in (1, 2, 3)
            ]
            assert pages == [
                {"items": [entry], "total": 2}
                for entry in sorted([update.json(), second], key=lambda entry: entry["id"])
            ] + [{"items": [], "total": 2}]
            restored = await http.patch(
                "employees/" + employee["id"], json={"status": "active"}, headers=headers
            )
            assert restored.json() == update.json() | {
                "status": "active",
                "verification_status": "pending",
            }
            # Simulate the trusted callback's repository transaction, not a live scan.
            async with sessions.begin() as db:
                await roster.ensure_employee(
                    db,
                    enterprise_id=cfg.dingtalk_corp_id,
                    name="扫码姓名",
                    stable_user_id="test-stable-1",
                    verified=True,
                )
            verified = restored.json() | {"verification_status": "verified"}
            assert verified in (await http.get("employees")).json()["items"]
            assert (await create("test-stable-1", "重复预登记")).json() == verified
    assert any(
        record.name == "uvicorn.error.admin.audit"
        and "time=" in record.getMessage()
        and employee["id"] in record.getMessage()
        for record in caplog.records
    )
    assert all(
        value not in caplog.text
        for value in ["不入日志姓名", "test-stable-1", USER, PASSWORD, headers["X-CSRF-Token"]]
    )
