"""Exercise real admin sessions, governance evaluation and atomic Redis writes."""

import asyncio
import logging
import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from ajazz_admin.api.dependencies import current_policy
from ajazz_admin.services.admin_accounts import AdminAccounts, Authorization
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import get_settings
from ajazz_workbench.contracts.gateway_governance import GovernancePolicy
from ajazz_workbench.db import get_db_session
from ajazz_workbench.gateway_governance import apply_text
from ajazz_workbench.main import api
from ajazz_workbench.repositories.gateway_governance import policy_key, read_policy
from redis.asyncio import Redis
from test_admin import ORIGIN, USER, client, login, settings

POLICY = "gateway/policy"
EVENTS = "gateway/governance-events"
UPLOAD = "gateway/glossary"
TEST = "gateway/test"
REDACTION = {
    "enabled": True,
    "fields": ["message", "tool"],
    "kinds": ["email", "phone", "identity", "bank_card", "secret", "ipv4"],
    "replacement": "[hidden]",
}
PROTECTION = {"requests_per_minute": 600, "timeout_seconds": 120, "connect_retries": 2}
GLOSSARY = {
    "action": "replace",
    "name": "local.csv",
    "format": "csv",
    "enabled": True,
    "content": '﻿术语\r\n"private,term"\r\n\n 内部 \n内部\n',
}


@pytest.fixture
async def governance(monkeypatch, request):
    url = os.getenv("AUTH_TEST_REDIS_URL")
    if not url:
        pytest.skip("Requires disposable Redis on loopback")
    assert urlsplit(url).hostname == "127.0.0.1"
    corp = uuid4().hex
    cfg = settings(corp, app_env="test", admin_local_accounts_enabled=True)
    role = getattr(request, "param", "superadmin")
    # Only the account database is stubbed. Login, cookies, session checks and CSRF are real.
    account = Authorization(uuid4(), 1)
    monkeypatch.setattr(AdminAccounts, "authenticate", AsyncMock(return_value=account))
    monkeypatch.setattr(AdminAccounts, "is_current", AsyncMock(return_value=True))
    monkeypatch.setitem(api.dependency_overrides, get_db_session, object)
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: cfg)
    policy = current_policy(cfg)
    actor = str(account.account_id) if role == "admin" else policy.actor
    async with Redis.from_url(url, decode_responses=True) as redis, client() as admin:
        monkeypatch.setitem(api.dependency_overrides, get_redis_client, lambda: redis)
        try:
            signed_in = await login(admin, username="operator" if role == "admin" else USER)
            assert signed_in.status_code == 200
            assert (await admin.get("auth/me")).json()["role"] == role
            headers = {"Origin": ORIGIN, "X-CSRF-Token": signed_in.json()["csrf_token"]}
            yield admin, headers, redis, corp, actor
        finally:
            for prefix in (policy.prefix, f"gateway:{corp}"):
                keys = [key async for key in redis.scan_iter(match=prefix + ":*")]
                if keys:
                    await redis.delete(*keys)


@pytest.mark.parametrize("governance", ["admin", "superadmin"], indirect=True)
async def test_authenticated_groups_and_tests_use_same_enterprise_revision(governance):
    admin, headers, redis, corp, actor = governance
    initial = await admin.get(POLICY)
    assert initial.status_code == 200
    assert initial.headers["cache-control"] == "no-store"
    default = initial.json()
    assert default["revision"] == 0 and not default["redaction"]["enabled"]
    assert default["glossary"] is None
    assert default["protection"] == {
        "requests_per_minute": None,
        "timeout_seconds": None,
        "connect_retries": 0,
    }
    assert (await admin.get(EVENTS)).json() == {"items": []}
    requests = (
        ("PUT", POLICY, {"expected_revision": 0, "redaction": REDACTION}),
        ("PUT", UPLOAD, {"expected_revision": 1, **GLOSSARY}),
        ("POST", TEST, {"expected_revision": 2, "field": "tool", "text": "a@example.org"}),
    )
    async with client() as employee:
        employee.headers.update({"Authorization": "Bearer desktop-only"})
        for path in (POLICY, EVENTS):
            assert (await employee.get(path)).status_code == 401
        for method, path, data in requests:
            assert (
                await employee.request(method, path, headers=headers, json=data)
            ).status_code == 401
            for bad in ({"Origin": ORIGIN}, headers | {"Origin": "https://other.invalid"}):
                assert (
                    await admin.request(method, path, headers=bad, json=data)
                ).status_code == 403
            response = await admin.request(method, path, headers=headers, json=data)
            assert response.status_code == 200
    assert response.json() == {
        "revision": 2,
        "disposition": "masked",
        "hit_count": 1,
        "preview": "[hidden]",
    }
    saved = await admin.put(
        POLICY, headers=headers, json={"expected_revision": 2, "protection": PROTECTION}
    )
    assert (
        saved.json()
        == (await admin.get(POLICY)).json()
        == {
            "revision": 3,
            "redaction": REDACTION,
            "protection": PROTECTION,
            "glossary": {"name": "local.csv", "count": 2, "enabled": True},
        }
    )
    for method, path, data in requests:
        assert (await admin.request(method, path, headers=headers, json=data)).status_code == 409
    records = (await admin.get(EVENTS)).json()["items"]
    assert [(e["revision"], e["action"], e["outcome"]) for e in records] == [
        (3, "protection", "saved"),
        (2, "test", "masked"),
        (2, "glossary_replace", "saved"),
        (1, "redaction", "saved"),
    ]
    assert records[1]["hit_count"] == 1
    for event in records:
        assert event["actor"] == actor
        assert datetime.fromisoformat(event["occurred_at"]).utcoffset() == timedelta(0)
        assert set(event) == {"action", "actor", "outcome", "occurred_at", "revision"} | (
            {"hit_count"} if event["action"] == "test" else set()
        )
    assert (await admin.get(EVENTS + "?limit=2&offset=1")).json()["items"] == records[1:3]

    assert await redis.ttl(policy_key(corp)) == -1
    assert await redis.hget(policy_key(corp), "revision") == "3"
    assert (await read_policy(redis, uuid4().hex)).revision == 0


async def test_glossary_literal_block_without_redaction_and_metadata_only(governance, caplog):
    admin, headers, redis, corp, _ = governance
    caplog.set_level(logging.INFO)
    redaction = REDACTION | {"enabled": False}
    await admin.put(POLICY, headers=headers, json={"expected_revision": 0, "redaction": redaction})
    sample = "synthetic private,term and 内部"
    for revision, change, blocked in (
        (2, GLOSSARY, True),
        (3, {"action": "disable"}, False),
        (4, {"action": "enable"}, True),
        (5, GLOSSARY | {"format": "txt", "content": "a.*z\na.*z\n", "name": "a.txt"}, False),
        (6, {"action": "remove"}, False),
    ):
        saved = await admin.put(
            UPLOAD, headers=headers, json={"expected_revision": revision - 1, **change}
        )
        assert saved.json()["revision"] == revision
        for field in ("message", "tool", "system"):
            result = await admin.post(
                TEST,
                headers=headers,
                json={"expected_revision": revision, "field": field, "text": sample},
            )
            if blocked and field != "system":
                assert result.json() == {
                    "revision": revision,
                    "disposition": "blocked",
                    "hit_count": 2,
                }
            else:
                assert result.json() == {
                    "revision": revision,
                    "disposition": "passed",
                    "hit_count": 0,
                    "preview": sample,
                }
    assert saved.json()["glossary"] is None
    events = await admin.get(EVENTS)
    for private in ("synthetic", "private,term", "local.csv", "内部", "[hidden]"):
        assert private not in events.text + caplog.text
    assert not [k async for k in redis.scan_iter(match=f"gateway:{corp}:call:*")]


async def test_bad_documents_and_group_shapes_cannot_change_effective_state(governance, caplog):
    admin, headers, *_ = governance
    before = (await admin.get(POLICY)).json()
    for patch in (
        {"content": "术语\n\n"},
        {"content": "sensitive,extra"},
        {"content": '"unterminated'},
        {"content": '"nested\nline"'},
        {"content": "bad\x00entry"},
        {"content": "x" * 81},
        {"content": "测\n" * 16385},
        {"content": "\n".join(str(i) for i in range(501))},
        {"format": "xml"},
        {"enabled": 1},
        {"name": " "},
        {"action": "disable"},
    ):
        response = await admin.put(
            UPLOAD, headers=headers, json={"expected_revision": 0, **GLOSSARY, **patch}
        )
        assert response.status_code == 422
        assert "sensitive" not in response.text + caplog.text
    for raw in (b"\xff", b"\\ud800"):
        invalid = (
            b'{"expected_revision":0,"action":"replace","format":"txt","name":"test","enabled":true,"content":"sensitive'
            + raw
            + b'"}'
        )
        result = await admin.put(
            UPLOAD, headers=headers | {"Content-Type": "application/json"}, content=invalid
        )
        assert result.status_code == 422 and "sensitive" not in result.text + caplog.text
    for change in (
        {},
        {"redaction": REDACTION, "protection": PROTECTION},
        {"protection": PROTECTION | {"requests_per_minute": 601}},
        {"protection": PROTECTION | {"requests_per_minute": 0}},
        {"protection": PROTECTION | {"timeout_seconds": 121}},
        {"protection": PROTECTION | {"timeout_seconds": False}},
        {"protection": PROTECTION | {"connect_retries": 3}},
        {"redaction": REDACTION | {"fields": ["unknown"]}},
        {"redaction": REDACTION | {"kinds": ["email", "email"]}},
        {"redaction": REDACTION | {"replacement": " "}},
        {"redaction": REDACTION, "expected_revision": False},
        {"redaction": REDACTION, "enterprise_id": "other"},
    ):
        response = await admin.put(POLICY, headers=headers, json={"expected_revision": 0, **change})
        assert response.status_code == 422
    result = await admin.post(
        TEST, headers=headers, json={"expected_revision": 0, "field": "message", "text": "t" * 8001}
    )
    assert result.status_code == 422
    assert (await admin.get(POLICY)).json() == before
    assert (await admin.get(EVENTS)).json() == {"items": []}


async def test_concurrent_save_and_corrupt_sources_cannot_partially_commit(governance):
    admin, headers, redis, corp, _ = governance
    writes = await asyncio.gather(
        *(
            admin.put(POLICY, headers=headers, json={"expected_revision": 0, **patch})
            for patch in ({"redaction": REDACTION}, {"protection": PROTECTION})
        )
    )
    assert sorted(r.status_code for r in writes) == [200, 409]
    winning = next(r.json() for r in writes if r.status_code == 200)
    assert (await admin.get(POLICY)).json() == winning
    assert len((await admin.get(EVENTS)).json()["items"]) == 1

    key = policy_key(corp)
    source = await redis.hgetall(key)
    await redis.set(key + ":events", "wrong-type")
    change = {"expected_revision": 1, "protection": PROTECTION}
    assert (await admin.put(POLICY, headers=headers, json=change)).status_code == 503
    assert (await admin.get(POLICY)).json() == winning
    await redis.delete(key + ":events")
    for broken in (
        {"revision": "1"},
        {"policy": source["policy"]},
        source | {"revision": "2"},
        source | {"policy": "{}"},
    ):
        await redis.delete(key)
        await redis.hset(key, mapping=broken)
        assert (await admin.get(POLICY)).status_code == 503
        assert (await admin.put(POLICY, headers=headers, json=change)).status_code == 503
        assert await redis.hgetall(key) == broken
    assert (await admin.get(EVENTS)).json() == {"items": []}


async def test_midflight_revision_change_never_records_a_stale_preview(governance, monkeypatch):
    admin, headers, redis, corp, _ = governance
    key = policy_key(corp)
    original = redis.eval

    async def interleave(script, numkeys, *args):
        if args[0] == key:
            monkeypatch.setattr(redis, "eval", original)
            change = {"expected_revision": 0, "redaction": REDACTION}
            assert (await admin.put(POLICY, headers=headers, json=change)).status_code == 200
        return await original(script, numkeys, *args)

    monkeypatch.setattr(redis, "eval", interleave)
    sample = {"expected_revision": 0, "field": "message", "text": "sensitive@example.org"}
    stale = await admin.post(TEST, headers=headers, json=sample)
    assert stale.status_code == 409 and "sensitive" not in stale.text
    assert [r["action"] for r in (await admin.get(EVENTS)).json()["items"]] == ["redaction"]

    async def corrupt(script, numkeys, *args):
        if args[0] == key:
            await redis.hset(key, "policy", "invalid-source")
        return await original(script, numkeys, *args)

    monkeypatch.setattr(redis, "eval", corrupt)
    change = {"expected_revision": 1, "protection": PROTECTION}
    assert (await admin.put(POLICY, headers=headers, json=change)).status_code == 503
    assert await redis.hgetall(key) == {"revision": "1", "policy": "invalid-source"}
    assert await redis.llen(key + ":events") == 1


async def test_upload_limits_inclusive_and_glossary_precedes_overlapping_masks(governance):
    admin, headers, *_ = governance
    terms = ["a@example.org", "x" * 80] + [str(i) for i in range(498)]
    document = "\n".join(terms + [terms[1]]).ljust(65536, "\n")
    body = {**GLOSSARY, "expected_revision": 0, "content": document}
    saved = await admin.put(UPLOAD, headers=headers, json=body)
    assert saved.json()["glossary"]["count"] == 500
    change = {"expected_revision": 1, "redaction": REDACTION}
    await admin.put(POLICY, headers=headers, json=change)
    sample = {"expected_revision": 2, "field": "tool", "text": "a@example.org"}
    blocked = await admin.post(TEST, headers=headers, json=sample)
    assert blocked.json() == {"disposition": "blocked", "revision": 2, "hit_count": 1}
    await admin.put(UPLOAD, headers=headers, json={"action": "disable", "expected_revision": 2})
    sample.update(expected_revision=3, text="11010119900101001X token=a@example.org")
    masked = await admin.post(TEST, headers=headers, json=sample)
    assert masked.json() == {
        "disposition": "masked",
        "revision": 3,
        "hit_count": 2,
        "preview": "[hidden] [hidden]",
    }


async def test_event_history_is_bounded_without_changing_the_policy_revision(governance):
    admin, headers, redis, corp, actor = governance
    sample = {"expected_revision": 0, "field": "message", "text": "x" * 8000}
    assert (await admin.post(TEST, headers=headers, json=sample)).status_code == 200

    key = policy_key(corp) + ":events"
    event = await redis.lindex(key, 0)
    assert actor in event and "xxxx" not in event
    await redis.rpush(key, *([event] * 999))
    assert (await admin.post(TEST, headers=headers, json=sample)).status_code == 200
    assert await redis.llen(key) == 1000
    assert (await admin.get(POLICY)).json()["revision"] == 0


@pytest.mark.parametrize(
    "kind, sample",
    [
        ("email", "a.b+work@example.org"),
        ("phone", "13812345678"),
        ("identity", "11010119900101001X"),
        ("bank_card", "4111111111111111"),
        ("ipv4", "192.0.2.1"),
        ("secret", "Bearer some.opaque-token"),
        ("secret", "sk-synthetic_1234"),
        ("secret", "api_key=synthetic"),
    ],
)
def test_rule_masks_only_selected_kind_and_uses_literal_replacement(kind, sample):
    policy = GovernancePolicy(
        revision=1,
        glossary=None,
        protection=PROTECTION,
        redaction=REDACTION | {"kinds": [kind], "replacement": r"\1"},
    )
    result = apply_text(policy, "tool", f"中文{sample} | {sample}。")
    assert result.disposition == "masked" and result.hit_count == 2
    assert result.preview == r"中文\1 | \1。"
    assert apply_text(policy, "system", sample).preview == sample
    assert apply_text(policy, "tool", "999.1.2.3 / 01234567890123456789").hit_count == 0
