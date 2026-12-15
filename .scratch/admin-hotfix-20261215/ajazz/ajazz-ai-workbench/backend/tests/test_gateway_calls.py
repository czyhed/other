"""Gateway admission through the employee HTTP interface, on disposable loopback services."""

import asyncio
import json
import os
from uuid import UUID, uuid4

import pytest
from ajazz_workbench.auth_store import EMPLOYEE_SESSION_TTL, TicketStore
from ajazz_workbench.gateway_deployment import publish
from ajazz_workbench.models import Employee
from ajazz_workbench.repositories.roster import ensure_employee
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_auth_local_services import browser, configure_test_policy, employee_session


def call():
    return {
        "model_id": "fixture/employee-chat",
        "task_id": str(uuid4()),
        "call_id": str(uuid4()),
        "session_ref": "session",
        "model_policy_version": "test-2026-01",
        "redaction_policy_version": "rules-1",
        "source": "text",
        "capability": {"text": True},
        "payload": {
            "prompt": "say synthetic-private",
            "processed_context": "note synthetic-private",
        },
    }


@pytest.fixture
async def permitted(services, magpie, monkeypatch):
    engine, corp = services
    origin, _, calls, _ = magpie
    async with (
        browser() as client,
        Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True) as ledger,
    ):
        headers, employee_id = await employee_session(client)
        configure_test_policy(monkeypatch, corp, origin, employee_id)
        async with AsyncSession(engine) as session:
            dept = await session.scalar(
                select(Employee.department_id).where(Employee.enterprise_id == corp)
            )
        key = f"gateway-test:{corp}:department:{dept}"
        await ledger.hset(
            f"gateway-test:{corp}:employee:{employee_id}", "fixture/employee-chat", "test-2026-01"
        )
        await ledger.hset(
            key,
            mapping={
                "available_calls": 1,
                "policy": json.dumps(
                    {
                        "model_ids": ["fixture/employee-chat"],
                        "redaction_version": "rules-1",
                        "mask_literals": ["synthetic-private"],
                    }
                ),
            },
        )
        try:
            yield client, headers, calls, ledger, key, employee_id
        finally:
            async for item in ledger.scan_iter(match=f"gateway-test:{corp}:*"):
                await ledger.delete(item)


@pytest.fixture
async def govern(deployed):
    _, _, _, ledger, prefix, *_ = deployed

    async def save(*, revision=1, terms=(), fields=("message", "system", "tool"), **protection):
        policy = {
            "revision": revision,
            "redaction": {
                "enabled": True, "fields": fields, "kinds": ["email"], "replacement": "[hidden]",
            },
            "glossary": {"enabled": True, "name": "test.txt", "terms": terms} if terms else None,
            "protection": {
                "requests_per_minute": None, "timeout_seconds": None, "connect_retries": 0,
                **protection,
            },
        }
        await ledger.hset(
            f"{prefix}:governance", mapping={"revision": revision, "policy": json.dumps(policy)}
        )

    return save


@pytest.mark.parametrize("change", ["first-save", "update", "corrupt"])
async def test_governance_must_be_readable_and_current_at_reservation(
    deployed, govern, monkeypatch, change,
):
    from ajazz_workbench import gateway_calls

    client, headers, calls, ledger, prefix, _, _, document = deployed
    if change == "corrupt":
        await ledger.hset(f"{prefix}:governance", mapping={"revision": "1", "policy": "{"})
    else:
        if change == "update":
            await govern()
        original = Redis.eval

        async def race(redis, script, *args):
            if script == gateway_calls._RESERVE:
                await govern(revision=2 if change == "update" else 1, terms=["synthetic-private"])
            return await original(redis, script, *args)

        monkeypatch.setattr(Redis, "eval", race)
    request = call()
    request["model_policy_version"] = document["version"]
    del request["redaction_policy_version"]
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == (503 if change == "corrupt" else 409), response.text
    assert not [row for row in calls if row[0] == "POST"]
    department = next(iter(document["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "available_calls") == "1"
    assert not await ledger.exists(f"{prefix}:call:{request['call_id']}")


async def test_governance_concurrent_buckets_are_per_employee_not_department(deployed, services, govern):
    client, desktop, calls, ledger, prefix, settings, path, document = deployed
    engine, enterprise = services
    department = next(iter(document["departments"]))
    async with AsyncSession(engine) as session:
        other, _ = await ensure_employee(
            session, enterprise_id=enterprise, stable_user_id="other-verified",
            name="Other employee", department_id=UUID(department), verified=True,
        )
        await session.commit()
    handle = await TicketStore(ledger, enterprise).issue(
        "session", {"uid": "other-verified", "employee": str(other.employee_id)}, EMPLOYEE_SESSION_TTL,
    )
    document["version"] = "two-employees"
    document["employee_models"][str(other.employee_id)] = ["fixture/employee-chat"]
    document["departments"][department]["call_limit"] = None
    path.write_text(json.dumps(document))
    await publish(settings, ledger, actor="fixture-operator")
    await govern(requests_per_minute=1, fields=["message"])

    async def ask(headers):
        request = call()
        request["model_policy_version"] = document["version"]
        del request["redaction_policy_version"]
        request["payload"]["prompt"] = "employee@example.org"
        return await client.post("gateway/calls", headers=headers, json=request)

    replies = await asyncio.gather(
        ask(desktop), ask(desktop), ask(desktop), ask({"Authorization": "Bearer " + handle}),
    )
    assert sorted(r.status_code for r in replies[:3]) == [200, 429, 429]
    assert replies[3].status_code == 200, replies[3].text
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "2"
    assert [r[3]["messages"][0]["content"] for r in calls if r[0] == "POST"] == [
        "note [REDACTED]\n\n[hidden]",
    ] * 2


async def test_only_redacted_task_content_reaches_the_gateway(permitted):
    client, headers, calls, ledger, key, _ = permitted
    request = call()
    # An employee's stated department cannot select a different quota or policy.
    request["department_id"] = str(uuid4())
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 200, response.text
    assert response.json()["output_chunk"] == "synthetic upstream output"
    assert "magpie-synthetic-workbench" not in response.text
    posts = [r[3] for r in calls if r[0] == "POST"]
    assert len(posts) == 1
    assert posts[0]["messages"] == [
        {"role": "user", "content": "note [REDACTED]\n\nsay [REDACTED]"}
    ]
    assert await ledger.hget(key, "available_calls") == "0"
    metadata = await ledger.hgetall(key.split(":department:")[0] + ":call:" + request["call_id"])
    assert metadata["department_id"] == key.split(":")[-1]
    assert metadata["policy_version"] == "test-2026-01"
    assert all(word not in str(metadata) for word in ["say ", "note ", "synthetic upstream output"])


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("disabled", 403),
        ("logged-out", 401),
        ("missing-employee-grant", 403),
        ("withdrawn-model", 403),
        ("withdrawn-department-grant", 403),
        ("wrong-department-only", 403),
        ("no-quota", 429),
        ("unconfirmed-rules", 403),
        ("no-effective-rules", 403),
        ("redaction-failed", 403),
        ("stale-model-policy", 403),
        ("production", 503),
        ("routing-override", 400),
        ("image", 400),
        ("too-large", 400),
    ],
)
async def test_next_denied_call_never_dispatches(
    change, expected, permitted, services, magpie, monkeypatch
):
    client, headers, calls, ledger, key, employee_id = permitted
    engine, corp = services
    origin, catalog, _, _ = magpie
    request = call()
    if change == "disabled":
        async with AsyncSession(engine) as session:
            employee = await session.scalar(select(Employee).where(Employee.enterprise_id == corp))
            employee.status = "disabled"
            await session.commit()
    elif change == "logged-out":
        assert (await client.post("auth/logout", headers=headers)).status_code == 204
    elif change == "missing-employee-grant":
        configure_test_policy(monkeypatch, corp, origin, str(uuid4()))
    elif change == "withdrawn-model":
        catalog.pop(0)
    elif change == "production":
        configure_test_policy(monkeypatch, corp, origin, employee_id, app_env="production")
    elif change == "wrong-department-only":
        request["department_id"] = str(uuid4())
        await ledger.rename(key, key.rsplit(":", 1)[0] + ":" + request["department_id"])
    elif change == "no-quota":
        await ledger.hset(key, "available_calls", 0)
    elif change == "no-effective-rules":
        del request["redaction_policy_version"]
        await ledger.hdel(key, "policy")
    elif change == "unconfirmed-rules":
        request["redaction_policy_version"] = "not-effective"
    elif change in ("redaction-failed", "withdrawn-department-grant"):
        policy = json.loads(await ledger.hget(key, "policy"))
        if change == "redaction-failed":
            policy["mask_literals"].append("REDACTED")
        else:
            policy["model_ids"] = []
        await ledger.hset(key, "policy", json.dumps(policy))
    elif change == "stale-model-policy":
        request["model_policy_version"] = "yesterday"
    elif change == "routing-override":
        request["provider_key"] = "fixture-secret-not-for-a-response"
    elif change == "image":
        request["capability"]["image"] = True
    elif change == "too-large":
        request["payload"]["prompt"] = "a" * 32769
    budget_before = await ledger.hget(key, "available_calls")
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert await ledger.hget(key, "available_calls") == budget_before
    assert response.status_code == expected, response.text
    assert "fixture-secret" not in response.text
    assert [r for r in calls if r[0] == "POST"] == []


async def test_server_selects_latest_department_rules_when_client_sends_no_version(permitted):
    client, headers, calls, ledger, key, _ = permitted
    await ledger.hset(key, "available_calls", 2)
    for index, version in enumerate(("rules-1", "rules-2")):
        if index:
            policy = json.loads(await ledger.hget(key, "policy"))
            policy.update(redaction_version=version, mask_literals=["next-private"])
            await ledger.hset(key, "policy", json.dumps(policy))
        request = call()
        del request["redaction_policy_version"]
        request["payload"] = {"prompt": "say " + ("next-private" if index else "synthetic-private")}
        response = await client.post("gateway/calls", headers=headers, json=request)
        assert response.status_code == 200, response.text
        assert "rules-" not in response.text and "private" not in response.text
        entry = key.split(":department:")[0] + ":call:" + request["call_id"]
        assert await ledger.hget(entry, "redaction_version") == version
    assert [r[3]["messages"] for r in calls if r[0] == "POST"] == [
        [{"role": "user", "content": "say [REDACTED]"}]
    ] * 2
    assert await ledger.hget(key, "available_calls") == "0"


async def test_revoked_employee_model_is_refused_on_the_same_session(permitted):
    client, headers, calls, ledger, key, employee_id = permitted
    await ledger.hset(key, "available_calls", 2)
    assert (await client.post("gateway/calls", headers=headers, json=call())).status_code == 200
    await ledger.hdel(
        key.split(":department:")[0] + ":employee:" + employee_id, "fixture/employee-chat"
    )
    denied = await client.post("gateway/calls", headers=headers, json=call())
    assert denied.status_code == 403 and denied.json() == {"error": "model_not_authorized"}
    assert len([r for r in calls if r[0] == "POST"]) == 1
    assert await ledger.hget(key, "available_calls") == "1"


async def test_concurrent_calls_share_only_the_authoritative_department_budget(permitted):
    client, headers, calls, _, _, _ = permitted
    replies = await asyncio.gather(
        *(client.post("gateway/calls", headers=headers, json=call()) for _ in range(5))
    )
    assert sorted(r.status_code for r in replies) == [200, 429, 429, 429, 429]
    assert len([r for r in calls if r[0] == "POST"]) == 1


async def test_token_limit_does_not_report_complete(permitted, magpie):
    client, headers, _, _, _, _ = permitted
    magpie[3]["finish_reason"] = "length"
    response = await client.post("gateway/calls", headers=headers, json=call())
    assert response.status_code == 200
    assert response.json()["state"] == "incomplete"


async def test_malformed_upstream_receipt_holds_reservation_and_cannot_be_replayed(
    permitted, magpie
):
    client, headers, calls, ledger, key, _ = permitted
    magpie[3]["valid_completion"] = False
    request = call()
    await ledger.hset(key, "available_calls", 2)
    first = await client.post("gateway/calls", headers=headers, json=request)
    assert first.status_code == 502 and first.json() == {"error": "result_pending_verification"}
    retry = await client.post("gateway/calls", headers=headers, json=request)
    assert retry.status_code == 409
    assert await ledger.hget(key, "available_calls") == "1"
    assert len([r for r in calls if r[0] == "POST"]) == 1
