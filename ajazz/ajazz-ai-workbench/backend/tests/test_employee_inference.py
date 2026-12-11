import logging

import pytest
import test_admin as admin
from ajazz_workbench.api.routes import workbench_auth as auth
from ajazz_workbench.auth_store import TicketStore
from ajazz_workbench.config import Settings
from ajazz_workbench.main import api
from test_auth_local_services import browser, scan

pytest_plugins = ("test_gateway_deployment",)


async def test_model_grant_bound_to_active_desktop(deployed):
    client, desktop, calls, _, _, _, _, document = deployed
    employee = next(iter(document["employee_models"]))
    issued = await client.post("https://backend.invalid/model/v1/session", headers=desktop)
    assert issued.status_code == 200, issued.text
    grant = issued.json()
    assert grant["workspace_id"] == str(employee) and grant["model"] in grant["models"]
    inference = {"Authorization": "Bearer " + grant["access_token"]}
    assert (await client.get("me", headers=inference)).status_code == 401
    route = "https://backend.invalid/model/v1/chat/completions"
    body = {
        "model": grant["model"],
        "messages": [{"role": "user", "content": "say synthetic-private"}],
    }
    assert (await client.post(route, headers=desktop, json=body)).status_code == 401
    assert (await client.post(route, headers=inference, json=body)).status_code == 200
    assert [c[3]["messages"] for c in calls if c[0] == "POST"] == [
        [{"role": "user", "content": "say [REDACTED]"}]
    ]
    assert (await client.post(route, headers=inference, json=body)).status_code == 429
    assert (await client.post("auth/logout", headers=desktop)).status_code == 204
    response = await client.post(
        "https://backend.invalid/model/v1/chat/completions", headers=inference, json={}
    )
    assert response.status_code == 401


MODEL_SESSION = "https://backend.invalid/model/v1/session"
CHAT = "https://backend.invalid/model/v1/chat/completions"


async def test_session_and_model_activity_renew_idle_time(deployed):
    client, desktop, _, ledger, _, settings, _, _ = deployed
    store = TicketStore(ledger, settings.dingtalk_corp_id)
    parent = store.key("session", desktop["Authorization"].removeprefix("Bearer "))
    assert 1795 <= await ledger.ttl(parent) <= 1800
    await ledger.expire(parent, 60)
    assert (await client.get("me", headers=desktop)).status_code == 200
    assert 1795 <= await ledger.ttl(parent) <= 1800
    await ledger.expire(parent, 60)
    response = await client.post(MODEL_SESSION, headers=desktop)
    assert response.status_code == 200
    grant = response.json()
    assert grant["expires_in"] == 1800
    child = store.key("inference", grant["access_token"])
    for key in (parent, child):
        assert 1795 <= await ledger.ttl(key) <= 1800
        await ledger.expire(key, 60)
    reply = await client.post(
        CHAT,
        headers={"Authorization": "Bearer " + grant["access_token"]},
        json={"model": grant["model"], "messages": [{"role": "user", "content": "test"}]},
    )
    assert reply.status_code == 200
    for key in (parent, child):
        assert 1795 <= await ledger.ttl(key) <= 1800


async def test_heartbeat_with_optional_bound_grant(deployed, caplog):
    client, desktop, _, ledger, _, settings, _, _ = deployed
    store = TicketStore(ledger, settings.dingtalk_corp_id)
    caplog.set_level(logging.INFO)
    handle = desktop["Authorization"].removeprefix("Bearer ")
    parent = store.key("session", handle)

    async def beat(token):
        return await client.post("auth/heartbeat", headers=desktop, json={"inference_token": token})

    # A desktop can come online before it has ever requested a model grant.
    assert (await beat(None)).json() == {"expires_in": 1800}
    assert await ledger.keys(store.prefix + "inference:*") == []
    token = (await client.post(MODEL_SESSION, headers=desktop)).json()["access_token"]
    child = store.key("inference", token)
    for presented in (None, token):
        await ledger.expire(parent, 60)
        await ledger.expire(child, 60)
        reply = await beat(presented)
        assert reply.status_code == 200 and reply.json() == {"expires_in": 1800}
        assert 1795 <= await ledger.ttl(parent) <= 1800
        ttl = await ledger.ttl(child)
        assert (0 < ttl <= 60) if presented is None else (1795 <= ttl <= 1800)
    await ledger.expire(parent, 60)
    # Same employee, distinct desktop session.
    other = await client.post("auth/exchange", json=await scan(client))
    other_handle = other.json()["access_token"]
    other_parent = store.key("session", other_handle)
    await ledger.expire(other_parent, 60)
    await ledger.expire(child, 60)
    mismatch = await client.post(
        "auth/heartbeat",
        headers={"Authorization": "Bearer " + other_handle},
        json={"inference_token": token},
    )
    assert mismatch.status_code == 401
    for key in (other_parent, parent, child):
        assert 0 < await ledger.ttl(key) <= 60
    await ledger.delete(child)
    denied = await beat(token)
    assert denied.status_code == 401 and denied.json() == {"error": "invalid_token"}
    assert await ledger.ttl(child) == -2 and 0 < await ledger.ttl(parent) <= 60
    assert (
        await client.post(CHAT, headers={"Authorization": "Bearer " + token}, json={})
    ).status_code == 401
    assert token not in caplog.text and handle not in caplog.text


@pytest.mark.parametrize("remove", ["parent", "grant"])
async def test_revocation_during_heartbeat_cannot_renew_either_key(deployed, monkeypatch, remove):
    client, desktop, _, ledger, _, settings, _, _ = deployed
    store = TicketStore(ledger, settings.dingtalk_corp_id)
    parent = store.key("session", desktop["Authorization"].removeprefix("Bearer "))
    token = (await client.post(MODEL_SESSION, headers=desktop)).json()["access_token"]
    child = store.key("inference", token)
    for key in (parent, child):
        await ledger.expire(key, 60)
    original = auth.roster

    async def revoke_during_validation(*args):
        employee = await original(*args)
        if remove == "parent":
            assert (await client.post("auth/logout", headers=desktop)).status_code == 204
        else:
            await ledger.delete(child)
        return employee

    monkeypatch.setattr(auth, "roster", revoke_during_validation)
    response = await client.post("auth/heartbeat", headers=desktop, json={"inference_token": token})
    assert response.status_code == 401
    revoked, surviving = (parent, child) if remove == "parent" else (child, parent)
    assert await ledger.ttl(revoked) == -2
    assert 0 < await ledger.ttl(surviving) <= 60


@pytest.mark.parametrize(
    ("status", "check_while_inactive"), [("disabled", True), ("suspended", False)]
)
async def test_admin_reactivation_requires_fresh_login(
    deployed, monkeypatch, status, check_while_inactive
):
    client, desktop, _, ledger, _, settings, _, document = deployed
    corp = settings.dingtalk_corp_id
    employee = next(iter(document["employee_models"]))
    token = (await client.post(MODEL_SESSION, headers=desktop)).json()["access_token"]
    pending = await scan(client)
    # A live record from before the upgrade has no revocation generation.
    store = TicketStore(ledger, corp)
    legacy = await store.issue("session", {"uid": "union-id", "employee": str(employee)}, 28800)
    legacy_headers = {"Authorization": "Bearer " + legacy}
    assert (await client.get("me", headers=legacy_headers)).status_code == 200
    monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: admin.settings(corp))
    async with admin.client() as manager:
        login = await admin.login(manager)
        assert login.status_code == 200
        headers = {"Origin": admin.ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]}
        path = f"employees/{employee}"
        assert (
            await manager.patch(path, headers=headers, json={"status": status})
        ).status_code == 200
        if check_while_inactive:
            denied = await client.post(
                "auth/heartbeat", headers=desktop, json={"inference_token": token}
            )
            assert denied.status_code == 403
        assert (
            await manager.patch(path, headers=headers, json={"status": "active"})
        ).status_code == 200
    for old in (desktop, legacy_headers):
        assert (await client.get("me", headers=old)).status_code == 401
    assert (
        await client.post("auth/heartbeat", headers=desktop, json={"inference_token": token})
    ).status_code == 401
    assert (
        await client.post(CHAT, headers={"Authorization": "Bearer " + token}, json={})
    ).status_code == 401
    assert (await client.post("auth/exchange", json=pending)).status_code == 400
    fresh = await client.post("auth/exchange", json=await scan(client))
    assert fresh.status_code == 200
    assert (
        await client.get("me", headers={"Authorization": "Bearer " + fresh.json()["access_token"]})
    ).status_code == 200


async def test_production_first_scan_requires_a_verified_company_employee(services, monkeypatch):
    _, enterprise = services
    settings = Settings(_env_file=None, app_env="production", dingtalk_corp_id=enterprise)
    monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: settings)
    async with browser() as client:
        assert await scan(client, "external") == "access_denied"
        assert await scan(client, "foreign") == "access_denied"

        grant = await scan(client, "internal")
        assert isinstance(grant, dict)
        exchange = await client.post("auth/exchange", json=grant)
        assert exchange.status_code == 200
        headers = {"Authorization": "Bearer " + exchange.json()["access_token"]}
        me = await client.get("me", headers=headers)
        assert me.status_code == 200
        profile = me.json()
        assert (profile["name"], profile["department"]) == ("扫码员工", "待分配")
        assert profile["workspace_id"] == profile["id"]


async def test_test_only_model_policy_cannot_issue_live_grant(permitted):
    client, desktop, calls, *_ = permitted
    reply = await client.post("https://backend.invalid/model/v1/session", headers=desktop)
    assert reply.status_code == 503
    assert not [call for call in calls if call[0] == "POST"]
