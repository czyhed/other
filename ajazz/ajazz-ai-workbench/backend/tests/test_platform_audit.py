"""Normal admin HTTP entry points with the separately installed audit worker."""

import json
import os
import subprocess
import sys

import pytest
from test_admin import client, configured, login
from test_admin import deployment as deployment  # noqa: PLC0414 -- fixture
from test_admin_models import admin_models as admin_models  # noqa: PLC0414
from test_admin_models import writable_models as writable_models  # noqa: PLC0414 -- fixture
from test_company_skill_routes import signing_key as signing_key  # noqa: PLC0414


@pytest.fixture
async def audit(deployment, monkeypatch):
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    return deployment


def project(enterprise):
    subprocess.run(
        [sys.executable, "-I", "-m", "ajazz_workbench.audit_projection", "--once"],
        env=os.environ
        | {
            "DINGTALK_CORP_ID": enterprise,
            "REDIS_URL": os.environ["AUTH_TEST_REDIS_URL"],
            "DATABASE_URL": os.environ["ROSTER_TEST_DATABASE_URL"],
        },
        check=True,
        timeout=20,
    )


async def test_login_visible_after_projection_and_sensitive_read_leaves_one_record(audit):
    cfg, _, _ = audit
    async with client("192.0.2.18") as admin:
        admin.headers["X-Forwarded-For"] = "198.51.100.1"
        entered = await login(admin)
        assert entered.status_code == 200
        initial = await admin.get("audit")
        assert initial.status_code == 200
        assert initial.json()["total"] == 0
        project(cfg.admin_enterprise_id)
        result = (await admin.get("audit")).json()
        assert result["total"] == 2
        read, signed_in = result["items"]
        assert (signed_in["category"], signed_in["action"], signed_in["actor_role"]) == (
            "auth",
            "login",
            "superadmin",
        )
        assert signed_in["detail_json"] == {
            "enterprise_id": cfg.admin_enterprise_id,
            "actor_source": "internal",
        }
        assert signed_in["request_id"] == entered.headers["x-request-id"]
        assert signed_in["ip"] == "192.0.2.18"
        assert (read["category"], read["action"], read["actor_id"], read["result"]) == (
            "system",
            "audit_list",
            signed_in["actor_id"],
            "success",
        )


async def test_failed_login_and_logout_are_attributed_without_credentials(audit):
    cfg, _, _ = audit
    async with client() as admin:
        assert (await login(admin, username="private-login-marker")).status_code == 401
        entered = await login(admin)
        headers = {"Origin": "https://admin.invalid", "X-CSRF-Token": entered.json()["csrf_token"]}
        assert (await admin.post("auth/logout", headers=headers)).status_code == 204
        assert (await login(admin)).status_code == 200
        project(cfg.admin_enterprise_id)
        result = await admin.get("audit")
        assert "private-login-marker" not in result.text
        assert [(r["action"], r["actor_role"], r["result"]) for r in result.json()["items"]] == [
            ("login", "superadmin", "success"),
            ("logout", "superadmin", "success"),
            ("login", "superadmin", "success"),
            ("login_failed", "unknown", "failure"),
        ]


async def test_admin_grant_requires_staging_and_only_committed_grant_is_successful(
    audit, monkeypatch
):
    from ajazz_workbench.audit import stream
    from redis.asyncio import Redis
    from test_admin_accounts import INITIAL, open_superadmin

    cfg, _, _ = audit
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    key = stream(cfg.admin_enterprise_id)
    async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
        headers = await open_superadmin(admin)
        payload = {"username": "audit-operator", "password": INITIAL}
        await redis.rename(key, key + ":saved")
        await redis.set(key, "unavailable")
        try:
            refused = await admin.post("accounts", headers=headers, json=payload)
            assert refused.status_code == 503
            assert (await admin.get("accounts")).json()["total"] == 0
        finally:
            await redis.rename(key + ":saved", key)
        created = await admin.post("accounts", headers=headers, json=payload)
        assert created.status_code == 201
        conflict = await admin.post("accounts", headers=headers, json=payload)
        assert conflict.status_code == 409
        project(cfg.admin_enterprise_id)
        projected = await admin.get("audit")
        operations = [r for r in projected.json()["items"] if r["action"] == "create_admin_account"]
        saved = [r for r in operations if r["result"] == "success"]
        assert [(r["resource_id"], r["request_id"]) for r in saved] == [
            (created.json()["id"], created.headers["x-request-id"])
        ]
        assert any(
            r["request_id"] == conflict.headers["x-request-id"] and r["result"] == "failure"
            for r in operations
        )
        assert INITIAL not in projected.text and payload["username"] not in projected.text


async def test_employee_login_uses_verified_directory_id_and_logout_survives_staging_fault(
    audit, monkeypatch
):
    from ajazz_workbench.api.routes import workbench_auth
    from ajazz_workbench.audit import stream
    from ajazz_workbench.dingtalk import ProviderDenied, VerifiedEmployee
    from ajazz_workbench.main import api
    from redis.asyncio import Redis
    from test_auth_local_services import browser, scan

    cfg, _, _ = audit

    class Directory:
        def authorization_url(self, state):
            return "https://provider.invalid/?state=" + state

        async def employee_identity(self, code):
            if code == "deny":
                raise ProviderDenied()
            return VerifiedEmployee(
                cfg.dingtalk_corp_id, "verified/employee+1=", "Private Display Name"
            )

    monkeypatch.setitem(api.dependency_overrides, workbench_auth.get_provider, Directory)
    async with browser() as employee, client() as admin:
        assert await scan(employee, "deny") == "access_denied"
        entered = await employee.post("auth/exchange", json=await scan(employee))
        headers = {"Authorization": "Bearer " + entered.json()["access_token"]}
        assert (await employee.post("auth/logout", headers=headers)).status_code == 204
        assert (await login(admin)).status_code == 200
        project(cfg.admin_enterprise_id)
        response = await admin.get("audit")
        rows = response.json()["items"]
        assert [
            (r["action"], r["detail_json"]["actor_source"])
            for r in rows
            if r["actor_id"] == "verified/employee+1="
        ] == [("logout", "dingtalk"), ("login", "dingtalk")]
        assert any(r["action"] == "login_failed" and r["actor_id"] == "unknown" for r in rows)
        assert "Private Display Name" not in response.text
        key = stream(cfg.admin_enterprise_id)
        async with Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
            await redis.rename(key, key + ":saved")
            await redis.set(key, "unavailable")
            try:
                result = await employee.post("auth/exchange", json=await scan(employee))
                assert result.status_code == 200
                assert (
                    await employee.post(
                        "auth/logout",
                        headers={"Authorization": "Bearer " + result.json()["access_token"]},
                    )
                ).status_code == 204
            finally:
                await redis.rename(key + ":saved", key)


async def test_denied_desktop_handoff_audits_callback_and_independently_invalid_pickup(audit):
    from urllib.parse import parse_qs, urlsplit

    from test_auth_local_services import browser
    from test_workbench_auth import CHALLENGE, DESKTOP_STATE, VERIFIER

    cfg, _, _ = audit
    async with browser() as employee, client() as admin:
        launch = await employee.post(
            "auth/desktop/start",
            json={
                "state": DESKTOP_STATE,
                "code_challenge": CHALLENGE,
            },
        )
        assert launch.status_code == 200
        page = await employee.get(
            "auth/desktop/open", params={"ticket": launch.json()["browser_ticket"]}
        )
        (state,) = parse_qs(urlsplit(page.headers["location"]).query)["state"]
        denied = await employee.get(
            "auth/callback", params={"state": state, "error": "access_denied"}
        )
        assert denied.status_code == 200
        claim = {"request_id": launch.json()["request_id"], "code_verifier": VERIFIER}
        pickup = await employee.post("auth/desktop/result", json=claim)
        assert (pickup.status_code, pickup.json()["error"]) == (403, "access_denied")
        replay = await employee.post("auth/desktop/result", json=claim)
        assert (replay.status_code, replay.json()["error"]) == (400, "invalid_grant")
        assert (await login(admin)).status_code == 200
        project(cfg.admin_enterprise_id)
        rows = (await admin.get("audit")).json()["items"]
        assert [r["request_id"] for r in rows if r["action"] == "login_failed"] == [
            replay.headers["x-request-id"],
            denied.headers["x-request-id"],
        ]


async def test_directory_admin_keeps_verified_attribution_and_existing_calls_access(
    audit, monkeypatch
):
    from ajazz_admin.api.routes.dingtalk_auth import get_admin_dingtalk_provider
    from ajazz_workbench.main import api
    from test_admin_accounts import open_superadmin
    from test_admin_dingtalk import OfflineProvider, authorized_account, callback, outcome, start

    cfg, _, _ = audit
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    provider = OfflineProvider(cfg.admin_enterprise_id)
    monkeypatch.setitem(api.dependency_overrides, get_admin_dingtalk_provider, lambda: provider)
    async with client() as owner, client() as operator:
        await authorized_account(owner, await open_superadmin(owner))
        outcome(await callback(operator, await start(operator)), "success")
        assert (await operator.get("audit")).status_code == 403
        assert (await operator.get("audit/1")).status_code == 403
        assert (await operator.get("audit/1/call")).status_code == 403
        assert (await operator.get("calls")).status_code == 200
        session = (await operator.get("auth/me")).json()
        assert (
            await operator.post(
                "auth/logout",
                headers={"Origin": "https://admin.invalid", "X-CSRF-Token": session["csrf_token"]},
            )
        ).status_code == 204
        project(cfg.admin_enterprise_id)
        rows = (await owner.get("audit")).json()["items"]
        assert [(r["action"], r["actor_id"]) for r in rows if r["actor_role"] == "admin"] == [
            ("logout", provider.identity.stable_user_id),
            ("login", provider.identity.stable_user_id),
        ]


async def test_system_and_unknown_actors_never_expand_enterprise_scope(audit, monkeypatch):
    from ajazz_workbench import main
    from ajazz_workbench.config import get_settings
    from test_admin import settings

    cfg, other, _ = audit
    first = cfg.admin_enterprise_id
    domains = {}
    for enterprise in (first, other):
        configuration = configured(settings(enterprise))
        monkeypatch.setitem(main.api.dependency_overrides, get_settings, configuration)
        monkeypatch.setattr(main, "get_settings", configuration)
        async with main.lifespan(main.api), client() as admin:
            assert (await login(admin, username="same-unknown")).status_code == 401
            assert (await login(admin)).status_code == 200
            project(enterprise)
            page = (
                await admin.get("audit", params={"page_size": 1, "enterprise_id": other})
            ).json()
            assert page["total"] == 3
            rows = []
            for number in range(1, 4):
                data = (
                    await admin.get(
                        "audit", params={"page_size": 1, "page": number, "through": page["through"]}
                    )
                ).json()
                assert data["total"] == 3
                rows.extend(data["items"])
            assert [r["actor_id"] for r in rows[1:]] == ["unknown", "system"]
            assert all(r["detail_json"]["enterprise_id"] == enterprise for r in rows)
            domains[enterprise] = [r["id"] for r in rows]
            if enterprise == other:
                for record in domains[first]:
                    assert (
                        await admin.get(f"audit/{record}?enterprise_id={first}")
                    ).status_code == 404
                own = await admin.get(f"audit/{rows[-1]['id']}")
                assert own.json()["action"] == "application_start"


async def test_unavailable_dead_letters_do_not_block_fresh_login(audit):
    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import project_batch
    from redis.asyncio import Redis

    cfg, _, sessions = audit
    tenant = cfg.admin_enterprise_id
    async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
        assert (await login(admin)).status_code == 200
        await redis.set(stream(tenant) + ":dead", "unavailable")
        assert (await project_batch(redis, sessions, tenant, "worker"))[0] == 1
        assert [r["action"] for r in (await admin.get("audit")).json()["items"]] == ["login"]


async def test_quarantine_outage_preserves_bad_delivery_and_deleted_id_while_fresh_work_drains(
    audit,
):
    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import GROUP, project_batch
    from redis.asyncio import Redis
    from redis.exceptions import RedisError

    cfg, _, sessions = audit
    tenant = cfg.admin_enterprise_id
    key = stream(tenant)
    async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
        missing = await redis.xadd(key, {"event": "private-deleted-marker"})
        await redis.xgroup_create(key, GROUP, id="0")
        await redis.xreadgroup(GROUP, "interrupted", {key: ">"})
        await redis.xdel(key, missing)
        bad = await redis.xadd(key, {"event": "private-invalid-marker"})
        assert (await login(admin)).status_code == 200
        await redis.set(key + ":dead", "unavailable")
        with pytest.raises(RedisError):
            await project_batch(redis, sessions, tenant, "worker", idle_ms=0)
        rows = (await admin.get("audit")).json()["items"]
        assert [r["action"] for r in rows] == ["login"]
        pending = await redis.xpending_range(key, GROUP, "-", "+", 10)
        assert [p["message_id"] for p in pending] == [missing, bad]
        assert await redis.xrange(key, bad, bad) == [(bad, {b"event": b"private-invalid-marker"})]
        await redis.delete(key + ":dead")
        await project_batch(redis, sessions, tenant, "worker", idle_ms=0)
        assert (await redis.xpending(key, GROUP))["pending"] == 0
        assert [fields for _, fields in await redis.xrange(key + ":dead")] == [
            {b"source_id": missing, b"reason": b"deleted_pending"},
            {b"source_id": bad, b"reason": b"invalid_event"},
        ]


async def test_deleted_pending_audit_events_count_as_gaps_once(audit, tmp_path):
    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import GROUP, project_batch
    from ajazz_workbench.projection_alerts import sample
    from redis import Redis as MetricsRedis
    from redis.asyncio import Redis

    cfg, _, sessions = audit
    enterprise = cfg.admin_enterprise_id
    key = stream(enterprise)
    url = os.environ["AUTH_TEST_REDIS_URL"]
    async with client() as admin, Redis.from_url(url) as redis:
        assert (await login(admin)).status_code == 200
        assert (await admin.get("audit")).status_code == 200
        await redis.xgroup_create(key, GROUP, id="0")
        [(source, deliveries)] = await redis.xreadgroup(GROUP, "interrupted", {key: ">"})
        ids = [delivery for delivery, _ in deliveries]
        assert await redis.xdel(source, *ids) == 2
        for _ in range(2):
            await project_batch(redis, sessions, enterprise, "restarted", idle_ms=0)
        with MetricsRedis.from_url(url) as metrics:
            assert sample(metrics, enterprise, tmp_path)["audit"]["dead_letters"] == 2
        assert [fields for _, fields in await redis.xrange(key + ":dead")] == [
            {b"source_id": delivery, b"reason": b"deleted_pending"} for delivery in ids
        ]


async def test_invalid_version_and_private_payload_only_leave_safe_dead_letter_metadata(audit):
    import json

    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import GROUP
    from redis.asyncio import Redis

    cfg, _, _ = audit
    key = stream(cfg.admin_enterprise_id)
    async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
        assert (await login(admin)).status_code == 200
        [(_, fields)] = await redis.xrange(key)
        sample = json.loads(fields[b"event"])
        ids = []
        for patch in (
            {"version": True},
            {"version": 2},
            {"detail_json": {"body": "private-skill-text"}},
            {"enterprise_id": "foreign"},
            {"actor_role": "administrator"},
        ):
            ids.append(await redis.xadd(key, {"event": json.dumps(sample | patch)}))
        await redis.xgroup_create(key, GROUP, id="0")
        await redis.xreadgroup(GROUP, "interrupted", {key: ">"})
        await redis.set(key + ":dead", "unavailable")
        with pytest.raises(subprocess.CalledProcessError):
            project(cfg.admin_enterprise_id)
        assert await redis.xlen(key) >= len(ids)
        await redis.delete(key + ":dead")

        # Advance idle age only on this fixture's pending deliveries for an immediate restart.
        pending = await redis.xpending_range(key, GROUP, "-", "+", 100)
        assert len(pending) == len(ids) + 1
        await redis.xclaim(
            key, GROUP, "interrupted", 0, [p["message_id"] for p in pending], idle=60000
        )
        project(cfg.admin_enterprise_id)
        dead = [fields for _, fields in await redis.xrange(key + ":dead")]
        assert dead == [{b"source_id": item, b"reason": b"invalid_event"} for item in ids]
        assert await redis.xlen(key) == 0
        assert (await admin.get("audit")).json()["total"] == 1


async def test_account_status_audit_distinguishes_revocation_from_restoration(audit, monkeypatch):
    from test_admin_accounts import create_account, open_superadmin

    cfg, _, _ = audit
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    async with client() as admin:
        headers = await open_superadmin(admin)
        account = await create_account(admin, headers)
        for enabled in (False, True):
            response = await admin.patch(
                f"accounts/{account['id']}",
                headers=headers,
                json={"enabled": enabled, "expected_generation": account["generation"]},
            )
            assert response.status_code == 200
            account = response.json()
        project(cfg.admin_enterprise_id)
        rows = (await admin.get("audit")).json()["items"]
        assert [
            r["action"]
            for r in rows
            if r["resource_id"] == account["id"] and r["result"] == "success"
        ] == ["enable_admin_account", "disable_admin_account", "create_admin_account"]


async def test_high_impact_grant_waits_for_durable_staging(audit, monkeypatch):
    from ajazz_workbench.cache import get_redis_client
    from ajazz_workbench.main import api
    from redis.asyncio import Redis
    from test_admin_accounts import INITIAL, open_superadmin

    cfg, _, _ = audit
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    principal = "audit-" + cfg.admin_enterprise_id
    url = os.environ["AUTH_TEST_REDIS_URL"]
    async with client() as admin, Redis.from_url(url) as operator:
        headers = await open_superadmin(admin)
        await operator.acl_setuser(
            principal, enabled=True, nopass=True, keys=["*"], commands=["+@all", "-waitaof"]
        )
        try:
            async with Redis.from_url(url, username=principal, decode_responses=True) as restricted:
                monkeypatch.setitem(api.dependency_overrides, get_redis_client, lambda: restricted)
                response = await admin.post(
                    "accounts",
                    headers=headers,
                    json={"username": "no-durability", "password": INITIAL},
                )
                assert response.status_code == 503
                assert (await admin.get("accounts")).json()["total"] == 0
        finally:
            await operator.acl_deluser(principal)


async def test_stalled_outbox_reuses_delivery_while_durable_events_drain(audit, monkeypatch, tmp_path):
    from time import time

    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import project_batch
    from ajazz_workbench.projection_alerts import Alerts, Limits, sample
    from ajazz_workbench.projection_signals import instrument
    from redis import Redis as MetricsRedis
    from redis.asyncio import Redis
    from redis.exceptions import RedisError
    from test_admin_accounts import create_account, open_superadmin

    cfg, _, sessions = audit
    enterprise = cfg.admin_enterprise_id
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    url = os.environ["AUTH_TEST_REDIS_URL"]
    principal = "outbox-" + enterprise
    async with client() as admin, Redis.from_url(url) as redis:
        headers = await open_superadmin(admin)
        account = await create_account(admin, headers)
        await redis.acl_setuser(
            principal, enabled=True, nopass=True, keys=["*"], commands=["+@all", "-waitaof"]
        )
        try:
            transitions = []
            deliveries = []
            with (
                instrument("audit", tmp_path, 90),
                MetricsRedis.from_url(url) as metrics,
                Alerts(tmp_path / "alerts", Limits(window=90)) as alerts,
            ):

                def poll(now):
                    reading = sample(metrics, enterprise, tmp_path)
                    alerts.poll({"audit": reading["audit"]}, now, transitions.append)

                async with Redis.from_url(url, username=principal) as worker:
                    for attempt in range(3):
                        with pytest.raises(RedisError):
                            await project_batch(worker, sessions, enterprise, "retry", idle_ms=0)
                        [(delivery, fields)] = await redis.xrange(stream(enterprise))
                        payload = json.loads(fields[b"event"])
                        assert (payload["result"], payload["resource_id"]) == (
                            "success",
                            account["id"],
                        )
                        deliveries.append((delivery, payload["event_id"]))
                        assert deliveries[-1] == deliveries[0]
                        poll(int(time()))
                        if attempt == 0:
                            assert transitions == []
                assert [r["status"] for r in transitions] == ["firing"]
                rows = (await admin.get("audit")).json()["items"]
                assert [(r["action"], r["result"]) for r in rows] == [
                    ("create_admin_account", "attempt"), ("login", "success"),
                ]
                assert (tmp_path / "audit.repeated").read_bytes() == b""
                assert not (tmp_path / "usage.repeated").exists()
                await project_batch(redis, sessions, enterprise, "recovered", idle_ms=0)
                assert await redis.xlen(stream(enterprise)) == 0
                poll(int(time()) + 91)
                poll(int(time()) + 92)
                assert [r["status"] for r in transitions] == ["firing", "resolved"]
                for receipt in transitions:
                    assert receipt["commonLabels"] == {
                        "alertname": "ProjectionHealth",
                        "projection": "audit",
                        "reason": "writes",
                    }
                    assert enterprise not in json.dumps(receipt) and account[
                        "id"
                    ] not in json.dumps(receipt)
        finally:
            await redis.acl_deluser(principal)
        rows = (await admin.get("audit")).json()["items"]
        assert [
            r["resource_id"]
            for r in rows
            if r["action"] == "create_admin_account" and r["result"] == "success"
        ] == [account["id"]]


async def test_stalled_outbox_worker_advances_past_recent_pending_deliveries(audit, monkeypatch):
    from contextlib import aclosing

    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import GROUP, polls
    from redis.asyncio import Redis
    from test_admin_accounts import create_account, open_superadmin

    cfg, _, sessions = audit
    enterprise = cfg.admin_enterprise_id
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    url = os.environ["AUTH_TEST_REDIS_URL"]
    key = stream(enterprise)
    principal = "pending-" + enterprise
    async with client() as admin, Redis.from_url(url) as redis:
        headers = await open_superadmin(admin)
        await create_account(admin, headers)
        [(_, login_fields)] = await redis.xrange(key, count=1)
        # Redis scans up to 10 * COUNT entries per XAUTOCLAIM call.
        async with redis.pipeline(transaction=False) as pipe:
            for _ in range(1000):
                pipe.xadd(key, login_fields)
            await pipe.execute()
        assert (await admin.get("audit")).status_code == 200
        [(eligible, _)] = await redis.xrevrange(key, count=1)
        await redis.xgroup_create(key, GROUP, id="0")
        await redis.xreadgroup(GROUP, "other", {key: ">"}, count=2000)
        await redis.xclaim(key, GROUP, "interrupted", 0, [eligible], idle=2**31 + 1)
        await redis.acl_setuser(
            principal, enabled=True, nopass=True, keys=["*"], commands=["+@all", "-waitaof"]
        )
        try:
            async with (
                Redis.from_url(url, username=principal) as worker,
                aclosing(polls(worker, sessions, enterprise, "retry", idle_ms=2**31)) as batches,
            ):
                assert await anext(batches) is None
                assert await redis.xrange(key, eligible, eligible)
                assert await anext(batches) is None
                assert await redis.xrange(key, eligible, eligible) == []
                rows = (await admin.get("audit")).json()["items"]
                assert [r["action"] for r in rows] == ["audit_list"]
        finally:
            await redis.acl_deluser(principal)


async def test_release_readiness_requires_successful_audit_poll(audit):
    from pathlib import Path

    from ajazz_workbench.audit_projection import project_batch, readiness_key
    from redis.asyncio import Redis
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    cfg, _, sessions = audit
    enterprise = cfg.admin_enterprise_id
    url = os.environ["AUTH_TEST_REDIS_URL"]
    probe = Path(__file__).resolve().parents[2] / "deploy/acceptance/release_health.py"

    def ready():
        return (
            subprocess.run(
                [sys.executable, "-I", str(probe), "audit"],
                env=os.environ | {"REDIS_URL": url, "DINGTALK_CORP_ID": enterprise},
                timeout=10,
                check=False,
            ).returncode
            == 0
        )

    engine = create_async_engine(
        os.environ["ROSTER_TEST_DATABASE_URL"],
        connect_args={"server_settings": {"lock_timeout": "100ms"}},
    )
    try:
        async with client() as admin, Redis.from_url(url) as redis:
            await project_batch(redis, sessions, enterprise, "healthy-before-failure")
            assert ready()
            assert (await login(admin)).status_code == 200
            async with sessions.begin() as blocker:
                await blocker.execute(text("LOCK TABLE audit_log IN SHARE MODE"))
                with pytest.raises(DBAPIError):
                    await project_batch(redis, async_sessionmaker(engine), enterprise, "failing")
                assert not ready()
                # A fresh poll before the pending delivery reaches its reclaim age.
                await project_batch(redis, async_sessionmaker(engine), enterprise, "failing")
                assert not ready()
            # The original failed login is still pending, even if newer writes succeed.
            for _ in range(2):
                assert (await admin.get("audit")).status_code == 200
                await project_batch(redis, sessions, enterprise, "fresh", idle_ms=2**31)
                assert not ready()
            await project_batch(redis, sessions, enterprise, "recovery", idle_ms=0)
            assert ready()
            # A new enterprise has never had work; a successful empty poll is sufficient.
            enterprise = cfg.admin_enterprise_id + "-empty"
            assert not ready()
            before, micros = await redis.time()
            await project_batch(redis, sessions, enterprise, "healthy")
            expiry = await redis.pexpiretime(readiness_key(enterprise))
            after, after_micros = await redis.time()
            assert (
                before * 1000 + micros // 1000 + 15000
                <= expiry
                <= (after * 1000 + after_micros // 1000 + 15000)
            )
            assert ready()
    finally:
        await engine.dispose()


async def test_projection_retries_database_failure_and_lost_ack_with_one_visible_login(audit):
    from ajazz_workbench.audit import stream
    from ajazz_workbench.audit_projection import GROUP, project_batch
    from redis.asyncio import Redis
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    cfg, _, sessions = audit
    enterprise = cfg.admin_enterprise_id
    key = stream(enterprise)
    engine = create_async_engine(
        os.environ["ROSTER_TEST_DATABASE_URL"],
        connect_args={"server_settings": {"lock_timeout": "100ms"}},
    )
    try:
        async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
            entered = await login(admin)
            assert entered.status_code == 200
            [(delivery, fields)] = await redis.xrange(key)
            duplicate = await redis.xadd(key, fields)
            async with sessions.begin() as blocker:
                await blocker.execute(text("LOCK TABLE audit_log IN SHARE MODE"))
                with pytest.raises(DBAPIError) as failure:
                    await project_batch(redis, async_sessionmaker(engine), enterprise, "first")
                assert failure.value.orig.sqlstate == "55P03"
            assert (await redis.xpending(key, GROUP))["pending"] == 2
            principal = "worker-" + enterprise
            await redis.acl_setuser(
                principal, enabled=True, nopass=True, keys=["*"], commands=["+@all", "-xack"]
            )
            try:
                from redis.exceptions import RedisError

                async with Redis.from_url(
                    os.environ["AUTH_TEST_REDIS_URL"], username=principal
                ) as worker:
                    with pytest.raises(RedisError):
                        await project_batch(worker, sessions, enterprise, "interrupted", idle_ms=0)
                assert (await redis.xpending(key, GROUP))["pending"] == 2
                result = (await admin.get("audit")).json()
                assert result["total"] == 1
                assert result["items"][0]["request_id"] == entered.headers["x-request-id"]
            finally:
                await redis.acl_deluser(principal)
            await redis.xclaim(key, GROUP, "old", 0, [delivery, duplicate], idle=60000)
            project(enterprise)
            assert await redis.xlen(key) == 0 and (await redis.xpending(key, GROUP))["pending"] == 0
            rows = (await admin.get("audit")).json()["items"]
            assert [r["action"] for r in rows] == ["audit_list", "login"]
    finally:
        await engine.dispose()


async def test_redis_governance_change_and_audit_commit_together_without_content(audit):
    from test_admin_accounts import open_superadmin
    from test_admin_gateway_governance import GLOSSARY, UPLOAD

    cfg, _, _ = audit
    async with client() as admin:
        headers = await open_superadmin(admin)
        data = GLOSSARY | {"expected_revision": 0}
        saved = await admin.put(UPLOAD, headers=headers, json=data)
        assert saved.status_code == 200 and saved.json()["revision"] == 1
        assert (await admin.put(UPLOAD, headers=headers, json=data)).status_code == 409
        project(cfg.admin_enterprise_id)
        response = await admin.get("audit")
        rows = [r for r in response.json()["items"] if r["action"] == "admin_gateway_save_glossary"]
        assert [r["result"] for r in rows] == ["failure", "attempt", "success", "attempt"]
        assert rows[2]["request_id"] == saved.headers["x-request-id"]
        assert "private,term" not in response.text


async def test_feature_disabled_preserves_accounts_and_does_not_backfill(audit, monkeypatch):
    cfg, _, _ = audit
    monkeypatch.setenv("AUDIT_ENABLED", "false")
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    from test_admin_accounts import create_account, open_superadmin

    async with client() as admin:
        await create_account(admin, await open_superadmin(admin))
        assert (await admin.get("audit")).status_code == 503
        monkeypatch.setenv("AUDIT_ENABLED", "true")
        project(cfg.admin_enterprise_id)
        assert (await admin.get("audit")).json()["total"] == 0


async def test_employee_gateway_reply_and_quota_survive_audit_fault(
    permitted, services, monkeypatch
):
    from ajazz_workbench.audit import stream
    from test_gateway_calls import call

    monkeypatch.setenv("AUDIT_ENABLED", "true")
    http, headers, calls, ledger, policy_key, _ = permitted
    _, enterprise = services
    await ledger.set(stream(enterprise), "unavailable")
    response = await http.post("gateway/calls", headers=headers, json=call())
    assert (
        response.status_code == 200
        and response.json()["output_chunk"] == "synthetic upstream output"
    )
    assert len([c for c in calls if c[0] == "POST"]) == 1
    assert await ledger.hget(policy_key, "available_calls") == "0"


async def test_business_commit_requires_the_outbox_and_interrupted_response_replays(
    audit, monkeypatch
):
    from ajazz_workbench.db import get_db_session
    from ajazz_workbench.main import api
    from sqlalchemy import event, text
    from sqlalchemy.ext.asyncio import AsyncSession
    from test_admin_accounts import INITIAL, open_superadmin

    cfg, _, sessions = audit
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    async with client() as admin:
        headers = await open_superadmin(admin)
        payload = {"username": "transaction-operator", "password": INITIAL}

        async def timed_session():
            async with sessions() as db:
                await db.execute(text("SET LOCAL lock_timeout = '100ms'"))
                yield db

        monkeypatch.setitem(api.dependency_overrides, get_db_session, timed_session)
        async with sessions.begin() as blocker:
            await blocker.execute(text("LOCK TABLE audit_projection_outbox IN SHARE MODE"))
            blocked = await admin.post("accounts", headers=headers, json=payload)
            assert blocked.status_code == 503
        assert (await admin.get("accounts")).json()["total"] == 0

        def interrupt(session):
            raise RuntimeError("test interruption after business commit")

        event.listen(AsyncSession.sync_session_class, "after_commit", interrupt)
        try:
            interrupted = await admin.post("accounts", headers=headers, json=payload)
            assert interrupted.status_code == 500
        finally:
            event.remove(AsyncSession.sync_session_class, "after_commit", interrupt)
        (account,) = (await admin.get("accounts")).json()["items"]
        project(cfg.admin_enterprise_id)
        rows = (await admin.get("audit")).json()["items"]
        saved = [
            r for r in rows if r["action"] == "create_admin_account" and r["result"] == "success"
        ]
        assert [(r["resource_id"], r["request_id"]) for r in saved] == [
            (account["id"], interrupted.headers["x-request-id"])
        ]


async def test_migrated_audit_schema_keeps_exact_columns_and_three_indexes(audit):
    from sqlalchemy import inspect

    _, _, sessions = audit
    async with sessions() as db:

        def schema(conn):
            inspector = inspect(conn)
            return (
                [c["name"] for c in inspector.get_columns("audit_log")],
                sorted(i["column_names"] for i in inspector.get_indexes("audit_log")),
            )

        columns, indexes = await (await db.connection()).run_sync(schema)
    assert columns == [
        "id",
        "category",
        "action",
        "actor_id",
        "actor_role",
        "resource_type",
        "resource_id",
        "result",
        "detail_json",
        "ip",
        "request_id",
        "created_at",
    ]
    assert indexes == [
        ["actor_id", "created_at"],
        ["category", "created_at"],
        ["resource_type", "resource_id", "created_at"],
    ]


async def test_model_grant_records_the_winning_revision_write(writable_models, monkeypatch):
    from test_model_access_runtime import B

    monkeypatch.setenv("AUDIT_ENABLED", "true")
    admin, headers, config, _, _, _, _, _, employee, department = writable_models
    path = f"employees/{employee}/model-access"
    initial = (await admin.get(path)).json()
    change = {
        "expected_revision": initial["revision"],
        "expected_department_id": department,
        "mode": "custom",
        "model_ids": [B],
    }
    success = await admin.put(path, headers=headers, json=change)
    assert success.status_code == 200
    assert (await admin.put(path, headers=headers, json=change)).status_code == 409
    assert (await admin.get(path)).json()["effective_model_ids"] == [B]
    project(config.admin_enterprise_id)
    rows = (await admin.get("audit")).json()["items"]
    assert [r["result"] for r in rows] == ["failure", "attempt", "success", "attempt"]
    assert rows[2]["resource_id"] == employee and rows[2]["category"] == "auth"
    assert rows[2]["detail_json"]["operation_id"] == rows[3]["detail_json"]["operation_id"]
    assert rows[2]["detail_json"]["operation_id"] != rows[1]["detail_json"]["operation_id"]


async def test_roster_and_company_release_changes_keep_content_out_of_audit(audit, signing_key):
    import base64

    from test_admin_accounts import open_superadmin
    from test_company_skills import package

    cfg, _, _ = audit
    async with client() as admin:
        headers = await open_superadmin(admin)
        employee = await admin.post(
            "employees",
            headers=headers,
            json={"stable_user_id": "roster-only", "name": "Private Name"},
        )
        assert employee.status_code == 201
        encoded = base64.b64encode(package()).decode()
        from test_company_skill_routes import publish_reviewed

        release = await publish_reviewed(
            admin,
            headers,
            {
                "version": "1.0.0",
                "department_ids": [employee.json()["department_id"]],
                "package_base64": encoded,
            },
        )
        resource = release.json()["release_id"]
        assert (await admin.post(f"skills/{resource}/withdraw", headers=headers)).status_code == 200
        project(cfg.admin_enterprise_id)
        response = await admin.get("audit")
        assert all(
            value not in response.text
            for value in ("Private Name", "report-helper", "Reference data", encoded, "roster-only")
        )
        assert [
            (r["action"], r["resource_id"])
            for r in response.json()["items"]
            if r["result"] == "success"
        ] == [
            ("withdraw_skill", resource),
            ("publish_skill", resource),
            ("review_skill_security", release.json()["id"]),
            ("review_skill_content", release.json()["id"]),
            ("upload_skill", release.json()["id"]),
            ("scan_skill", release.json()["id"]),
            ("admin_create_employee", employee.json()["id"]),
            ("login", None),
        ]


async def test_employee_logout_still_revokes_unreadable_legacy_session(audit):
    from secrets import token_urlsafe

    import httpx
    from ajazz_workbench.auth_store import TicketStore
    from ajazz_workbench.main import app
    from redis.asyncio import Redis

    cfg, _, _ = audit
    handle = token_urlsafe(32)
    async with (
        Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="https://backend.invalid/api/workbench/",
        ) as employee,
    ):
        key = TicketStore(redis, cfg.dingtalk_corp_id).key("session", handle)
        await redis.set(key, "invalid-legacy-value")
        response = await employee.post("auth/logout", headers={"Authorization": "Bearer " + handle})
        assert response.status_code == 204 and not await redis.exists(key)


async def test_disabled_feature_issues_legacy_compatible_qr_cookie(audit, monkeypatch):
    from ajazz_admin.api.dependencies import COOKIE, current_policy
    from ajazz_admin.api.routes.dingtalk_auth import get_admin_dingtalk_provider
    from ajazz_workbench.main import api
    from redis.asyncio import Redis
    from test_admin_accounts import open_superadmin
    from test_admin_dingtalk import OfflineProvider, authorized_account, callback, outcome, start

    cfg, _, _ = audit
    monkeypatch.setenv("AUDIT_ENABLED", "false")
    monkeypatch.setattr(cfg, "admin_local_accounts_enabled", True)
    provider = OfflineProvider(cfg.admin_enterprise_id)
    monkeypatch.setitem(api.dependency_overrides, get_admin_dingtalk_provider, lambda: provider)
    async with client() as owner, client() as operator:
        account = await authorized_account(owner, await open_superadmin(owner))
        outcome(await callback(operator, await start(operator)), "success")
        session = (await operator.get("auth/me")).json()
        async with Redis.from_url(
            os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True
        ) as redis:
            payload = await redis.get(current_policy(cfg).session_key(operator.cookies[COOKIE]))
        # A pre-audit API accepts precisely this account authority, CSRF, account ID and revision.
        assert len(payload.split(":")) == 4
        assert payload.split(":") == [
            "local",
            session["csrf_token"],
            account["id"].replace("-", ""),
            str(account["generation"]),
        ]


async def test_model_call_projects_one_verified_summary(deployed, services, magpie, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from ajazz_workbench import gateway_calls
    from ajazz_workbench.audit import stream
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.main import api
    from ajazz_workbench.services.usage_events import _usage_keys
    from ajazz_workbench.usage_projection import project_batch
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from test_admin import settings
    from test_gateway_calls import call

    employee, headers, _, ledger, _, cfg, *_ = deployed
    enterprise = cfg.dingtalk_corp_id
    monkeypatch.setenv("AUDIT_ENABLED", "true")

    class HistoricalCall(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.now(UTC) - timedelta(days=45)

    monkeypatch.setattr(gateway_calls, "datetime", HistoricalCall)
    body = call() | {"model_policy_version": "server-1", "redaction_policy_version": "server-rules-1"}
    magpie[3]["usage"] = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
    response = await employee.post("gateway/calls", headers=headers, json=body)
    assert response.status_code == 200 and response.json()["state"] == "completed"
    request_id = response.headers["x-request-id"]
    audit_stream = stream(enterprise)
    for _, fields in await ledger.xrange(audit_stream):
        await ledger.xadd(audit_stream, fields)  # Re-deliver the actual producer payload.
    project(enterprise)
    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(enterprise)))
    async with client() as owner:
        assert (await login(owner)).status_code == 200
        rows = (await owner.get("audit")).json()["items"]
        assert len(rows) == 1
        summary = rows[0]
        assert (summary["category"], summary["actor_role"], summary["actor_id"], summary["result"]) == (
            "model", "employee", "union-id", "completed",
        )
        assert summary["resource_id"] == "fixture/employee-chat"
        assert summary["request_id"] == request_id
        assert summary["detail_json"] == {
            "enterprise_id": enterprise, "actor_source": "dingtalk", "request_id": request_id,
        }
        link = f'audit/{summary["id"]}/call'
        assert (await owner.get(link)).status_code == 404  # Usage worker has not run yet.
        usage_stream, _ = _usage_keys(enterprise)
        # Simulate a second enterprise projecting the exact same IDs first.
        other = enterprise + "-other"
        other_stream, _ = _usage_keys(other)
        for _, fields in await ledger.xrange(usage_stream):
            wire = json.loads(fields["event"]) | {"enterprise_id": other}
            await ledger.xadd(other_stream, {"event": json.dumps(wire)})
        await project_batch(ledger, async_sessionmaker(services[0]), other, consumer="other-test")
        assert (await owner.get(link, params={"enterprise_id": other})).status_code == 404
        for _, fields in await ledger.xrange(usage_stream):
            await ledger.xadd(usage_stream, fields)
        await project_batch(ledger, async_sessionmaker(services[0]), enterprise, consumer="model-test")
        detail = await owner.get(link)
        assert detail.status_code == 200, detail.text
        assert datetime.fromisoformat(summary["created_at"]) == datetime.fromisoformat(detail.json()["started_at"])
        assert detail.json().get("request_id") == request_id
        assert detail.json()["call_id"] == body["call_id"]
        assert detail.json()["queue_wait_ms"] is None
        assert detail.json()["employee_name"] == "扫码员工"
        assert detail.json()["total_tokens"] == 8
        assert (await owner.get("calls", params={"call_id": body["call_id"]})).json()["total"] == 0
        project(enterprise)
        reads = (await owner.get("audit")).json()["items"]
        assert [r["result"] for r in reads if r["action"] == "audit_detail" and r["resource_id"] == str(summary["id"])] == [
            "success", "failure", "failure",
        ]
        unrelated = next(r for r in reads if r["action"] == "login")
        assert (await owner.get(f'audit/{unrelated["id"]}/call')).status_code == 404
        monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(other)))
        async with client() as other_owner:
            assert (await login(other_owner)).status_code == 200
            assert (await other_owner.get(link)).status_code == 404
