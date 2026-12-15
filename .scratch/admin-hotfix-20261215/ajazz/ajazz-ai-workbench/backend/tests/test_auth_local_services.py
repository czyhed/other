"""Opt in with disposable loopback services. Each test owns a random enterprise."""

import asyncio
import base64
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from ajazz_workbench.api.routes import workbench_auth as auth
from ajazz_workbench.config import Settings
from ajazz_workbench.dingtalk import (
    ProviderDenied,
    ProviderUnavailable,
    VerifiedDepartment,
    VerifiedEmployee,
)
from ajazz_workbench.main import api, app
from ajazz_workbench.models import Department, Employee, EmploymentStatus, EnterpriseIdentity
from ajazz_workbench.repositories.roster import ensure_employee
from redis.asyncio import Redis
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.fixture
async def services(monkeypatch):
    db_url, redis_url = os.getenv("ROSTER_TEST_DATABASE_URL"), os.getenv("AUTH_TEST_REDIS_URL")
    if not db_url or not redis_url:
        pytest.skip("Set disposable loopback ROSTER_TEST_DATABASE_URL and AUTH_TEST_REDIS_URL")
    assert all(urlsplit(url).hostname == "127.0.0.1" for url in (db_url, redis_url))
    engine = create_async_engine(db_url)
    redis = Redis.from_url(redis_url, decode_responses=True)
    corp = "scan-test-" + uuid4().hex
    settings = Settings(_env_file=None, dingtalk_corp_id=corp)

    class OfflineProvider:
        def authorization_url(self, state):
            return "https://provider.invalid/?state=" + state

        async def employee_identity(self, code):
            if code == "external":
                raise ProviderDenied()
            if code == "unavailable":
                raise ProviderUnavailable()
            return VerifiedEmployee(
                "other-corp" if code == "foreign" else corp,
                "union-id",
                "扫码员工",
                VerifiedDepartment("901", "质检部") if code == "with-department" else None,
            )

    async def database():
        async with AsyncSession(engine) as session:
            yield session

    for dep, replacement in [
        (auth.get_settings, lambda: settings),
        (auth.get_redis_client, lambda: redis),
        (auth.get_db_session, database),
        (auth.get_provider, OfflineProvider),
    ]:
        monkeypatch.setitem(api.dependency_overrides, dep, replacement)
    try:
        yield engine, corp
    finally:
        # Delete only this fixture's rows, in FK order. Each Redis key has a TTL.
        try:
            async with AsyncSession(engine) as session:
                for model in (EnterpriseIdentity, Employee, Department):
                    await session.execute(delete(model).where(model.enterprise_id == corp))
                await session.commit()
        finally:
            await redis.aclose()
            await engine.dispose()


def browser():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://backend.invalid/api/workbench/"
    )


async def scan(client, code="internal"):
    verifier, state = "x" * 43, uuid4().hex
    redirect = "http://127.0.0.1:54321/callback"
    start = await client.get(
        "auth/authorize",
        params={
            "state": state,
            "redirect_uri": redirect,
            "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("="),
        },
    )
    (server_state,) = parse_qs(urlsplit(start.headers["location"]).query)["state"]
    end = await client.get("auth/callback", params={"state": server_state, "authCode": code})
    values = parse_qs(urlsplit(end.headers["location"]).query)
    if "error" in values:
        return values["error"][0]
    return {
        "code": values["code"][0],
        "state": state,
        "redirect_uri": redirect,
        "code_verifier": verifier,
    }


async def scan_profile(client, code="internal"):
    exchange = await client.post("auth/exchange", json=await scan(client, code))
    assert exchange.status_code == 200
    headers = {"Authorization": "Bearer " + exchange.json()["access_token"]}
    response = await client.get("me", headers=headers)
    assert response.status_code == 200
    return response.json()


async def test_concurrent_new_employee_scans_share_verified_department_and_workspace(services):
    async with browser() as a, browser() as b:
        first, second = await asyncio.gather(
            scan_profile(a, "with-department"), scan_profile(b, "with-department")
        )
        # A later scan without reliable department data still reads the saved assignment.
        assert await scan_profile(a) == first == second
    assert (first["name"], first["department"]) == ("扫码员工", "质检部")
    assert first["id"] == first["workspace_id"]


@pytest.mark.parametrize("verified_before", [False, True])
async def test_verified_scan_fills_existing_pending_department_without_renaming(
    services, verified_before
):
    engine, corp = services
    async with AsyncSession(engine) as session:
        pending, _ = await ensure_employee(
            session, enterprise_id=corp, stable_user_id="union-id", name="名册姓名",
            verified=verified_before,
        )
        await session.commit()
    async with browser() as client:
        profile = await scan_profile(client, "with-department")
    assert (profile["id"], profile["name"], profile["department"]) == (
        str(pending.employee_id), "名册姓名", "质检部",
    )


async def test_scan_waiting_for_admin_transfer_preserves_the_committed_department(services):
    engine, corp = services
    async with browser() as client, AsyncSession(engine) as admin:
        pending, _ = await ensure_employee(
            admin, enterprise_id=corp, stable_user_id="union-id", name="名册姓名",
            verified=True,
        )
        destination = Department(enterprise_id=corp, external_id="manual", name="人工指定")
        admin.add(destination)
        await admin.flush()
        destination_id = destination.id
        await admin.commit()

        # Leave the same UPDATE as an admin transfer uncommitted while the callback arrives.
        employee = await admin.get(Employee, pending.employee_id)
        employee.department_id = destination_id
        await admin.flush()
        callback = asyncio.create_task(scan(client, "with-department"))
        try:
            async with asyncio.timeout(5):
                while not callback.done():
                    if await admin.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted "
                        "AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
                    )):
                        break
                    await asyncio.sleep(0.01)
            assert not callback.done(), "scan must wait for the in-flight department write"
            await admin.commit()
            result = await asyncio.wait_for(callback, 5)
        finally:
            if not callback.done():
                callback.cancel()
                await asyncio.gather(callback, return_exceptions=True)

        for grant in (result, await scan(client, "with-department")):
            assert isinstance(grant, dict), grant
            exchange = await client.post("auth/exchange", json=grant)
            assert exchange.status_code == 200
            headers = {"Authorization": "Bearer " + exchange.json()["access_token"]}
            profile = (await client.get("me", headers=headers)).json()
            assert (profile["id"], profile["department"]) == (
                str(pending.employee_id), "人工指定",
            )


@pytest.mark.parametrize("setup", ["empty", "admin-first", "concurrent-admin"])
async def test_two_scans_share_workspace_and_only_one_exchange_wins(services, setup):
    engine, corp = services

    async def admin_create():
        async with AsyncSession(engine) as session:
            dept = Department(enterprise_id=corp, external_id="team", name="正式部门")
            session.add(dept)
            await session.flush()
            entry, created = await ensure_employee(
                session,
                enterprise_id=corp,
                stable_user_id="union-id",
                name="管理员维护",
                department_id=dept.id,
            )
            await session.commit()
            return entry, created

    admin_entry = await admin_create() if setup == "admin-first" else None
    async with browser() as a, browser() as b:
        if setup == "concurrent-admin":
            first, second, admin_entry = await asyncio.gather(scan(a), scan(b), admin_create())
        else:
            first, second = await asyncio.gather(scan(a), scan(b))
        responses = await asyncio.gather(*(a.post("auth/exchange", json=first) for _ in range(8)))
        assert sorted(r.status_code for r in responses) == [200] + [400] * 7
        (token,) = (r.json()["access_token"] for r in responses if r.status_code == 200)
        headers = {"Authorization": "Bearer " + token}
        profile = (await a.get("me", headers=headers)).json()
        second_token = (await b.post("auth/exchange", json=second)).json()["access_token"]
        assert (
            await b.get("me", headers={"Authorization": "Bearer " + second_token})
        ).json() == profile
        assert profile["id"] == profile["workspace_id"]
        assert (profile["name"], profile["department"]) == (
            ("管理员维护", "正式部门") if admin_entry and admin_entry[1] else ("扫码员工", "待分配")
        )
        if admin_entry:
            assert profile["id"] == str(admin_entry[0].employee_id)
        async with AsyncSession(engine) as session:
            for model in (Employee, EnterpriseIdentity):
                assert (
                    await session.scalar(
                        select(func.count()).select_from(model).where(model.enterprise_id == corp)
                    )
                    == 1
                )
            employee = (
                await session.scalars(select(Employee).where(Employee.enterprise_id == corp))
            ).one()
            for status in (EmploymentStatus.SUSPENDED, EmploymentStatus.DISABLED):
                employee.status = status
                await session.commit()
                assert (await a.get("me", headers=headers)).status_code == 403
                assert await scan(a) == "access_denied"


async def test_unverified_identity_or_profile_fails_without_database_writes(services):
    engine, corp = services
    async with browser() as client:
        for code, error in [
            ("external", "access_denied"),
            ("foreign", "access_denied"),
            ("unavailable", "service_unavailable"),
        ]:
            assert await scan(client, code) == error
    async with AsyncSession(engine) as session:
        for model in (EnterpriseIdentity, Employee, Department):
            assert not (
                await session.execute(select(model).where(model.enterprise_id == corp))
            ).first()


@pytest.fixture
def magpie():
    calls = []
    catalog = [
        {
            "object": "model",
            "id": "fixture/employee-chat",
            "display_name": "隔离测试模型",
            "provider_api_key": "synthetic-field-that-must-not-be-projected",
            "modalities": {"input": ["text", "image"], "output": ["text"]},
        },
        {"object": "model", "id": "fixture/other-chat", "display_name": "另一个模型"},
    ]

    probe = {"valid_completion": True}

    class MagpieHandler(BaseHTTPRequestHandler):
        def reply(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            calls.append((self.command, self.path, self.headers.get("Authorization")))
            self.reply({"object": "list", "data": catalog})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.command, self.path, self.headers.get("Authorization"), body))
            if not probe["valid_completion"]:
                self.reply(
                    {"object": "chat.completion", "choices": [{}], "detail": "synthetic-secret"}
                )
                return
            self.reply(
                {
                    "id": "chatcmpl-isolated",
                    **({"usage": probe["usage"]} if "usage" in probe else {}),
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "synthetic upstream output",
                            },
                            "finish_reason": probe.get("finish_reason", "stop"),
                        }
                    ],
                }
            )

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), MagpieHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", catalog, calls, probe
        finally:
            server.shutdown()
            thread.join()


async def employee_session(client):
    exchange = await client.post("auth/exchange", json=await scan(client))
    assert exchange.status_code == 200
    headers = {"Authorization": "Bearer " + exchange.json()["access_token"]}
    employee = await client.get("me", headers=headers)
    assert employee.status_code == 200
    return headers, employee.json()["id"]


def configure_test_policy(monkeypatch, corp, origin, employee_id, *, app_env="test"):
    settings = Settings(
        _env_file=None,
        app_env=app_env,
        dingtalk_corp_id=corp,
        magpie_test_policy={
            "origin": origin,
            "gateway_key": "magpie-synthetic-workbench",
            "version": "test-2026-01",
            "employee_models": {employee_id: ["fixture/employee-chat"]},
        },
    )
    monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: settings)


async def test_reverified_identity_does_not_restore_old_session(services):
    engine, corp = services
    async with browser() as client:
        desktop, _ = await employee_session(client)
        async with AsyncSession(engine) as db:
            identity = await db.scalar(select(EnterpriseIdentity).where(EnterpriseIdentity.enterprise_id == corp))
            identity.verified_at = None
            await db.commit()
        assert (await client.post("auth/heartbeat", headers=desktop, json={"inference_token": None})).status_code == 401
        await employee_session(client)
        assert (await client.get("me", headers=desktop)).status_code == 401


async def test_employee_sees_only_their_authorized_magpie_models(services, magpie, monkeypatch):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        response = await client.get("me", headers=headers)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json().get("model_policy") == {
        "version": "test-2026-01",
        "gateway_status": "test-only",
        "models": [
            {
                "id": "fixture/employee-chat",
                "display_name": "隔离测试模型",
                "capabilities": {"text": True, "image": True, "streaming": True},
            }
        ],
    }
    assert calls == [("GET", "/v1/models", "Bearer magpie-synthetic-workbench")]


async def test_employee_cannot_call_a_model_outside_their_grants(services, magpie, monkeypatch):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/other-chat"}
        )

    assert response.status_code == 403
    assert response.json() == {"error": "model_not_authorized"}
    assert not any(call[0] == "POST" for call in calls)


async def test_visible_model_removed_by_magpie_is_denied_before_dispatch(
    services, magpie, monkeypatch
):
    _, corp = services
    origin, catalog, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        profile = (await client.get("me", headers=headers)).json()
        assert profile["model_policy"]["gateway_status"] == "test-only"

        catalog.pop(0)
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
        )
        assert response.status_code == 403
        profile = (await client.get("me", headers=headers)).json()
        assert profile["model_policy"] == {
            "gateway_status": "no-access",
            "version": "test-2026-01",
            "models": [],
        }
    assert [call[0] for call in calls] == ["GET", "GET", "GET"]


@pytest.mark.parametrize("change", ["missing", "suspended", "disabled", "signed-out", "anonymous"])
async def test_model_test_checks_current_roster_and_session(services, magpie, monkeypatch, change):
    engine, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        if change == "signed-out":
            assert (await client.post("auth/logout", headers=headers)).status_code == 204
        elif change != "anonymous":
            async with AsyncSession(engine) as db:
                if change == "missing":
                    await db.execute(
                        delete(EnterpriseIdentity).where(EnterpriseIdentity.enterprise_id == corp)
                    )
                else:
                    employee = await db.scalar(
                        select(Employee).where(Employee.enterprise_id == corp)
                    )
                    employee.status = EmploymentStatus(change)
                await db.commit()
        if change == "anonymous":
            headers = {}
        denied = 403 if change in {"suspended", "disabled"} else 401
        assert (await client.get("me", headers=headers)).status_code == denied
        assert (
            await client.post(
                "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
            )
        ).status_code == denied
    assert calls == []


async def test_employee_does_not_inherit_another_employees_grants(services, magpie, monkeypatch):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, _ = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, str(uuid4()))
        profile = (await client.get("me", headers=headers)).json()
        assert profile["model_policy"]["models"] == []
        assert profile["model_policy"]["gateway_status"] == "no-access"
        assert (
            await client.post(
                "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
            )
        ).status_code == 403
    assert calls == []


async def test_model_test_configuration_is_ignored_in_production(services, magpie, monkeypatch):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id, app_env="production")
        profile = (await client.get("me", headers=headers)).json()
        assert profile["model_policy"] == {
            "gateway_status": "unconfigured",
            "version": None,
            "models": [],
        }
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
        )
        assert response.status_code == 404
    assert calls == []


async def test_unknown_magpie_policy_cannot_dispatch(services, magpie, monkeypatch):
    _, corp = services
    origin, catalog, calls, _ = magpie
    catalog.append({"id": "fixture/employee-chat", "display_name": "Ambiguous duplicate"})
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        profile = (await client.get("me", headers=headers)).json()
        assert profile["model_policy"] == {
            "gateway_status": "unavailable",
            "version": "test-2026-01",
            "models": [],
        }
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
        )
        assert response.status_code == 503
    assert [call[0] for call in calls] == ["GET", "GET"]


async def test_model_test_accepts_no_employee_content_or_routing_overrides(
    services, magpie, monkeypatch
):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        response = await client.post(
            "model-test",
            headers=headers,
            json={"model_id": "fixture/employee-chat", "prompt": "synthetic private input"},
        )
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_request"}
    assert calls == []


async def test_malformed_magpie_completion_is_not_a_success(services, magpie, monkeypatch):
    _, corp = services
    origin, _, _, probe = magpie
    probe["valid_completion"] = False
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
        )
    assert response.status_code == 503
    assert response.json() == {"error": "model_test_unavailable"}


async def test_employee_can_run_an_isolated_magpie_probe(services, magpie, monkeypatch):
    _, corp = services
    origin, _, calls, _ = magpie
    async with browser() as client:
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        response = await client.post(
            "model-test", headers=headers, json={"model_id": "fixture/employee-chat"}
        )

    assert response.status_code == 200
    assert response.json() == {
        "status": "test-completed",
        "model_id": "fixture/employee-chat",
        "policy_version": "test-2026-01",
    }
    assert calls == [
        ("GET", "/v1/models", "Bearer magpie-synthetic-workbench"),
        (
            "POST",
            "/v1/chat/completions",
            "Bearer magpie-synthetic-workbench",
            {
                "model": "fixture/employee-chat",
                "messages": [{"role": "user", "content": "Isolated AJAZZ model policy test"}],
                "stream": False,
                "max_tokens": 1,
            },
        ),
    ]
