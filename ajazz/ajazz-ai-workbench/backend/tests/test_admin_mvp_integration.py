"""Follow one managed employee grant through native inference and admin reporting."""

import json
from datetime import UTC, datetime

import pytest
from ajazz_workbench.api.routes import workbench_auth
from ajazz_workbench.api.routes.employee_inference import public_alias
from ajazz_workbench.dingtalk import VerifiedEmployee
from ajazz_workbench.main import api
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.usage_projection import project_batch
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_admin_models import admin_models as admin_models  # noqa: PLC0414 -- pytest fixture
from test_admin_models import writable_models as writable_models  # noqa: PLC0414 -- pytest fixture
from test_admin_usage import get_json
from test_auth_local_services import employee_session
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


async def test_admin_to_employee_call_to_usage(
    writable_models, magpie, usage_stream, projection_sessions, record_property
):
    admin, csrf, config, desktop, desktop_headers, calls, redis, _, employee, department = (
        writable_models
    )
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
