import json
import os
import subprocess
import sys
from uuid import UUID

import pytest
from ajazz_workbench.audit import stream
from redis.asyncio import Redis
from test_admin import client
from test_admin import deployment as deployment  # noqa: PLC0414 -- fixture
from test_admin_accounts import open_superadmin
from test_admin_gateway_governance import GLOSSARY, UPLOAD
from test_platform_audit import project


async def test_config_target_survives_conflict_and_edit_requires_durable_admission(
    deployment, monkeypatch
):
    cfg, _, _ = deployment
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    async with client() as admin, Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as redis:
        headers = await open_superadmin(admin)
        change = GLOSSARY | {"expected_revision": 0}
        key = stream(cfg.admin_enterprise_id)
        await redis.rename(key, key + ":saved")
        await redis.set(key, "unavailable")
        try:
            assert (await admin.put(UPLOAD, headers=headers, json=change)).status_code == 503
            assert (await admin.get("gateway/policy")).json()["revision"] == 0
        finally:
            await redis.rename(key + ":saved", key)
        saved = await admin.put(UPLOAD, headers=headers, json=change)
        conflict = await admin.put(UPLOAD, headers=headers, json=change)
        assert (saved.status_code, conflict.status_code) == (200, 409)
        project(cfg.admin_enterprise_id)
        response = await admin.get("audit")
        rows = [r for r in response.json()["items"] if r["action"] == "admin_gateway_save_glossary"]
        assert [r["result"] for r in rows] == ["failure", "attempt", "success", "attempt"]
        target = rows[0]["resource_id"]
        assert target and UUID(target) and all(r["resource_id"] == target for r in rows)
        assert rows[0]["request_id"] == conflict.headers["x-request-id"]
        assert rows[2]["request_id"] == saved.headers["x-request-id"]
        assert all(r["actor_role"] == "superadmin" and r["category"] == "system" for r in rows)
        assert GLOSSARY["content"] not in response.text


def deliver(enterprise, receipt):
    return subprocess.run(
        [sys.executable, "-I", "-m", "ajazz_workbench.system_operation"],
        input=json.dumps(receipt),
        text=True,
        capture_output=True,
        timeout=12,
        check=False,
        env=os.environ
        | {"DINGTALK_CORP_ID": enterprise, "REDIS_URL": os.environ["AUTH_TEST_REDIS_URL"]},
    )


@pytest.mark.parametrize(
    ("service", "action", "target_type", "code", "outcome"),
    [
        ("deploy-api", "deploy", "application", 0, "success"),
        ("restart-api", "restart", "application", 3, "failure"),
        ("backup-postgres", "backup", "database_backup", 9, "failure"),
        ("cleanup-postgres", "cleanup", "database_backup", 0, "success"),
    ],
)
async def test_completed_job_replay_is_scoped_and_uses_original_exit_time(
    deployment,
    monkeypatch,
    service,
    action,
    target_type,
    code,
    outcome,
):
    cfg, _, _ = deployment
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    enterprise = cfg.admin_enterprise_id
    receipt = {
        "enterprise": enterprise,
        "service": service,
        "container": "a" * 64,
        "finished": "2026-12-01T03:04:05.987654321Z",
        "status": "exited",
        "exit_code": code,
    }
    async with client() as admin:
        await open_superadmin(admin)
        for _ in range(2):
            assert deliver(enterprise, receipt).returncode == 0
            project(enterprise)
        rows = (await admin.get("audit")).json()["items"]
        completed = [r for r in rows if r["action"] == action]
        assert len(completed) == 1
        row = completed[0]
        assert (
            row["category"],
            row["actor_id"],
            row["actor_role"],
            row["resource_type"],
            row["result"],
        ) == ("system", "system", "system", target_type, outcome)
        assert UUID(row["resource_id"]) and row["created_at"].startswith(
            "2026-12-01T03:04:05.987654"
        )
        assert row["detail_json"].keys() == {"enterprise_id", "actor_source", "operation_id"}
        assert row["detail_json"]["enterprise_id"] == enterprise


async def test_gateway_policy_publisher_requires_durable_admission(
    deployment, monkeypatch, tmp_path
):
    from uuid import uuid4

    from ajazz_workbench.gateway_deployment import DeploymentUnavailable, publish
    from redis.exceptions import RedisError
    from test_gateway_deployment import write_deployment

    cfg, _, _ = deployment
    enterprise = cfg.admin_enterprise_id
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    settings, path, _ = write_deployment(
        tmp_path, enterprise, "http://magpie:41000", str(uuid4()), str(uuid4())
    )
    async with (
        client() as admin,
        Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True) as redis,
    ):
        await open_superadmin(admin)
        key = stream(enterprise)
        await redis.rename(key, key + ":saved")
        await redis.set(key, "unavailable")
        try:
            with pytest.raises(RedisError):
                await publish(settings, redis, actor="fixture-operator")
        finally:
            await redis.rename(key + ":saved", key)
        assert await publish(settings, redis, actor="fixture-operator") == "published"
        path.write_text("invalid-private-config")
        with pytest.raises(DeploymentUnavailable):
            await publish(settings, redis, actor="fixture-operator")
        project(enterprise)
        reply = await admin.get("audit")
        rows = [r for r in reply.json()["items"] if r["action"] == "publish_gateway_policy"]
        assert [r["result"] for r in rows] == ["failure", "attempt", "success", "attempt"]
        assert all(
            r["resource_id"] == rows[0]["resource_id"] and r["actor_id"] == "system" for r in rows
        )
        assert rows[0]["resource_id"] and "invalid-private-config" not in reply.text


async def test_operator_rejects_foreign_unfinished_or_private_completion(deployment, monkeypatch):
    cfg, other, _ = deployment
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    enterprise = cfg.admin_enterprise_id
    receipt = {
        "enterprise": enterprise,
        "service": "backup-postgres",
        "container": "f" * 64,
        "finished": "2026-12-01T03:04:05.123456789Z",
        "status": "exited",
        "exit_code": 0,
    }
    async with client() as admin:
        await open_superadmin(admin)
        for patch in (
            {"enterprise": other},
            {"status": "running"},
            {"service": "arbitrary"},
            {"exit_code": False},
            {"stderr": "private diagnostic marker"},
        ):
            process = deliver(enterprise, receipt | patch)
            assert process.returncode != 0 and "private diagnostic marker" not in process.stderr
        project(enterprise)
        assert [r["action"] for r in (await admin.get("audit")).json()["items"]] == ["login"]


async def test_distinct_exits_in_same_microsecond_survive_duplicate_delivery(
    deployment, monkeypatch
):
    cfg, _, _ = deployment
    enterprise = cfg.admin_enterprise_id
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    receipt = {
        "enterprise": enterprise,
        "service": "restart-api",
        "container": "b" * 64,
        "status": "exited",
        "exit_code": 0,
    }
    async with client() as admin:
        await open_superadmin(admin)
        for nanoseconds in ("000000001", "000000002", "000000001"):
            assert (
                deliver(
                    enterprise, receipt | {"finished": "2026-12-01T12:00:00." + nanoseconds + "Z"}
                ).returncode
                == 0
            )
        project(enterprise)
        rows = [r for r in (await admin.get("audit")).json()["items"] if r["action"] == "restart"]
        assert len(rows) == 2 and len({r["detail_json"]["operation_id"] for r in rows}) == 2
        assert rows[0]["resource_id"] == rows[1]["resource_id"]
