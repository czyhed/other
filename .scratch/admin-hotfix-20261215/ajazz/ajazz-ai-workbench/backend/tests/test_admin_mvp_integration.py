"""Follow one managed employee grant through native inference and admin reporting."""

import json
from datetime import UTC, datetime

import pytest
from ajazz_workbench.api.routes import workbench_auth
from ajazz_workbench.api.routes.employee_inference import public_alias
from ajazz_workbench.config import get_settings
from ajazz_workbench.contracts.usage import ScheduledUsagePrice
from ajazz_workbench.dingtalk import VerifiedDepartment, VerifiedEmployee
from ajazz_workbench.main import api
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.usage_projection import project_batch
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_admin_models import admin_models as admin_models  # noqa: PLC0414 -- pytest fixture
from test_admin_models import writable_models as writable_models  # noqa: PLC0414 -- pytest fixture
from test_admin_usage import get_json
from test_auth_local_services import employee_session, scan
from test_first_login_model_group import configure, create_group, employee_login, infer
from test_gateway_calls import call
from test_model_access_runtime import CHAT, MODEL_SESSION, A, B
from test_usage_capture import TOKENS
from test_usage_capture import usage_stream as usage_stream  # noqa: PLC0414 -- pytest fixture


@pytest.fixture
async def projection_sessions(services):
    engine, enterprise = services
    sessions = async_sessionmaker(engine)
    try:
        yield sessions
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(UsageCall).where(UsageCall.enterprise_id == enterprise))


async def test_first_scan_to_verified_roster_to_model_assignment(writable_models, monkeypatch):
    admin, csrf, config, desktop, _, _, _, _, _, department = writable_models

    class OfflineDirectory:
        def authorization_url(self, state):
            return "https://directory.invalid/?state=" + state

        async def employee_identity(self, code):
            return VerifiedEmployee(config.dingtalk_corp_id, "new-employee", "首次扫码员工")

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, OfflineDirectory)
    initial = await get_json(admin, "employees", {})
    _, employee = await employee_session(desktop)
    scanned = await get_json(admin, "employees", {})
    assert scanned["total"] == initial["total"] + 1
    (entry,) = [row for row in scanned["items"] if row["id"] == employee]
    assert entry["verification_status"] == "verified"
    assert entry["department"] == "待分配"

    moved = await admin.patch(
        f"employees/{employee}", headers=csrf, json={"department_id": department}
    )
    assert moved.status_code == 200, moved.text
    access_path = f"employees/{employee}/model-access"
    before = await get_json(admin, access_path, {})
    changed = await admin.put(
        access_path,
        headers=csrf,
        json={
            "mode": "custom",
            "model_ids": [B],
            "expected_revision": before["revision"],
            "expected_department_id": department,
        },
    )
    assert changed.status_code == 200, changed.text
    read_back = await get_json(admin, access_path, {})
    assert read_back["effective_model_ids"] == [B]

    desktop_headers, same_employee = await employee_session(desktop)
    assert same_employee == employee
    assert (await get_json(admin, "employees", {}))["total"] == scanned["total"]
    session = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert session.status_code == 200, session.text
    assert session.json()["models"] == [public_alias(B)]


@pytest.mark.parametrize("role", ["superadmin", "admin"])
async def test_admin_to_employee_call_to_usage(
    writable_models, magpie, usage_stream, projection_sessions, record_property, monkeypatch, role
):
    admin, csrf, config, desktop, desktop_headers, calls, redis, _, employee, department = (
        writable_models
    )
    if role == "admin":
        # Exercise the public account API and the same business chain with an ordinary session.
        monkeypatch.setitem(
            api.dependency_overrides, get_settings,
            lambda: config.model_copy(update={
                "admin_local_accounts_enabled": True,
                "admin_model_access_writes_enabled": True,
                "app_env": "test",
            }),
        )
        credential = {"username": "integration-operator", "password": "Local-only-integration-credential-2026!"}
        created = await admin.post("accounts", headers=csrf, json=credential)
        assert created.status_code == 201, created.text
        admin.cookies.clear()
        signed_in = await admin.post("auth/login", headers={"Origin": config.admin_origin}, json=credential)
        assert signed_in.status_code == 200, signed_in.text
        me = await get_json(admin, "auth/me", {})
        assert me["role"] == "admin"
        csrf = {"Origin": config.admin_origin, "X-CSRF-Token": me["csrf_token"]}
        assert (await admin.get("accounts")).status_code == 403
        assert (await admin.post("accounts", headers=csrf, json=credential)).status_code == 403

    ceiling = await get_json(admin, f"departments/{department}/model-access", {})
    assert B in ceiling["effective_model_ids"]
    initial = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert initial.status_code == 200
    assert initial.json()["models"] == [public_alias(A)]

    grant = await admin.put(
        f"employees/{employee}/model-access",
        headers=csrf,
        json={
            "mode": "custom",
            "model_ids": [B],
            "expected_revision": ceiling["revision"],
            "expected_department_id": department,
        },
    )
    assert grant.status_code == 200, grant.text
    assert grant.json()["effective_model_ids"] == [B]
    refreshed = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert refreshed.status_code == 200
    ticket = refreshed.json()
    assert ticket["models"] == [public_alias(B)]

    magpie[3]["usage"] = TOKENS
    start = datetime.now(UTC)
    reply = await desktop.post(
        CHAT,
        headers={"Authorization": "Bearer " + ticket["access_token"]},
        json={"model": ticket["model"], "messages": [{"role": "user", "content": "hello"}]},
    )
    end = datetime.now(UTC)
    assert reply.status_code == 200
    assert reply.json()["choices"][0]["message"]["content"] == "synthetic upstream output"
    dispatched_models = [entry[3]["model"] for entry in calls if entry[0] == "POST"]
    assert dispatched_models == [B]

    started, completed = await usage_stream()
    assert (started.status, completed.status) == ("started", "completed")
    assert started.call_id == completed.call_id
    call_id = str(completed.call_id)
    assert completed.usage_status == "confirmed" and completed.total_tokens == 8
    processed = await project_batch(
        redis, projection_sessions, config.admin_enterprise_id, consumer="admin-mvp-acceptance"
    )
    assert processed == 2

    scope = {"from": start.isoformat(), "to": end.isoformat(), "model_id": B}
    summary = await get_json(admin, "usage", scope | {"group_by": "employee"})
    (person,) = summary["items"]
    assert person["group_id"] == employee
    assert (person["dispatched_calls"], person["successful_calls"], person["confirmed_tokens"]) == (
        1,
        1,
        8,
    )
    detail = await get_json(
        admin, "calls", scope | {"employee_id": person["group_id"], "call_id": call_id}
    )
    (row,) = detail["items"]
    assert detail["total"] == 1 and row["call_id"] == call_id
    assert (row["employee_id"], row["department_id"], row["model_id"]) == (employee, department, B)
    assert (row["status"], row["usage_status"]) == ("completed", "confirmed")
    assert (row["input_tokens"], row["output_tokens"], row["total_tokens"]) == (5, 3, 8)

    record_property(
        "admin_to_employee_call_to_usage",
        json.dumps(
            {
                "call_id": call_id,
                "model_id": B,
                "projected_events": processed,
                "successful_calls": person["successful_calls"],
                "total_tokens": row["total_tokens"],
            }
        ),
    )


@pytest.mark.parametrize("allowed_route", ["native", "gateway"])
async def test_saved_governance_reaches_both_employee_routes(
    writable_models, magpie, usage_stream, allowed_route
):
    admin, csrf, _, desktop, desktop_headers, calls, *_ = writable_models
    reading = await admin.get("gateway/policy")
    assert reading.status_code == 200, reading.text
    saved = await admin.put(
        "gateway/policy", headers=csrf, json={
            "expected_revision": reading.json()["revision"],
            "redaction": {
                "enabled": True, "fields": ["message"], "kinds": ["email"],
                "replacement": "[MASKED]",
            },
        },
    )
    assert saved.status_code == 200, saved.text
    glossary = await admin.put(
        "gateway/glossary", headers=csrf, json={
            "expected_revision": saved.json()["revision"], "action": "replace",
            "name": "fixture.txt", "format": "txt", "content": "fixture-internal-only",
            "enabled": True,
        },
    )
    assert glossary.status_code == 200, glossary.text
    protection = await admin.put(
        "gateway/policy", headers=csrf, json={
            "expected_revision": glossary.json()["revision"],
            "protection": {"requests_per_minute": 1, "timeout_seconds": None, "connect_retries": 0},
        },
    )
    assert protection.status_code == 200, protection.text
    revision = protection.json()["revision"]
    sample = "report to fixture@example.invalid"
    tested = await admin.post(
        "gateway/test", headers=csrf,
        json={"expected_revision": revision, "field": "message", "text": sample},
    )
    assert tested.status_code == 200, tested.text
    assert tested.json() == {
        "revision": revision, "disposition": "masked", "hit_count": 1,
        "preview": "report to [MASKED]",
    }

    grant = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert grant.status_code == 200, grant.text
    native = grant.json()
    profile = await desktop.get("me", headers=desktop_headers)
    assert profile.status_code == 200, profile.text
    model_version = profile.json()["model_policy"]["version"]

    async def send(route, text):
        if route == "native":
            return await desktop.post(
                CHAT, headers={"Authorization": "Bearer " + native["access_token"]},
                json={"model": native["model"], "messages": [{"role": "user", "content": text}]},
            )
        request = call()
        request.pop("redaction_policy_version")
        request.update(model_policy_version=model_version, payload={"prompt": text})
        return await desktop.post("gateway/calls", headers=desktop_headers, json=request)

    for route in ("native", "gateway"):
        denied = await send(route, "fixture-internal-only")
        assert denied.status_code == 403, denied.text
    assert not [request for request in calls if request[0] == "POST"]

    magpie[3]["usage"] = TOKENS
    response = await send(allowed_route, f"{sample} synthetic-private")
    assert response.status_code == 200, response.text
    other_route = "gateway" if allowed_route == "native" else "native"
    rate_limited = await send(other_route, "next allowed message")
    assert rate_limited.status_code == 429, rate_limited.text
    (upstream,) = [request[3] for request in calls if request[0] == "POST"]
    assert upstream["messages"] == [{"role": "user", "content": "report to [MASKED] [REDACTED]"}]
    dispatched = [event for event in await usage_stream() if event.dispatched]
    started, completed = dispatched
    assert started.call_id == completed.call_id and completed.total_tokens == 8
    assert (started.status, completed.status) == ("started", "completed")
    activity = await admin.get("gateway/governance-events")
    assert activity.status_code == 200, activity.text
    assert any(row["action"] == "test" and row["outcome"] == "masked" for row in activity.json()["items"])
    assert "fixture-internal-only" not in activity.text
    assert "fixture@example.invalid" not in activity.text


async def test_scanned_departments_count_only_dispatched_calls(
    writable_models, magpie, usage_stream, projection_sessions, monkeypatch
):
    admin, csrf, config, desktop, _, _, redis, _, _, _ = writable_models
    departments = {
        "support": VerifiedDepartment(external_id="251", name="客服验收部"),
        "product": VerifiedDepartment(external_id="252", name="产品验收部"),
        "idle": VerifiedDepartment(external_id="253", name="仅登录验收部"),
    }

    class OfflineDirectory:
        def authorization_url(self, state):
            return "https://directory.invalid/?state=" + state

        async def employee_identity(self, code):
            return VerifiedEmployee(config.dingtalk_corp_id, code, code, departments[code])

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, OfflineDirectory)
    identities = {}
    for code in departments:
        response = await desktop.post("auth/exchange", json=await scan(desktop, code=code))
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]
        headers = {"Authorization": "Bearer " + token}
        profile = await desktop.get("me", headers=headers)
        assert profile.status_code == 200, profile.text
        identities[code] = (profile.json()["id"], headers)
    employees = (await get_json(admin, "employees", {}))["items"]
    roster = {row["id"]: row for row in employees}
    assert {
        code: roster[employee_id]["department"] for code, (employee_id, _) in identities.items()
    } == {code: department.name for code, department in departments.items()}

    magpie[3]["usage"] = TOKENS
    start = datetime.now(UTC)
    for code in ("support", "product"):
        _, desktop_headers = identities[code]
        session = await desktop.post(MODEL_SESSION, headers=desktop_headers)
        assert session.status_code == 200, session.text
        ticket = session.json()
        result = await desktop.post(
            CHAT,
            headers={"Authorization": "Bearer " + ticket["access_token"]},
            json={"model": ticket["model"], "messages": [{"role": "user", "content": "fixture"}]},
        )
        assert result.status_code == 200, result.text
    scope = {"from": start.isoformat(), "to": datetime.now(UTC).isoformat()}
    processed = await project_batch(
        redis, projection_sessions, config.admin_enterprise_id, consumer="admin-mvp-acceptance"
    )
    assert processed == 4
    summary = await get_json(admin, "usage", scope | {"group_by": "department", "page_size": 1})
    assert summary["total"] == 2  # The overview reads total from this paginated department query.

    support_id, _ = identities["support"]
    product_id, _ = identities["product"]
    support_department = roster[support_id]["department_id"]
    product_department = roster[product_id]["department_id"]
    before = await get_json(admin, "calls", scope)
    assert {(row["employee_id"], row["department_id"]) for row in before["items"]} == {
        (support_id, support_department), (product_id, product_department)
    }
    assert before["total"] == 2
    moved = await admin.patch(
        f"employees/{support_id}", headers=csrf, json={"department_id": product_department}
    )
    assert moved.status_code == 200 and moved.json()["department_id"] == product_department
    drilldown = await get_json(admin, "calls", scope | {"department_id": support_department})
    assert drilldown["total"] == 1
    assert drilldown["items"] == [row for row in before["items"] if row["employee_id"] == support_id]


async def test_first_login_group_tracks_department_without_rewriting_call_price(
    writable_models, magpie, projection_sessions, monkeypatch
):
    admin, csrf, config, desktop, _, calls, redis, _, _, pending = writable_models
    provider_department = None
    target_department = VerifiedDepartment("277", "合成转入部门")

    class OfflineDirectory:
        def authorization_url(self, state):
            return "https://directory.invalid/?state=" + state

        async def employee_identity(self, code):
            department = target_department if code == "destination-anchor" else provider_department
            return VerifiedEmployee(config.dingtalk_corp_id, code, "合成部门测试", department)

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, OfflineDirectory)

    async def sign_in(code="department-group-fixture"):
        headers = await employee_login(desktop, code)
        response = await desktop.get("me", headers=headers)
        assert response.status_code == 200, response.text
        return headers, response.json()

    async def set_ceiling(department, model):
        path = f"departments/{department}/model-access"
        current = await get_json(admin, path, {})
        response = await admin.put(
            path, headers=csrf, json={"expected_revision": current["revision"], "model_ids": [model]}
        )
        assert response.status_code == 200, response.text
        assert response.json()["effective_model_ids"] == [model]

    async def ticket(headers, model):
        issued = await desktop.post(MODEL_SESSION, headers=headers)
        assert issued.status_code == 200, issued.text
        assert issued.json()["models"] == [public_alias(model)]
        return issued.json()

    async def employee_access(employee):
        return await get_json(admin, f"employees/{employee}/model-access", {})

    _, anchor = await sign_in("destination-anchor")
    destination = (await employee_access(anchor["id"]))["department_id"]
    await set_ceiling(destination, B)
    group = await create_group(admin, csrf, "Department test", A, B)
    await configure(admin, csrf, group)

    _, first = await sign_in()
    employee = first["id"]
    assert first["workspace_id"] == employee and first["department"] == "待分配"
    access = await employee_access(employee)
    assert access["model_group_id"] == group and access["department_id"] == pending

    provider_department = VerifiedDepartment("276", "已补齐合成部门")
    desktop_headers, second = await sign_in()
    assert second["id"] == second["workspace_id"] == employee
    assert second["department"] == provider_department.name
    source = (await employee_access(employee))["department_id"]
    assert source != pending and source != destination
    await set_ceiling(source, A)

    config.usage_price_schedule = tuple(
        ScheduledUsagePrice.model_validate({
            "model_id": model,
            "version": version,
            "effective_at": "2000-01-01T00:00:00Z",
            "input_usd_per_million": rate,
            "output_usd_per_million": "2",
        })
        for model, version, rate in [(A, "fixture-source", "1"), (B, "fixture-destination", "3")]
    )
    magpie[3]["usage"] = TOKENS
    started = datetime.now(UTC)
    old_ticket = await ticket(desktop_headers, A)
    initial = await infer(desktop, old_ticket, A)
    assert initial.status_code == 200, initial.text
    consumer = "first-login-departments"
    assert await project_batch(redis, projection_sessions, config.admin_enterprise_id, consumer=consumer) == 2
    scope = {"from": started.isoformat(), "employee_id": employee}
    (old,) = (await get_json(admin, "calls", scope | {"department_id": source}))["items"]
    assert (old["department_id"], old["cost_usd"], old["price_version"]) == (
        source, "0.00001100000000", "fixture-source"
    )

    moved = await admin.patch(
        f"employees/{employee}", headers=csrf, json={"department_id": destination}
    )
    assert moved.status_code == 200 and moved.json()["department_id"] == destination
    denied = await infer(desktop, old_ticket, A)
    assert denied.status_code in (403, 503), denied.text
    assert [request[3]["model"] for request in calls if request[0] == "POST"] == [A]
    provider_department = VerifiedDepartment("276", "更名后的合成部门")
    desktop_headers, third = await sign_in()
    assert third["id"] == third["workspace_id"] == employee
    assert third["department"] == target_department.name
    after = await employee_access(employee)
    assert after["department_id"] == destination
    assert after["model_group_id"] == group and after["effective_model_ids"] == [B]
    response = await infer(desktop, await ticket(desktop_headers, B), B)
    assert response.status_code == 200, response.text
    assert [request[3]["model"] for request in calls if request[0] == "POST"] == [A, B]
    assert await project_batch(redis, projection_sessions, config.admin_enterprise_id, consumer=consumer) >= 2
    # Historical calls read the current label while retaining every call-time field.
    assert old["department_name"] == "已补齐合成部门"
    assert (await get_json(admin, "calls", scope | {"call_id": old["call_id"]}))["items"] == [
        old | {"department_name": "更名后的合成部门"}
    ]
    destination_calls = await get_json(admin, "calls", scope | {"department_id": destination})
    (new,) = [row for row in destination_calls["items"] if row["status"] == "completed"]
    assert (new["department_id"], new["model_id"], new["cost_usd"], new["price_version"]) == (
        destination, B, "0.00002100000000", "fixture-destination"
    )


async def test_roster_disable_revokes_existing_model_session(admin_models):
    admin, csrf, _, desktop, desktop_headers, calls, _, _, employee, _ = admin_models
    issued = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert issued.status_code == 200
    ticket = issued.json()
    old_model_headers = {"Authorization": "Bearer " + ticket["access_token"]}
    request = {"model": public_alias(A), "messages": [{"role": "user", "content": "hello"}]}
    employee_url = f"employees/{employee}"

    disabled = await admin.patch(employee_url, headers=csrf, json={"status": "disabled"})
    assert disabled.status_code == 200 and disabled.json()["status"] == "disabled"
    denied = await desktop.post(CHAT, headers=old_model_headers, json=request)
    assert denied.status_code == 403 and denied.json() == {"error": "access_denied"}
    assert all(call[0] != "POST" for call in calls)

    restored = await admin.patch(employee_url, headers=csrf, json={"status": "active"})
    assert restored.status_code == 200 and restored.json()["status"] == "active"
    stale = await desktop.post(CHAT, headers=old_model_headers, json=request)
    assert stale.status_code == 401 and stale.json() == {"error": "invalid_token"}
    assert all(call[0] != "POST" for call in calls)

    fresh_headers, same_employee = await employee_session(desktop)
    assert same_employee == employee
    refreshed = await desktop.post(MODEL_SESSION, headers=fresh_headers)
    assert refreshed.status_code == 200
    fresh_model_headers = {"Authorization": "Bearer " + refreshed.json()["access_token"]}
    reply = await desktop.post(CHAT, headers=fresh_model_headers, json=request)
    assert reply.status_code == 200
    assert [call[3]["model"] for call in calls if call[0] == "POST"] == [A]
