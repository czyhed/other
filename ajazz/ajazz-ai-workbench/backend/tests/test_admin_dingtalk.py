"""Admin-only DingTalk attempts cross the HTTP seam without contacting the provider."""

import asyncio
import hashlib
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from ajazz_admin.api.dependencies import BROWSER_COOKIE
from ajazz_admin.api.routes.dingtalk_auth import get_admin_dingtalk_provider
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import get_settings
from ajazz_workbench.dingtalk import ProviderDenied, ProviderUnavailable, VerifiedEmployee
from ajazz_workbench.main import api
from test_admin import ORIGIN, client, login
from test_admin import deployment as deployment  # noqa: PLC0414 -- pytest fixture
from test_admin_accounts import INITIAL, confirm_account_authority, create_account, open_superadmin
from test_admin_accounts import local_accounts as local_accounts  # noqa: PLC0414 -- pytest fixture


async def test_admin_dingtalk_unavailable_without_independent_provider_configuration(
    local_accounts,
):
    async with client() as browser:
        response = await browser.post("auth/dingtalk/start", headers={"Origin": ORIGIN})
        assert response.status_code == 503
        assert response.json() == {"error": {"code": "dingtalk_not_configured"}}
        assert "set-cookie" not in response.headers


class OfflineProvider:
    def __init__(self, enterprise):
        self.identity = VerifiedEmployee(
            enterprise, "approved-stable-unionid", "Ignored display name"
        )
        self.failure = None
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    def authorization_url(self, state):
        return "https://directory.invalid/authorize?state=" + state

    async def employee_identity(self, code):
        self.entered.set()
        await self.release.wait()
        if self.failure:
            raise self.failure
        return self.identity


@pytest.fixture
async def scan_provider(local_accounts, monkeypatch):
    cfg, _ = local_accounts
    provider = OfflineProvider(cfg.admin_enterprise_id)
    monkeypatch.setitem(api.dependency_overrides, get_admin_dingtalk_provider, lambda: provider)
    return provider


async def authorized_account(superadmin, headers):
    account = await create_account(superadmin, headers)
    bound = await superadmin.put(
        f"accounts/{account['id']}/dingtalk",
        headers=headers,
        json={
            "stable_user_id": "approved-stable-unionid",
            "expected_generation": account["generation"],
        },
    )
    assert bound.status_code == 200
    return bound.json()


async def start(browser):
    result = await browser.post("auth/dingtalk/start", headers={"Origin": ORIGIN})
    assert result.status_code == 200
    body = result.json()
    assert body["expires_in"] == 120
    cookie = result.headers["set-cookie"]
    assert all(
        flag in cookie for flag in ("__Host-", "Secure", "HttpOnly", "SameSite=lax", "Path=/")
    )
    return parse_qs(urlsplit(body["authorization_url"]).query)["state"][0]


async def callback(browser, state, **params):
    return await browser.get(
        "auth/dingtalk/callback",
        params={
            "state": state,
            "authCode": "synthetic-one-use-code",
            **params,
        },
    )


def outcome(response, expected):
    assert response.status_code == 303
    assert response.headers["location"] == f"/admin/?dingtalk={expected}"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    if expected != "success":
        assert "set-cookie" not in response.headers


async def test_bound_enabled_admin_can_scan_once_without_an_employee_or_password(
    scan_provider, caplog
):
    caplog.set_level(logging.INFO, logger="uvicorn.error.admin.audit")
    async with client() as superadmin, client() as browser:
        headers = await open_superadmin(superadmin)
        account = await authorized_account(superadmin, headers)
        state = await start(browser)
        response = await callback(browser, state)
        outcome(response, "success")
        assert "SameSite=strict" in response.headers["set-cookie"]
        assert (await browser.get("auth/me")).json()["role"] == "admin"
        assert (await browser.get("employees")).json() == {"items": [], "total": 0}
        assert (await browser.get("accounts")).status_code == 403
        assert (
            f"actor={account['id']} action=admin_dingtalk_callback object=- result=success"
            in caplog.text
        )
        outcome(await callback(browser, state), "expired")
        session = (await browser.get("auth/me")).json()
        assert (
            await browser.post(
                "auth/logout",
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": session["csrf_token"],
                },
            )
        ).status_code == 204
        outcome(await callback(browser, state), "expired")
        assert (await browser.get("auth/me")).status_code == 401
        for value in (state, scan_provider.identity.stable_user_id, "synthetic-one-use-code"):
            if value in caplog.text:
                pytest.fail("Admin OAuth material escaped into audit logs")


@pytest.mark.parametrize("identity_kind", ["unbound", "foreign", "disabled", "no-binding"])
async def test_admin_scan_requires_enabled_approved_enterprise_identity(
    scan_provider, local_accounts, identity_kind
):
    cfg, foreign = local_accounts
    async with client() as superadmin, client() as browser:
        headers = await open_superadmin(superadmin)
        account = await authorized_account(superadmin, headers)
        if identity_kind == "unbound":
            scan_provider.identity = VerifiedEmployee(
                cfg.admin_enterprise_id, "employee-only", "Ignored display name"
            )
        elif identity_kind == "foreign":
            scan_provider.identity = VerifiedEmployee(
                foreign, "approved-stable-unionid", "Ignored display name"
            )
        elif identity_kind == "disabled":
            assert (
                await superadmin.patch(
                    f"accounts/{account['id']}",
                    headers=headers,
                    json={
                        "enabled": False,
                        "expected_generation": account["generation"],
                    },
                )
            ).status_code == 200
        else:
            assert (
                await superadmin.put(
                    f"accounts/{account['id']}/dingtalk",
                    headers=headers,
                    json={
                        "stable_user_id": None,
                        "expected_generation": account["generation"],
                    },
                )
            ).status_code == 200
        state = await start(browser)
        outcome(await callback(browser, state), "denied")
        assert (await browser.get("auth/me")).status_code == 401
        outcome(await callback(browser, state), "expired")


@pytest.mark.parametrize("change", ["disable-enable", "reset", "unbind-rebind"])
async def test_authorization_changed_during_scan_requires_a_fresh_attempt(scan_provider, change):
    async with client() as superadmin, client() as browser:
        headers = await open_superadmin(superadmin)
        account = await authorized_account(superadmin, headers)
        state = await start(browser)
        path = f"accounts/{account['id']}"
        expected = {"expected_generation": account["generation"]}
        if change == "disable-enable":
            changed = await superadmin.patch(
                path, headers=headers, json=expected | {"enabled": False}
            )
            assert changed.status_code == 200
            restored = await superadmin.patch(
                path,
                headers=headers,
                json={
                    "expected_generation": changed.json()["generation"],
                    "enabled": True,
                },
            )
            assert restored.status_code == 200
        elif change == "reset":
            changed = await superadmin.post(
                path + "/reset-credential", headers=headers, json=expected | {"password": INITIAL}
            )
            assert changed.status_code == 200
        else:
            changed = await superadmin.put(
                path + "/dingtalk", headers=headers, json=expected | {"stable_user_id": None}
            )
            assert changed.status_code == 200
            restored = await superadmin.put(
                path + "/dingtalk",
                headers=headers,
                json={
                    "expected_generation": changed.json()["generation"],
                    "stable_user_id": "approved-stable-unionid",
                },
            )
            assert restored.status_code == 200
        outcome(await callback(browser, state), "denied")
        assert (await browser.get("auth/me")).status_code == 401
        outcome(await callback(browser, await start(browser)), "success")


async def test_confirmed_authority_requires_a_fresh_admin_scan(
    scan_provider, local_accounts, monkeypatch
):
    cfg, _ = local_accounts
    async with client() as superadmin, client() as browser:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        old_state = await start(browser)
        confirm_account_authority(cfg, monkeypatch)
        outcome(await callback(browser, old_state), "expired")
        assert (await browser.get("auth/me")).status_code == 401
        state = await start(browser)
        outcome(await callback(browser, state), "success")
        assert (await browser.get("auth/me")).json()["role"] == "admin"
        assert (await browser.get("accounts")).status_code == 403
        outcome(await callback(browser, state), "expired")


async def test_attempt_is_bound_to_browser_and_replaced_by_new_attempt(scan_provider):
    async with client() as superadmin, client() as browser, client() as other:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        first = await start(browser)
        outcome(await callback(other, first), "expired")
        assert not scan_provider.entered.is_set()
        second = await start(browser)
        outcome(await callback(browser, first), "expired")
        assert not scan_provider.entered.is_set()
        assert (
            await browser.post(
                "auth/dingtalk/cancel", headers={"Origin": "https://foreign.invalid"}
            )
        ).status_code == 403
        outcome(await callback(browser, second), "success")
        third = await start(other)
        assert (
            await other.post("auth/dingtalk/cancel", headers={"Origin": ORIGIN})
        ).status_code == 204
        outcome(await callback(other, third), "expired")
        assert (await other.get("auth/me")).status_code == 401


@pytest.mark.parametrize("interruption", ["cancel", "replace", "disable"])
async def test_inflight_callback_cannot_finish_after_cancel_replace_or_revocation(
    scan_provider, interruption
):
    async with client() as superadmin, client() as browser:
        headers = await open_superadmin(superadmin)
        account = await authorized_account(superadmin, headers)
        state = await start(browser)
        scan_provider.release.clear()
        pending = asyncio.create_task(callback(browser, state))
        try:
            await asyncio.wait_for(scan_provider.entered.wait(), timeout=5)
            try:
                replay = await asyncio.wait_for(callback(browser, state), timeout=1)
            except TimeoutError:
                pytest.fail(
                    "Concurrent replay reached the provider instead of refusing claimed state"
                )
            outcome(replay, "expired")
            if interruption == "cancel":
                assert (
                    await browser.post("auth/dingtalk/cancel", headers={"Origin": ORIGIN})
                ).status_code == 204
            elif interruption == "replace":
                await start(browser)
            else:
                assert (
                    await superadmin.patch(
                        f"accounts/{account['id']}",
                        headers=headers,
                        json={
                            "enabled": False,
                            "expected_generation": account["generation"],
                        },
                    )
                ).status_code == 200
        finally:
            scan_provider.release.set()
            completed = await asyncio.wait_for(pending, timeout=5)
        outcome(completed, "denied" if interruption == "disable" else "expired")
        assert (await browser.get("auth/me")).status_code == 401


@pytest.mark.parametrize(
    "failure,expected", [(ProviderDenied, "denied"), (ProviderUnavailable, "unavailable")]
)
async def test_provider_failure_returns_only_a_safe_outcome(scan_provider, failure, expected):
    scan_provider.failure = failure("private-upstream-error")
    async with client() as superadmin, client() as browser:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        state = await start(browser)
        result = await callback(browser, state)
        outcome(result, expected)
        assert "private-upstream-error" not in result.text
        assert (await browser.get("auth/me")).status_code == 401
        outcome(await callback(browser, state), "expired")


async def test_admin_scan_start_requires_origin_and_cannot_reset_rate_limit(scan_provider):
    async with client() as browser:
        assert (await browser.post("auth/dingtalk/start")).status_code == 403
        assert (
            await browser.post("auth/dingtalk/start", headers={"Origin": "https://foreign.invalid"})
        ).status_code == 403
        for n in range(5):
            result = await browser.post(
                "auth/dingtalk/start", headers={"Origin": ORIGIN, "X-Forwarded-For": f"192.0.2.{n}"}
            )
            assert result.status_code == 200
            assert (
                await browser.post("auth/dingtalk/cancel", headers={"Origin": ORIGIN})
            ).status_code == 204
        assert (
            await browser.post("auth/dingtalk/start", headers={"Origin": ORIGIN})
        ).status_code == 429


@pytest.mark.parametrize(
    "patch",
    [
        {"admin_dingtalk_callback_url": ORIGIN + "/api/workbench/auth/callback"},
        {"admin_dingtalk_callback_url": "https://foreign.invalid/api/admin/auth/dingtalk/callback"},
        {"admin_dingtalk_app_key": "test"},
        {"admin_dingtalk_app_secret": ""},
        {"app_env": "production"},
        {"admin_local_accounts_enabled": False},
    ],
)
async def test_admin_scan_configuration_never_inherits_employee_authority(
    local_accounts, monkeypatch, patch
):
    cfg, _ = local_accounts
    values = {
        "admin_dingtalk_app_key": "independent-admin-app",
        "admin_dingtalk_app_secret": "synthetic-admin-provider-secret",
        "admin_dingtalk_callback_url": ORIGIN + "/api/admin/auth/dingtalk/callback",
    }
    # Validate Settings so SecretStr fields retain their type.
    updated = type(cfg)(_env_file=None, **(cfg.model_dump() | values | patch))
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: updated)
    async with client() as browser:
        result = await browser.post("auth/dingtalk/start", headers={"Origin": ORIGIN})
        assert result.status_code == 503
        assert result.json()["error"]["code"] == "dingtalk_not_configured"


async def test_password_login_and_logout_cancel_an_inflight_scan(scan_provider):
    async with client() as superadmin, client() as browser:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        state = await start(browser)
        entered = await login(browser)
        assert entered.status_code == 200
        outcome(await callback(browser, state), "expired")
        assert (await browser.get("auth/me")).json()["role"] == "superadmin"
        state = await start(browser)
        assert (
            await browser.post(
                "auth/logout",
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": entered.json()["csrf_token"],
                },
            )
        ).status_code == 204
        outcome(await callback(browser, state), "expired")
        assert (await browser.get("auth/me")).status_code == 401


async def test_ambiguous_callback_fields_do_not_consume_the_browser_attempt(scan_provider):
    async with client() as superadmin, client() as browser:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        state = await start(browser)
        for params in (
            [("state", state), ("state", state), ("code", "synthetic-code")],
            [("state", state), ("code", "synthetic-code"), ("authCode", "synthetic-code")],
        ):
            response = await browser.get("auth/dingtalk/callback", params=params)
            outcome(response, "expired")
        assert not scan_provider.entered.is_set()
        outcome(await callback(browser, state), "success")


async def test_attempt_expires_without_restoring_the_browser_session(scan_provider):
    async with client() as superadmin, client() as browser:
        await authorized_account(superadmin, await open_superadmin(superadmin))
        state = await start(browser)
        # Keep sending the original cookie so this observes server expiry, not the browser TTL.
        binding = browser.cookies.get(BROWSER_COOKIE)
        browser.headers["Cookie"] = f"{BROWSER_COOKIE}={binding}"
        cache = api.dependency_overrides[get_redis_client]()
        # Change only this test browser's real Redis expiry, after checking the product TTL.
        suffix = hashlib.sha256(binding.encode()).hexdigest()
        keys = [key async for key in cache.scan_iter(match=f"admin:auth:*:dingtalk:{suffix}")]
        assert len(keys) == 1
        assert 115 <= await cache.ttl(keys[0]) <= 120
        assert await cache.pexpire(keys[0], 1)
        await asyncio.sleep(0.02)
        outcome(await callback(browser, state), "expired")
        assert not scan_provider.entered.is_set()
        assert (await browser.get("auth/me")).status_code == 401


@pytest.mark.parametrize("authority", ["local", "confirmed"])
async def test_registered_admin_start_uses_only_independent_callback(
    local_accounts, monkeypatch, authority
):
    cfg, _ = local_accounts
    if authority == "confirmed":
        cfg = confirm_account_authority(cfg, monkeypatch)
    registered = type(cfg)(
        _env_file=None,
        **(
            cfg.model_dump()
            | {
                "admin_dingtalk_app_key": "independent-admin-app",
                "admin_dingtalk_app_secret": "synthetic-admin-provider-secret",
                "admin_dingtalk_callback_url": ORIGIN + "/api/admin/auth/dingtalk/callback",
            }
        ),
    )
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: registered)
    async with client() as browser:
        result = await browser.post("auth/dingtalk/start", headers={"Origin": ORIGIN})
        assert result.status_code == 200
        parts = urlsplit(result.json()["authorization_url"])
        assert parts.scheme == "https" and parts.netloc == "login.dingtalk.com"
        query = parse_qs(parts.query)
        assert query["client_id"] == ["independent-admin-app"]
        assert query["redirect_uri"] == [ORIGIN + "/api/admin/auth/dingtalk/callback"]
        assert "synthetic-admin-provider-secret" not in result.text
