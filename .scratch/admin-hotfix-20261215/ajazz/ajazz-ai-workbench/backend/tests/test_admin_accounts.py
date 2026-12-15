"""Local admin accounts exercise real PostgreSQL, Redis and HTTP authorization."""

import asyncio
import logging
from uuid import NAMESPACE_URL, uuid5

import pytest
from ajazz_workbench.config import get_settings
from ajazz_workbench.main import api
from test_admin import ORIGIN, USER, client, login, settings
from test_admin import deployment as deployment  # noqa: PLC0414 -- pytest fixture

INITIAL = "Synthetic initial admin credential"
RESET = "Synthetic replacement admin credential"


@pytest.fixture
async def local_accounts(deployment, monkeypatch):
    cfg, other, _ = deployment
    cfg = cfg.model_copy(update={"admin_local_accounts_enabled": True})
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: cfg)
    yield cfg, other


async def open_superadmin(superadmin):
    result = await login(superadmin)
    assert result.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": result.json()["csrf_token"]}


async def create_account(superadmin, headers, username="local-operator"):
    result = await superadmin.post(
        "accounts", headers=headers, json={"username": username, "password": INITIAL}
    )
    assert result.status_code == 201, result.json().get("error")
    return result.json()


def confirm_account_authority(cfg, monkeypatch):
    enterprise = cfg.admin_enterprise_id
    monkeypatch.setenv(
        "ADMIN_ACCOUNT_AUTHORITY_CONFIRMATION", f"single-superadmin+postgres-v1:{enterprise}"
    )
    confirmed = settings(enterprise, app_env="production", admin_local_accounts_enabled=False)
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: confirmed)
    return confirmed


@pytest.mark.parametrize("authority", ["local", "confirmed"])
async def test_disabled_admin_cookie_stays_revoked_after_reenable(
    local_accounts, caplog, authority, monkeypatch
):
    if authority == "confirmed":
        confirm_account_authority(local_accounts[0], monkeypatch)
    caplog.set_level(logging.INFO, logger="uvicorn.error.admin.audit")
    async with client() as superadmin, client(peer="192.0.2.20") as operator:
        headers = await open_superadmin(superadmin)
        account = await create_account(superadmin, headers)
        assert account == {
            "id": account["id"],
            "username": "local-operator",
            "role": "admin",
            "enabled": True,
            "dingtalk_bound": False,
            "generation": 1,
        }
        assert (await superadmin.get("accounts")).json() == {"items": [account], "total": 1}
        entered = await login(operator, username=account["username"], password=INITIAL)
        assert entered.status_code == 200
        assert (await operator.get("auth/me")).json()["role"] == "admin"
        assert (await operator.get("employees")).status_code == 200
        assert (await operator.get("accounts")).status_code == 403
        write = {"Origin": ORIGIN, "X-CSRF-Token": entered.json()["csrf_token"]}
        path = f"accounts/{account['id']}"
        change = {"enabled": False, "expected_generation": account["generation"]}
        assert (await operator.patch(path, headers=write, json=change)).status_code == 403
        assert (await superadmin.patch(path, json=change)).status_code == 403
        disabled = await superadmin.patch(path, headers=headers, json=change)
        assert disabled.status_code == 200 and disabled.json()["enabled"] is False
        assert f"action=disable_admin_account object={account['id']} result=200" in caplog.text
        assert (await operator.get("employees")).status_code == 401
        assert (await operator.post("employees", headers=write, json={})).status_code == 401
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 401
        enabled = await superadmin.patch(
            path,
            headers=headers,
            json={"enabled": True, "expected_generation": disabled.json()["generation"]},
        )
        assert enabled.status_code == 200 and enabled.json()["enabled"] is True
        assert f"action=enable_admin_account object={account['id']} result=200" in caplog.text
        assert (await operator.get("auth/me")).status_code == 401
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 200
        reset = await superadmin.post(
            path + "/reset-credential",
            headers=headers,
            json={"password": RESET, "expected_generation": enabled.json()["generation"]},
        )
        assert (
            reset.status_code == 200 and reset.json()["generation"] > enabled.json()["generation"]
        )
        assert (await operator.get("auth/me")).status_code == 401
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 401
        assert (
            await login(operator, username=account["username"], password=RESET)
        ).status_code == 200


async def test_authority_change_preserves_recovery_but_not_ordinary_sessions(
    local_accounts, monkeypatch
):
    cfg, _ = local_accounts
    async with client() as superadmin, client() as operator:
        account = await create_account(superadmin, await open_superadmin(superadmin))
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 200
        confirm_account_authority(cfg, monkeypatch)
        assert (await superadmin.get("auth/me")).json()["role"] == "superadmin"
        assert (await superadmin.get("accounts")).json() == {"items": [account], "total": 1}
        assert (await operator.get("auth/me")).status_code == 401
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 200
        monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: cfg)
        assert (await operator.get("auth/me")).status_code == 401


@pytest.mark.parametrize(
    "env, flag, confirmation",
    [
        ("development", False, ""),
        ("production", True, ""),
        ("staging", True, ""),
        ("production", False, ""),
        ("production", False, "external:{enterprise}"),
        ("production", False, "single-superadmin+postgres-v1:other"),
        ("production", False, "single-superadmin+postgres-v1:{enterprise} "),
        ("production", True, "single-superadmin+postgres-v1:{enterprise}"),
        ("staging", False, "single-superadmin+postgres-v1:{enterprise}"),
        ("development", True, "single-superadmin+postgres-v1:{enterprise}"),
    ],
)
async def test_account_authority_stays_closed_without_matching_opt_in(
    local_accounts, monkeypatch, env, flag, confirmation
):
    cfg, _ = local_accounts
    async with client() as superadmin, client() as operator:
        account = await create_account(superadmin, await open_superadmin(superadmin))
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 200
        if confirmation:
            monkeypatch.setenv(
                "ADMIN_ACCOUNT_AUTHORITY_CONFIRMATION",
                confirmation.format(enterprise=cfg.admin_enterprise_id),
            )
        restricted = settings(
            cfg.admin_enterprise_id, app_env=env, admin_local_accounts_enabled=flag
        )
        monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: restricted)
        assert (await superadmin.get("auth/me")).json()["role"] == "superadmin"
        response = await superadmin.get("accounts")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "admin_accounts_unavailable"
        assert (await operator.get("auth/me")).status_code == 401
        assert (
            await login(operator, username=account["username"], password=INITIAL)
        ).status_code == 401


async def test_recovery_account_cannot_be_created_or_changed_on_the_web(local_accounts):
    cfg, _ = local_accounts
    async with client() as superadmin:
        headers = await open_superadmin(superadmin)
        assert (await superadmin.get("accounts")).json() == {"items": [], "total": 0}
        credentials = {"username": USER, "password": INITIAL}
        assert (
            await superadmin.post("accounts", headers=headers, json=credentials)
        ).status_code == 409
        promoted = credentials | {"username": "other", "role": "superadmin"}
        assert (
            await superadmin.post("accounts", headers=headers, json=promoted)
        ).status_code == 422
        recovery_id = uuid5(
            NAMESPACE_URL, f'["admin:superuser", "{cfg.admin_enterprise_id}", "{USER}"]'
        )
        path = f"accounts/{recovery_id}"
        change = {"expected_generation": 1}
        assert (
            await superadmin.patch(path, headers=headers, json=change | {"enabled": False})
        ).status_code == 404
        assert (
            await superadmin.post(
                path + "/reset-credential", headers=headers, json=change | {"password": RESET}
            )
        ).status_code == 404
        assert (await login(superadmin)).status_code == 200


async def test_enterprise_cannot_read_or_mutate_foreign_accounts(local_accounts, monkeypatch):
    _, foreign = local_accounts
    async with client() as superadmin, client() as other_superadmin, client() as operator:
        first = await create_account(superadmin, await open_superadmin(superadmin))
        cfg = settings(foreign, admin_local_accounts_enabled=True)
        monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: cfg)
        headers = await open_superadmin(other_superadmin)
        assert (await superadmin.get("accounts")).status_code == 401
        assert (await other_superadmin.get("accounts")).json() == {"items": [], "total": 0}
        assert (
            await login(operator, username=first["username"], password=INITIAL)
        ).status_code == 401
        path = f"accounts/{first['id']}"
        change = {"expected_generation": first["generation"]}
        assert (
            await other_superadmin.patch(path, headers=headers, json=change | {"enabled": False})
        ).status_code == 404
        assert (
            await other_superadmin.put(
                path + "/dingtalk",
                headers=headers,
                json=change | {"stable_user_id": "foreign-candidate"},
            )
        ).status_code == 404
        assert (await create_account(other_superadmin, headers))["id"] != first["id"]


async def test_account_competing_changes_and_bindings_have_one_winner(local_accounts):
    async with client() as superadmin:
        headers = await open_superadmin(superadmin)
        first = await create_account(superadmin, headers)
        second = await create_account(superadmin, headers, "local-second")
        paths = [f"accounts/{entry['id']}" for entry in (first, second)]
        change = {"expected_generation": 1}
        bind = change | {"stable_user_id": "stable-synthetic-subject"}
        writes = await asyncio.gather(
            *(superadmin.put(path + "/dingtalk", headers=headers, json=bind) for path in paths)
        )
        assert sorted(response.status_code for response in writes) == [200, 409]
        conflict = next(response for response in writes if response.status_code == 409)
        assert conflict.json()["error"]["code"] == "account_conflict"
        winner = next(response.json() for response in writes if response.status_code == 200)
        path = f"accounts/{winner['id']}"
        change = {"expected_generation": winner["generation"]}
        writes = await asyncio.gather(
            superadmin.patch(path, headers=headers, json=change | {"enabled": False}),
            superadmin.post(
                path + "/reset-credential", headers=headers, json=change | {"password": RESET}
            ),
        )
        assert sorted(response.status_code for response in writes) == [200, 409]
        conflict = next(response for response in writes if response.status_code == 409)
        assert conflict.json()["error"]["code"] == "stale_generation"
        saved = (await superadmin.get("accounts")).json()["items"]
        assert sum(account["dingtalk_bound"] for account in saved) == 1
        assert (
            next(account for account in saved if account["id"] == winner["id"])["generation"] == 3
        )


async def test_account_audit_distinguishes_rejected_input_from_a_validated_conflict(
    local_accounts, caplog
):
    caplog.set_level(logging.INFO, logger="uvicorn.error.admin.audit")
    async with client() as superadmin:
        headers = await open_superadmin(superadmin)
        account = await create_account(superadmin, headers)
        path = f"accounts/{account['id']}"
        caplog.clear()
        invalid = await superadmin.patch(
            path, headers=headers, json={"expected_generation": 1, "enabled": "private-input"}
        )
        assert invalid.status_code == 422
        assert "action=set_admin_account_status object=- result=422" in caplog.text
        if "private-input" in caplog.text:
            pytest.fail("Invalid status input escaped into audit logs")

        conflict = await superadmin.put(
            path + "/dingtalk",
            headers=headers,
            json={"expected_generation": 2, "stable_user_id": None},
        )
        assert conflict.status_code == 409
        assert (
            f"action=unbind_admin_account_dingtalk object={account['id']} result=409" in caplog.text
        )


async def test_admin_account_audit_and_listing_exclude_secret_material(local_accounts, caplog):
    stable_id = "stable-synthetic-private-id"
    caplog.set_level(logging.INFO, logger="uvicorn.error.admin.audit")
    async with client() as superadmin, client() as operator:
        headers = await open_superadmin(superadmin)
        account = await create_account(superadmin, headers)
        path = f"accounts/{account['id']}"
        bound = await superadmin.put(
            path + "/dingtalk",
            headers=headers,
            json={
                "stable_user_id": stable_id,
                "expected_generation": account["generation"],
            },
        )
        assert bound.status_code == 200 and bound.json()["dingtalk_bound"] is True
        entered = await login(operator, username=account["username"], password=INITIAL)
        assert entered.status_code == 200
        write = {"Origin": ORIGIN, "X-CSRF-Token": entered.json()["csrf_token"]}
        post = await operator.post(
            "employees", headers=write, json={"stable_user_id": "new-employee", "name": "员工"}
        )
        assert post.status_code == 201
        assert f"actor={account['id']} action=" in caplog.text
        assert (
            f"action=bind_admin_account_dingtalk object={account['id']} result=200" in caplog.text
        )
        denied = await operator.post(
            "accounts", headers=write, json={"username": "other", "password": RESET}
        )
        assert (
            denied.status_code == 403
            and "action=create_admin_account object=- result=403" in caplog.text
        )
        withdrawn = await superadmin.put(
            path + "/dingtalk",
            headers=headers,
            json={
                "stable_user_id": None,
                "expected_generation": bound.json()["generation"],
            },
        )
        assert withdrawn.status_code == 200 and withdrawn.json()["dingtalk_bound"] is False
        assert (
            f"action=unbind_admin_account_dingtalk object={account['id']} result=200" in caplog.text
        )
        assert (await operator.get("auth/me")).status_code == 401
        public_data = (await superadmin.get("accounts")).text + withdrawn.text + bound.text
        for value in (
            stable_id,
            INITIAL,
            RESET,
            "pbkdf2_sha256",
            headers["X-CSRF-Token"],
            write["X-CSRF-Token"],
        ):
            if value in caplog.text or value in public_data:
                pytest.fail("Admin credentials or binding material escaped the private request")
