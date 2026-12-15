import asyncio
import json
from uuid import UUID

import pytest
from ajazz_admin.contracts.model_access import ModelAccessTarget
from ajazz_admin.repositories.model_access import AdminModelAccessRepository, ModelAccessConflict
from ajazz_workbench import model_policy
from ajazz_workbench.api.routes.employee_inference import public_alias
from ajazz_workbench.auth_store import EMPLOYEE_SESSION_TTL, TicketStore
from ajazz_workbench.gateway_deployment import DeploymentUnavailable, publish
from ajazz_workbench.models import Department, Employee
from ajazz_workbench.repositories.model_access import ModelAccessUnavailable
from ajazz_workbench.repositories.roster import ensure_employee
from ajazz_workbench.services.model_access import effective_models, resolve_access
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
from test_gateway_calls import call

MODEL_SESSION = "https://backend.invalid/model/v1/session"
CHAT = "https://backend.invalid/model/v1/chat/completions"

A = "fixture/employee-chat"
B = "fixture/other-chat"


def test_explicit_empty_is_not_inherited():
    assert resolve_access(frozenset(), {A}, {A, B}, {A, B}) == frozenset()
    assert resolve_access(None, {A}, {A, B}, {A, B}) == {A}
    assert resolve_access({B}, {A}, {A, B}, {A, B}) == {B}


async def test_revoke_between_preview_and_reserve_denies_dispatch(deployed, monkeypatch):
    client, desktop, calls, ledger, _, settings, path, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    rule = doc["departments"][str(department)]
    doc.update(version="personal-b", verified_employee_default=rule | {"model_ids": [A]})
    rule["model_ids"] = [A, B]
    doc["employee_models"][str(employee)] = [B]
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")

    issued = await client.post(MODEL_SESSION, headers=desktop)
    assert issued.status_code == 200, issued.text
    grant = issued.json()
    assert grant["models"] == [public_alias(B)]
    inference = {"Authorization": "Bearer " + grant["access_token"]}
    body = {"model": grant["model"], "messages": [{"role": "user", "content": "synthetic-private"}]}
    repository = AdminModelAccessRepository(ledger)
    enterprise = settings.dingtalk_corp_id
    target = ModelAccessTarget("department", department)
    before = await repository.read_snapshot(enterprise, employee, department)
    original = model_policy.magpie_client

    async def revoke(_response):
        await repository.compare_and_set(enterprise, target, before.revision, {A}, "manager")

    def upstream(config):
        connection = original(config)
        connection.event_hooks["response"].append(revoke)
        return connection

    with monkeypatch.context() as patch:
        patch.setattr(model_policy, "magpie_client", upstream)
        denied = await client.post(CHAT, headers=inference, json=body)
    assert denied.status_code in {403, 409}, denied.text
    assert not [request for request in calls if request[0] == "POST"]
    assert (await client.get("me", headers=desktop)).json()["model_policy"]["models"] == []
    assert (await client.post(CHAT, headers=inference, json=body)).status_code in {403, 503}

    after = await repository.read_snapshot(enterprise, employee, department)
    await repository.compare_and_set(enterprise, target, after.revision, {A, B}, "manager")
    assert (await client.post(CHAT, headers=inference, json=body)).status_code == 200
    assert (await client.post(CHAT, headers=inference, json=body)).status_code == 429
    assert [request[3]["messages"] for request in calls if request[0] == "POST"] == [
        [{"role": "user", "content": "[REDACTED]"}]
    ]


async def test_preview_matches_first_use_of_deployment_default(deployed):
    client, desktop, _, ledger, _, settings, path, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    doc.update(
        version="onboarding",
        verified_employee_default=doc["departments"][str(department)],
        departments={},
        employee_models={},
    )
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    repository = AdminModelAccessRepository(ledger)
    preview = await repository.read_snapshot(settings.dingtalk_corp_id, employee, department)
    assert effective_models(preview, {A, B}) == {A}
    policy = (await client.get("me", headers=desktop)).json()["model_policy"]
    assert set(policy) == {"version", "gateway_status", "models"}
    assert {model["id"] for model in policy["models"]} == {A}


async def test_personal_override_is_independent_of_another_employees_ticket(deployed, services):
    client, desktop, _, ledger, _, settings, path, doc = deployed
    engine, enterprise = services
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    rule = doc["departments"][str(department)]
    doc.update(version="managed", verified_employee_default=rule | {"model_ids": [A]})
    rule.update(model_ids=[A, B], call_limit=None)
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    async with AsyncSession(engine) as session:
        other, _ = await ensure_employee(
            session,
            enterprise_id=enterprise,
            stable_user_id="other-verified",
            name="Other employee",
            department_id=department,
            verified=True,
        )
        await session.commit()
    handle = await TicketStore(ledger, enterprise).issue(
        "session",
        {"uid": "other-verified", "employee": str(other.employee_id)},
        EMPLOYEE_SESSION_TTL,
    )
    other_desktop = {"Authorization": "Bearer " + handle}
    other_grant = (await client.post(MODEL_SESSION, headers=other_desktop)).json()
    original_grant = (await client.post(MODEL_SESSION, headers=desktop)).json()
    assert original_grant["models"] == other_grant["models"] == [public_alias(A)]

    repository = AdminModelAccessRepository(ledger)
    target = ModelAccessTarget("employee", employee)
    before = await repository.read_snapshot(enterprise, employee, department)
    revision = await repository.compare_and_set(enterprise, target, before.revision, {B}, "manager")
    managed_grant = (await client.post(MODEL_SESSION, headers=desktop)).json()
    assert managed_grant["models"] == [public_alias(B)]
    assert (await client.get("me", headers=other_desktop)).json()["model_policy"][
        "version"
    ] == "managed"

    async def infer(grant):
        return await client.post(
            CHAT,
            headers={"Authorization": "Bearer " + grant["access_token"]},
            json={"model": grant["model"], "messages": [{"role": "user", "content": "fixture"}]},
        )

    old_call = await infer(original_grant)
    assert old_call.status_code == 403, old_call.text
    new_call = await infer(managed_grant)
    assert new_call.status_code == 200, new_call.text
    other_call = await infer(other_grant)
    assert other_call.status_code == 200, other_call.text

    revision = await repository.compare_and_set(enterprise, target, revision, set(), "manager")
    empty = await repository.read_snapshot(enterprise, employee, department)
    assert empty.personal == frozenset() and effective_models(empty, {A, B}) == set()
    assert (await client.get("me", headers=desktop)).json()["model_policy"]["models"] == []
    await repository.compare_and_set(enterprise, target, revision, None, "manager")
    inherited = await repository.read_snapshot(enterprise, employee, department)
    assert inherited.personal is None and effective_models(inherited, {A, B}) == {A}
    assert (await client.post(MODEL_SESSION, headers=desktop)).json()["models"] == [public_alias(A)]


async def test_transfer_and_catalog_changes_restrict_existing_grants(deployed, services, magpie):
    client, desktop, calls, ledger, _, settings, path, doc = deployed
    engine, enterprise = services
    employee_id = UUID(next(iter(doc["employee_models"])))
    department_id = UUID(next(iter(doc["departments"])))
    async with AsyncSession(engine) as session:
        restricted = Department(
            enterprise_id=enterprise, external_id="restricted", name="Restricted"
        )
        missing = Department(enterprise_id=enterprise, external_id="missing", name="Missing")
        session.add_all([restricted, missing])
        await session.flush()
        restricted_id, missing_id = restricted.id, missing.id
        await session.commit()
    original_rule = doc["departments"][str(department_id)]
    doc.update(version="transfer", employee_models={str(employee_id): [A, B]})
    doc["departments"][str(restricted_id)] = original_rule | {"model_ids": [A]}
    original_rule["model_ids"] = [A, B]
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    repository = AdminModelAccessRepository(ledger)
    preview = await repository.read_snapshot(enterprise, employee_id, department_id)
    revision = await repository.compare_and_set(
        enterprise, ModelAccessTarget("employee", employee_id), preview.revision, {B}, "manager"
    )
    await repository.compare_and_set(
        enterprise, ModelAccessTarget("department", missing_id), revision, {B}, "manager"
    )
    missing_preview = await repository.read_snapshot(enterprise, employee_id, missing_id)
    assert missing_preview.department == {B} and effective_models(missing_preview, {A, B}) == set()
    grant = (await client.post(MODEL_SESSION, headers=desktop)).json()
    assert grant["models"] == [public_alias(B)]
    inference = {"Authorization": "Bearer " + grant["access_token"]}
    body = {"model": public_alias(B), "messages": [{"role": "user", "content": "fixture"}]}

    async with AsyncSession(engine, expire_on_commit=False) as session:
        employee = await session.get(Employee, employee_id)
        for department in (restricted_id, missing_id, department_id):
            employee.department_id = department
            await session.commit()
            policy = (await client.get("me", headers=desktop)).json()["model_policy"]
            assert {model["id"] for model in policy["models"]} == (
                {B} if department == department_id else set()
            )
            if department != department_id:
                assert (await client.post(CHAT, headers=inference, json=body)).status_code in {
                    403,
                    503,
                }
    magpie[1].pop()  # B is no longer in the live catalog.
    assert (await client.post(CHAT, headers=inference, json=body)).status_code in {403, 503}
    assert not [request for request in calls if request[0] == "POST"]
    snapshot = await repository.read_snapshot(enterprise, employee_id, department_id)
    assert snapshot.personal == {B} and effective_models(snapshot, {A}) == set()


async def test_model_access_cas_accepts_only_one_writer_and_keeps_an_audit(deployed):
    _, _, _, ledger, prefix, settings, _, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    enterprise = settings.dingtalk_corp_id
    repository = AdminModelAccessRepository(ledger)
    snapshot = await repository.read_snapshot(enterprise, employee, department)
    target = ModelAccessTarget("employee", employee)
    changes = (set(), {A})
    results = await asyncio.gather(
        *(
            repository.compare_and_set(
                enterprise, target, snapshot.revision, change, f"manager-{index}"
            )
            for index, change in enumerate(changes)
        ),
        return_exceptions=True,
    )
    (winner,) = (index for index, result in enumerate(results) if isinstance(result, int))
    assert isinstance(results[1 - winner], ModelAccessConflict)
    after = await repository.read_snapshot(enterprise, employee, department)
    assert after.revision == snapshot.revision + 1 == results[winner]
    assert after.personal == changes[winner]
    ((_, audit),) = await ledger.xrange(prefix + ":model-access:audit")
    assert {key: value for key, value in audit.items() if key != "timestamp"} == {
        "actor": f"manager-{winner}",
        "target": f"employee:{employee}",
        "action": "set",
        "result": "saved",
        "revision": str(after.revision),
    }
    assert audit["timestamp"].isdigit()


async def test_failed_audit_does_not_activate_a_management_edit(deployed):
    _, _, _, ledger, prefix, settings, _, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    enterprise = settings.dingtalk_corp_id
    repository = AdminModelAccessRepository(ledger)
    before = await repository.read_snapshot(enterprise, employee, department)
    await ledger.set(prefix + ":model-access:audit", "invalid audit storage")

    with pytest.raises((ModelAccessUnavailable, RedisError)):
        await repository.compare_and_set(
            enterprise, ModelAccessTarget("employee", employee), before.revision, set(), "manager"
        )
    after = await repository.read_snapshot(enterprise, employee, department)
    assert after == before
    assert effective_models(after, {A, B}) == {A}


async def test_legacy_publication_migration_checks_parity_and_preserves_quota(deployed):
    client, desktop, _, ledger, prefix, settings, path, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    enterprise = settings.dingtalk_corp_id
    repository = AdminModelAccessRepository(ledger)
    await ledger.delete(prefix + ":model-access", prefix + ":model-access:baseline")
    old_policy = (await client.get("me", headers=desktop)).json()["model_policy"]
    assert old_policy["gateway_status"] == "ready"
    assert [model["id"] for model in old_policy["models"]] == [A]
    request = call() | {"model_policy_version": "server-1", "redaction_policy_version": None}
    assert (await client.post("gateway/calls", headers=desktop, json=request)).status_code == 200

    target = ModelAccessTarget("employee", employee)
    with pytest.raises(ModelAccessUnavailable):
        await repository.compare_and_set(enterprise, target, 0, set(), "manager")
    path.write_text(json.dumps(doc | {"version": "unmigrated"}))
    with pytest.raises(DeploymentUnavailable):
        await publish(settings, ledger, actor="fixture-operator")
    path.write_text(json.dumps(doc))
    department_key = f"{prefix}:department:{department}"
    original = await ledger.hget(department_key, "policy")
    await ledger.hset(
        department_key, "policy", json.dumps(json.loads(original) | {"model_ids": [B]})
    )
    with pytest.raises(DeploymentUnavailable):
        await publish(settings, ledger, actor="fixture-operator")
    with pytest.raises(ModelAccessUnavailable):
        await repository.read_snapshot(enterprise, employee, department)

    await ledger.hset(department_key, "policy", original)
    assert await publish(settings, ledger, actor="fixture-operator") == "unchanged"
    snapshot = await repository.read_snapshot(enterprise, employee, department)
    assert effective_models(snapshot, {A, B}) == {A}
    assert (await client.get("me", headers=desktop)).json()["model_policy"] == old_policy
    assert await publish(settings, ledger, actor="fixture-operator") == "unchanged"
    assert (
        await repository.read_snapshot(enterprise, employee, department)
    ).revision == snapshot.revision
    request |= {"call_id": call()["call_id"]}
    assert (await client.post("gateway/calls", headers=desktop, json=request)).status_code == 429


async def test_concurrent_publication_keeps_management_overrides_and_rejects_stale_writes(
    deployed, tmp_path, monkeypatch
):
    client, desktop, _, ledger, prefix, settings, path, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    repository = AdminModelAccessRepository(ledger)
    enterprise = settings.dingtalk_corp_id
    before = await repository.read_snapshot(enterprise, employee, department)
    target = ModelAccessTarget("employee", employee)
    stale_path = tmp_path / "stale.json"
    stale_path.write_text(json.dumps(doc | {"version": "concurrent-stale"}))
    stale_path.chmod(0o600)
    stale_settings = settings.model_copy(update={"gateway_deployment_file": stale_path})
    paused, resume = asyncio.Event(), asyncio.Event()
    get = ledger.get

    async def pause_first_deployment_read(key):
        value = await get(key)
        if key == prefix + ":deployment" and not paused.is_set():
            paused.set()
            await resume.wait()
        return value

    async def try_stale_publish():
        with pytest.raises(DeploymentUnavailable):
            await publish(stale_settings, ledger, actor="fixture-stale-operator")

    monkeypatch.setattr(ledger, "get", pause_first_deployment_read)
    async with asyncio.TaskGroup() as group:
        group.create_task(try_stale_publish())
        await asyncio.wait_for(paused.wait(), timeout=3)
        try:
            saved = await repository.compare_and_set(
                enterprise, target, before.revision, set(), "manager"
            )
            doc["version"] = "concurrent-winner"
            path.write_text(json.dumps(doc))
            assert await publish(settings, ledger, actor="fixture-operator") == "published"
        finally:
            resume.set()
    with pytest.raises(ModelAccessConflict):
        await repository.compare_and_set(enterprise, target, saved, {A}, "manager")
    after = await repository.read_snapshot(enterprise, employee, department)
    assert after.revision > saved and after.personal == frozenset()
    assert await publish(settings, ledger, actor="fixture-operator") == "unchanged"
    policy = (await client.get("me", headers=desktop)).json()["model_policy"]
    assert policy["version"] == "concurrent-winner" and policy["models"] == []


async def test_department_override_preserves_redaction_when_legacy_model_list_is_empty(deployed):
    client, desktop, calls, ledger, _, settings, path, doc = deployed
    employee = UUID(next(iter(doc["employee_models"])))
    department = UUID(next(iter(doc["departments"])))
    doc["version"] = "empty-legacy-department"
    doc["departments"][str(department)]["model_ids"] = []
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    repository = AdminModelAccessRepository(ledger)
    enterprise = settings.dingtalk_corp_id
    snapshot = await repository.read_snapshot(enterprise, employee, department)
    assert effective_models(snapshot, {A, B}) == set()
    await repository.compare_and_set(
        enterprise, ModelAccessTarget("department", department), snapshot.revision, {A}, "manager"
    )
    request = call() | {"model_policy_version": doc["version"], "redaction_policy_version": None}
    response = await client.post("gateway/calls", headers=desktop, json=request)
    assert response.status_code == 200, response.text
    assert [row[3]["messages"] for row in calls if row[0] == "POST"] == [
        [{"role": "user", "content": "note [REDACTED]\n\nsay [REDACTED]"}]
    ]
