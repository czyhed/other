"""Authenticated model administration against the deployed loopback gateway."""

import asyncio
import json
import logging
from uuid import UUID, uuid4

import pytest
from ajazz_admin.repositories.model_access import AdminModelAccessRepository
from ajazz_workbench.api.routes.employee_inference import public_alias
from ajazz_workbench.config import get_settings
from ajazz_workbench.contracts.model_access import ModelGroupCreate
from ajazz_workbench.gateway_deployment import publish
from ajazz_workbench.main import api
from ajazz_workbench.models import Department, Employee, EmploymentStatus
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from test_admin import ORIGIN, client, login, settings
from test_gateway_calls import call
from test_model_access_runtime import CHAT, MODEL_SESSION, A, B


@pytest.fixture
async def admin_models(deployed, monkeypatch):
    desktop, desktop_headers, calls, ledger, prefix, gateway, path, doc = deployed
    employee = next(iter(doc["employee_models"]))
    department = next(iter(doc["departments"]))
    rule = doc["departments"][department]
    doc.update(
        version="admin-models-1",
        verified_employee_default=rule | {"model_ids": [A]},
        employee_models={},
    )
    rule.update(model_ids=[A, B], call_limit=20)
    path.write_text(json.dumps(doc))
    await publish(gateway, ledger, actor="fixture-operator")
    config = settings(
        gateway.dingtalk_corp_id,
        gateway_enabled=True,
        gateway_deployment_file=path,
        admin_required_models=(),  # This fixture exercises the generic two-model deployment.
    )
    monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: config)
    async with client() as admin:
        signed_in = await login(admin)
        assert signed_in.status_code == 200, signed_in.text
        headers = {"Origin": ORIGIN, "X-CSRF-Token": signed_in.json()["csrf_token"]}
        yield (
            admin,
            headers,
            config,
            desktop,
            desktop_headers,
            calls,
            ledger,
            prefix,
            employee,
            department,
        )


@pytest.fixture
async def writable_models(admin_models, monkeypatch):
    _, _, config, *_ = admin_models
    monkeypatch.setitem(
        api.dependency_overrides,
        get_settings,
        lambda: config.model_copy(update={"admin_model_access_writes_enabled": True}),
    )
    return admin_models


async def test_catalog_projects_only_public_model_fields_and_cutover_state(admin_models):
    admin, *_ = admin_models
    response = await admin.get("models")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "items": [
            {
                "id": A,
                "display_name": "隔离测试模型",
                "capabilities": {"text": True, "image": True, "streaming": True},
            },
            {
                "id": B,
                "display_name": "另一个模型",
                "capabilities": {"text": True, "image": False, "streaming": True},
            },
        ],
        "writes_enabled": False,
        "required_models": None,
    }
    assert response.headers["cache-control"] == "no-store"


async def test_foreign_roster_targets_not_visible_or_actable(writable_models, services, caplog):
    admin, headers, _, _, _, _, ledger, prefix, employee, _ = writable_models
    engine, _ = services
    foreign_corp = uuid4().hex
    async with AsyncSession(engine) as session:
        foreign_department = Department(
            enterprise_id=foreign_corp, external_id="x", name="外部部门"
        )
        session.add(foreign_department)
        await session.flush()
        foreign_employee = Employee(
            enterprise_id=foreign_corp,
            name="外部员工",
            department_id=foreign_department.id,
            status=EmploymentStatus.ACTIVE,
        )
        session.add(foreign_employee)
        await session.flush()
        dept_id, emp_id = str(foreign_department.id), str(foreign_employee.id)
        await session.commit()
    try:
        initial = (await admin.get(f"employees/{employee}/model-access")).json()
        edit = {"expected_revision": initial["revision"], "model_ids": [A]}
        for url, body in (
            (f"departments/{dept_id}/model-access", edit),
            (
                f"employees/{emp_id}/model-access",
                edit
                | {
                    "mode": "custom",
                    "expected_department_id": dept_id,
                },
            ),
        ):
            for result in (
                await admin.get(url),
                await _audit_rejected_edit(admin, url, body, headers, caplog),
            ):
                assert result.status_code == 404, result.text
                assert result.json() == {"error": {"code": "not_found"}}
        assert (await admin.get(f"employees/{employee}/model-access")).json() == initial
        assert await ledger.xlen(prefix + ":model-access:audit") == 0
    finally:
        async with AsyncSession(engine) as session, session.begin():
            for model in (Employee, Department):
                await session.execute(delete(model).where(model.enterprise_id == foreign_corp))


async def _audit_rejected_edit(admin, url, body, headers, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error.admin.audit"):
        response = await admin.put(url, headers=headers, json=body)
    assert "object=- result=404" in caplog.records[-1].getMessage()
    return response


async def test_model_access_writes_closed_until_explicit_cutover(admin_models):
    admin, headers, _, _, _, _, ledger, prefix, employee, department = admin_models
    dept = f"departments/{department}/model-access"
    emp = f"employees/{employee}/model-access"
    initial = (await admin.get(emp)).json()
    edit = {"expected_revision": initial["revision"], "model_ids": []}
    for url, body in (
        (dept, edit),
        (emp, edit | {"mode": "custom", "expected_department_id": department}),
    ):
        result = await admin.put(url, headers=headers, json=body)
        assert result.status_code == 503, result.text
        assert result.json() == {"error": {"code": "model_access_writes_disabled"}}
    assert (await admin.get(emp)).json() == initial
    assert await ledger.xlen(prefix + ":model-access:audit") == 0


async def test_mutations_require_admin_origin_and_csrf(writable_models):
    admin, headers, _, _, _, _, ledger, prefix, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    dept = f"departments/{department}/model-access"
    initial = (await admin.get(emp)).json()
    edit = {"expected_revision": initial["revision"], "model_ids": []}
    for url, body in (
        (dept, edit),
        (emp, edit | {"mode": "custom", "expected_department_id": department}),
    ):
        for supplied, error in (
            ({"Origin": ORIGIN}, "invalid_csrf"),
            (headers | {"Origin": "https://other.invalid"}, "invalid_origin"),
        ):
            result = await admin.put(url, headers=supplied, json=body)
            assert result.status_code == 403, result.text
            assert result.json() == {"error": {"code": error}}
    async with client() as anonymous:
        for url in ("models", emp, dept):
            assert (await anonymous.get(url)).status_code == 401
    assert (await admin.get(emp)).json() == initial
    assert await ledger.xlen(prefix + ":model-access:audit") == 0


async def test_stale_employee_edit_conflicts_after_inflight_roster_transfer(
    writable_models, services
):
    admin, headers, _, _, _, _, ledger, prefix, employee, department = writable_models
    engine, enterprise = services
    emp = f"employees/{employee}/model-access"
    before = (await admin.get(emp)).json()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        destination = Department(enterprise_id=enterprise, external_id="dest", name="新部门")
        session.add(destination)
        await session.commit()
        moved = await session.get(Employee, UUID(employee))
        moved.department_id = destination.id
        await session.flush()
        # The transfer holds its production row lock but has not committed. A concurrent
        # save must not use the old department from a non-locking PostgreSQL snapshot.
        request = asyncio.create_task(
            admin.put(
                emp,
                headers=headers,
                json={
                    "expected_revision": before["revision"],
                    "expected_department_id": department,
                    "mode": "default",
                },
            )
        )
        try:
            await asyncio.wait({request}, timeout=0.25)
        finally:
            await session.commit()
        rejected = await asyncio.wait_for(request, 5)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json() == {"error": {"code": "model_access_conflict"}}
    after = (await admin.get(emp)).json()
    assert after["department_id"] == str(destination.id)
    assert after["revision"] == before["revision"]
    assert await ledger.xlen(prefix + ":model-access:audit") == 0


async def test_model_access_roundtrip_and_conflicting_revision(writable_models):
    admin, headers, _, desktop, desktop_headers, _, _, _, employee, department = writable_models
    employee_url = f"employees/{employee}/model-access"
    initial = await admin.get(employee_url)
    assert initial.status_code == 200, initial.text
    before = initial.json()
    assert before["mode"] == "default"
    assert before["configured_model_ids"] is None
    assert before["effective_model_ids"] == [A]

    update = {
        "mode": "custom",
        "expected_revision": before["revision"],
        "expected_department_id": department,
    }
    first, second = await asyncio.gather(
        admin.put(employee_url, headers=headers, json=update | {"model_ids": [B]}),
        admin.put(employee_url, headers=headers, json=update | {"model_ids": []}),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    saved, conflict = (first, second) if first.status_code == 200 else (second, first)
    assert conflict.json() == {"error": {"code": "model_access_conflict"}}
    after = (await admin.get(employee_url)).json()
    assert after == saved.json()
    assert after["revision"] == before["revision"] + 1
    selected = [B] if first.status_code == 200 else []
    assert after["configured_model_ids"] == after["effective_model_ids"] == selected
    profile = (await desktop.get("me", headers=desktop_headers)).json()
    assert [row["id"] for row in profile["model_policy"]["models"]] == selected


async def test_employee_explicit_empty_can_be_restored_to_default(writable_models):
    admin, headers, _, desktop, desktop_headers, _, _, _, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    before = (await admin.get(emp)).json()
    assert before["effective_model_ids"] == [A]
    context = {"expected_department_id": department, "expected_revision": before["revision"]}
    cleared = await admin.put(
        emp, headers=headers, json=context | {"mode": "custom", "model_ids": []}
    )
    assert cleared.status_code == 200, cleared.text
    empty = cleared.json()
    assert empty["mode"] == "custom"
    assert empty["configured_model_ids"] == empty["effective_model_ids"] == []
    assert (await desktop.post(MODEL_SESSION, headers=desktop_headers)).status_code == 503
    restored = await admin.put(
        emp,
        headers=headers,
        json=context | {"mode": "default", "expected_revision": empty["revision"]},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json() == before | {"revision": empty["revision"] + 1}
    native = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert native.status_code == 200, native.text
    assert native.json()["models"] == [public_alias(A)]


async def test_invalid_model_edits_do_not_advance_revision(writable_models):
    admin, headers, _, _, _, _, ledger, prefix, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    dept = f"departments/{department}/model-access"
    before = (await admin.get(dept)).json()
    limited = await admin.put(
        dept, headers=headers, json={"model_ids": [A], "expected_revision": before["revision"]}
    )
    assert limited.status_code == 200, limited.text
    initial = (await admin.get(emp)).json()
    edit = {"expected_revision": limited.json()["revision"]}
    custom = edit | {"mode": "custom", "expected_department_id": department}
    for url, data, code in (
        (emp, custom | {"model_ids": [B]}, "model_outside_department"),
        (emp, custom | {"model_ids": ["fixture/not-approved"]}, "model_not_approved"),
        (dept, edit | {"model_ids": [public_alias(A)]}, "model_not_approved"),
        (dept, edit | {"model_ids": [A], "channels": ["no-private-routes"]}, "invalid_request"),
        (emp, custom | {"mode": "default", "model_ids": [A]}, "invalid_request"),
    ):
        rejected = await admin.put(url, headers=headers, json=data)
        assert rejected.status_code == 422, rejected.text
        assert rejected.json() == {"error": {"code": code}}
    assert (await admin.get(emp)).json() == initial
    assert await ledger.xlen(prefix + ":model-access:audit") == 1


async def test_stale_deployment_cannot_supply_catalog_or_save(writable_models):
    admin, headers, config, _, _, _, ledger, prefix, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    path = config.gateway_deployment_file
    initial = (await admin.get(emp)).json()
    body = {
        "mode": "default",
        "expected_revision": initial["revision"],
        "expected_department_id": department,
    }
    unpublished = json.loads(path.read_text())
    path.write_text(json.dumps(unpublished | {"version": "admin-models-unpublished"}))
    for rejected in (await admin.get("models"), await admin.put(emp, headers=headers, json=body)):
        assert rejected.status_code == 503, rejected.text
        assert rejected.json() == {"error": {"code": "model_access_unavailable"}}
    assert await ledger.xlen(prefix + ":model-access:audit") == 0
    await publish(config, ledger, actor="fixture-operator")
    assert (await admin.put(emp, headers=headers, json=body)).status_code == 409


async def test_department_without_operational_rules_cannot_grant_models(writable_models):
    admin, headers, config, _, _, _, ledger, prefix, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    dept = f"departments/{department}/model-access"
    initial = (await admin.get(emp)).json()
    granted = await admin.put(
        emp,
        headers=headers,
        json={
            "expected_department_id": department,
            "expected_revision": initial["revision"],
            "mode": "custom",
            "model_ids": [B],
        },
    )
    assert granted.status_code == 200, granted.text
    path = config.gateway_deployment_file
    document = json.loads(path.read_text())
    del document["verified_employee_default"]
    path.write_text(json.dumps(document | {"version": "admin-models-no-rules", "departments": {}}))
    await publish(config, ledger, actor="fixture-operator")
    after = (await admin.get(emp)).json()
    assert after["configured_model_ids"] == [B]
    assert after["effective_model_ids"] == []
    assert after["inactive_models"] == [{"model_id": B, "reason": "department_rule_unavailable"}]
    rejected = await admin.put(
        dept,
        headers=headers,
        json={
            "expected_revision": after["revision"],
            "model_ids": [B],
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json() == {"error": {"code": "department_rule_unavailable"}}
    assert (await admin.get(emp)).json() == after
    assert await ledger.xlen(prefix + ":model-access:audit") == 1


async def test_ambiguous_or_empty_catalog_never_means_all_models(writable_models, magpie):
    admin, headers, _, _, _, _, ledger, prefix, employee, department = writable_models
    emp = f"employees/{employee}/model-access"
    initial = (await admin.get(emp)).json()
    catalog = magpie[1]
    catalog.append(catalog[0])
    rejected = await admin.get("models")
    assert rejected.status_code == 503, rejected.text
    assert rejected.json() == {"error": {"code": "model_access_unavailable"}}
    assert (
        await admin.put(
            emp,
            headers=headers,
            json={
                "mode": "custom",
                "model_ids": [A],
                "expected_revision": initial["revision"],
                "expected_department_id": department,
            },
        )
    ).status_code == 503
    catalog.clear()
    assert (await admin.get("models")).json() == {
        "items": [], "writes_enabled": True, "required_models": None,
    }
    after = (await admin.get(emp)).json()
    assert after["effective_model_ids"] == []
    assert after["inactive_models"] == [{"model_id": A, "reason": "not_in_catalog"}]
    assert after["revision"] == initial["revision"]
    assert await ledger.xlen(prefix + ":model-access:audit") == 0


async def test_employee_catalog_matches_native_and_gateway_text_admission(writable_models, magpie):
    admin, headers, _, desktop, signed_in, calls, _, _, employee, dept = writable_models
    url = f"employees/{employee}/model-access"
    before = (await admin.get(url)).json()
    saved = await admin.put(
        url, headers=headers, json={
            "mode": "custom", "model_ids": [A, B],
            "expected_revision": before["revision"], "expected_department_id": dept,
        },
    )
    assert saved.status_code == 200
    old = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
    assert old["models"] == [public_alias(A), public_alias(B)]

    magpie[1][0]["modalities"]["input"] = ["image"]
    ticket = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
    assert ticket["models"] == [public_alias(B)]
    native = await desktop.post(
        CHAT, headers={"Authorization": "Bearer " + old["access_token"]},
        json={"model": public_alias(A), "messages": [{"role": "user", "content": "test"}]},
    )
    request = call() | {"model_policy_version": "admin-models-1", "redaction_policy_version": None}
    direct = await desktop.post("gateway/calls", headers=signed_in, json=request)
    assert (native.status_code, direct.status_code) == (403, 403)
    assert not [row for row in calls if row[0] == "POST"]
    policy = (await desktop.get("me", headers=signed_in)).json()["model_policy"]
    assert [model["id"] for model in policy["models"]] == [B]


async def test_old_native_ticket_loses_last_text_capable_model(admin_models, magpie):
    _, _, _, desktop, signed_in, calls, *_ = admin_models
    issued = await desktop.post(MODEL_SESSION, headers=signed_in)
    assert issued.status_code == 200
    ticket = issued.json()
    assert ticket["models"] == [public_alias(A)]

    magpie[1][0]["modalities"]["input"] = ["image"]
    denied = await desktop.post(
        CHAT,
        headers={"Authorization": "Bearer " + ticket["access_token"]},
        json={"model": public_alias(A), "messages": [{"role": "user", "content": "test"}]},
    )
    assert denied.status_code == 503
    assert denied.json() == {"error": "gateway_unavailable"}
    assert not [row for row in calls if row[0] == "POST"]


async def test_image_only_employee_grant_is_configured_but_not_effective(writable_models, magpie):
    admin, headers, _, desktop, signed_in, _, _, _, employee, dept = writable_models
    url = f"employees/{employee}/model-access"
    magpie[1][0]["modalities"]["input"] = ["image"]
    catalog = (await admin.get("models")).json()["items"]
    assert catalog[0]["id"] == A and not catalog[0]["capabilities"]["text"]
    before = (await admin.get(url)).json()
    saved = await admin.put(
        url, headers=headers, json={
            "mode": "custom", "model_ids": [A],
            "expected_revision": before["revision"], "expected_department_id": dept,
        },
    )
    assert saved.status_code == 200
    preview = (await admin.get(url)).json()
    assert preview == saved.json()
    assert preview["configured_model_ids"] == [A]
    assert preview["effective_model_ids"] == []
    assert preview["inactive_models"] == [{"model_id": A, "reason": "text_not_supported"}]
    policy = (await desktop.get("me", headers=signed_in)).json()["model_policy"]
    assert policy["models"] == [] and policy["gateway_status"] == "no-access"
    assert (await desktop.post(MODEL_SESSION, headers=signed_in)).status_code == 503

    magpie[1][0]["modalities"]["input"] = ["text", "image"]
    restored = (await admin.get(url)).json()
    assert restored["effective_model_ids"] == [A] and restored["inactive_models"] == []
    assert restored["revision"] == preview["revision"]


async def test_department_preview_keeps_non_text_grant_inactive(admin_models, magpie):
    admin, *_, department = admin_models
    magpie[1][0]["modalities"]["input"] = ["image"]
    preview = (await admin.get(f"departments/{department}/model-access")).json()
    assert preview["configured_model_ids"] == [A, B]
    assert preview["effective_model_ids"] == [B]
    assert preview["inactive_models"] == [{"model_id": A, "reason": "text_not_supported"}]


async def test_department_withdrawal_revokes_old_native_ticket_without_erasing_personal_access(
    writable_models,
):
    admin, headers, _, desktop, desktop_headers, calls, ledger, prefix, employee, department = (
        writable_models
    )
    employee_url = f"employees/{employee}/model-access"
    department_url = f"departments/{department}/model-access"
    ceiling = await admin.get(department_url)
    assert ceiling.status_code == 200, ceiling.text
    assert ceiling.json()["configured_model_ids"] == ceiling.json()["effective_model_ids"] == [A, B]

    async def grant():
        issued = await desktop.post(MODEL_SESSION, headers=desktop_headers)
        assert issued.status_code == 200, issued.text
        return issued.json()

    async def infer(ticket, model):
        return await desktop.post(
            CHAT,
            headers={"Authorization": "Bearer " + ticket["access_token"]},
            json={
                "model": public_alias(model),
                "messages": [{"role": "user", "content": "synthetic-private"}],
            },
        )

    default_ticket = await grant()
    assert default_ticket["models"] == [public_alias(A)]
    enabled = await admin.put(
        employee_url,
        headers=headers,
        json={
            "mode": "custom",
            "model_ids": [B],
            "expected_revision": ceiling.json()["revision"],
            "expected_department_id": department,
        },
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["effective_model_ids"] == [B]
    assert (await infer(default_ticket, B)).status_code == 403
    personal_ticket = await grant()
    assert personal_ticket["models"] == [public_alias(B)]
    assert (await infer(personal_ticket, B)).status_code == 200

    revoked = await admin.put(
        department_url,
        headers=headers,
        json={"model_ids": [A], "expected_revision": enabled.json()["revision"]},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["effective_model_ids"] == [A]
    after = (await admin.get(employee_url)).json()
    assert after["configured_model_ids"] == [B]
    assert after["effective_model_ids"] == []
    assert after["inactive_models"] == [{"model_id": B, "reason": "not_in_department"}]
    denied = await infer(personal_ticket, B)
    assert denied.status_code == 503
    assert denied.json() == {"error": "gateway_unavailable"}
    assert [entry[3]["messages"] for entry in calls if entry[0] == "POST"] == [
        [{"role": "user", "content": "[REDACTED]"}]
    ]

    restored = await admin.put(
        department_url,
        headers=headers,
        json={"model_ids": [A, B], "expected_revision": revoked.json()["revision"]},
    )
    assert restored.status_code == 200, restored.text
    assert (await admin.get(employee_url)).json()["effective_model_ids"] == [B]
    assert (await grant())["models"] == [public_alias(B)]
    records = [record for _, record in await ledger.xrange(prefix + ":model-access:audit")]
    assert [record["target"] for record in records] == [
        f"employee:{employee}",
        f"department:{department}",
        f"department:{department}",
    ]
    assert [record["revision"] for record in records] == [
        str(result.json()["revision"]) for result in (enabled, revoked, restored)
    ]
    for record in records:
        assert set(record) == {"actor", "target", "action", "result", "revision", "timestamp"}
        assert record["action"] == "set" and record["result"] == "saved"
        assert record["timestamp"].isdigit()
        assert record["actor"] and record["actor"] != "roster-operator"


async def test_model_groups_are_listed_and_concurrent_duplicate_names_conflict(writable_models):
    admin, headers, *_ = writable_models
    assert (await admin.get("model-groups")).json() == {"items": []}
    first, second = await asyncio.gather(
        admin.post("model-groups", headers=headers, json={"name": "Design", "model_ids": [B]}),
        admin.post("model-groups", headers=headers, json={"name": " design ", "model_ids": [A]}),
    )
    assert sorted([first.status_code, second.status_code]) == [201, 409], (first.text, second.text)
    created = first.json() if first.status_code == 201 else second.json()
    UUID(created["id"])
    assert created == (
        {"id": created["id"], "name": "Design", "model_ids": [B]}
        if first.status_code == 201
        else {"id": created["id"], "name": "design", "model_ids": [A]}
    )
    assert (await admin.get("model-groups")).json() == {"items": [created]}


async def test_model_group_creation_observes_cutover_and_csrf(admin_models):
    admin, headers, *_ = admin_models
    body = {"name": "Design", "model_ids": [A]}
    assert (
        await admin.post("model-groups", headers={"Origin": ORIGIN}, json=body)
    ).status_code == 403
    denied = await admin.post("model-groups", headers=headers, json=body)
    assert denied.status_code == 503, denied.text
    assert denied.json() == {"error": {"code": "model_access_writes_disabled"}}
    assert (await admin.get("model-groups")).json() == {"items": []}
    async with client() as anonymous:
        assert (await anonymous.get("model-groups")).status_code == 401


@pytest.mark.parametrize(
    ("name", "models", "code"),
    [
        (" ", [A], "invalid_request"),
        ("x" * 101, [A], "invalid_request"),
        ("Design", [], "invalid_request"),
        ("Design", [A] * 257, "invalid_request"),
        ("Design", ["unapproved-model"], "model_not_approved"),
    ],
)
async def test_model_group_creation_validates_name_and_real_catalog(
    writable_models, name, models, code
):
    admin, headers, *_ = writable_models
    rejected = await admin.post(
        "model-groups", headers=headers, json={"name": name, "model_ids": models}
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json() == {"error": {"code": code}}
    assert (await admin.get("model-groups")).json() == {"items": []}


async def test_model_group_creation_rejects_a_deployment_change_after_validation(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, _, ledger, *_ = writable_models
    path = config.gateway_deployment_file
    document = json.loads(path.read_text())
    create_group = AdminModelAccessRepository.create_group

    async def publish_then_create(repo, *args, **kwargs):
        path.write_text(json.dumps(document | {"version": "model-groups-next"}))
        await publish(config, ledger, actor="fixture-operator")
        return await create_group(repo, *args, **kwargs)

    monkeypatch.setattr(AdminModelAccessRepository, "create_group", publish_then_create)
    rejected = await admin.post(
        "model-groups", headers=headers, json={"name": "Design", "model_ids": [A]}
    )
    assert rejected.status_code == 503, rejected.text
    assert rejected.json() == {"error": {"code": "model_access_unavailable"}}
    assert (await admin.get("model-groups")).json() == {"items": []}


async def test_model_group_admission_tracks_department_ceiling_and_direct_edits(writable_models):
    admin, headers, _, desktop, desktop_headers, calls, _, _, employee, department = writable_models
    employee_url = f"employees/{employee}/model-access"
    department_url = f"departments/{department}/model-access"
    before = (await admin.get(department_url)).json()
    assert before["model_group_id"] is None
    created = await admin.post(
        "model-groups", headers=headers, json={"name": "Design", "model_ids": [B]}
    )
    assert created.status_code == 201, created.text
    group = {"model_group_id": created.json()["id"]}
    assigned = await admin.put(
        department_url, headers=headers, json=group | {"expected_revision": before["revision"]}
    )
    assert assigned.status_code == 200, assigned.text
    ceiling = assigned.json()
    assert ceiling["model_group_id"] == group["model_group_id"]
    assert ceiling["configured_model_ids"] == ceiling["effective_model_ids"] == [B]
    assert (await admin.get(department_url)).json() == ceiling

    selection = group | {"mode": "group", "expected_department_id": department}
    stale = await admin.put(
        employee_url, headers=headers, json=selection | {"expected_revision": before["revision"]}
    )
    assert stale.status_code == 409
    assigned = await admin.put(
        employee_url, headers=headers, json=selection | {"expected_revision": ceiling["revision"]}
    )
    assert assigned.status_code == 200, assigned.text
    employee_view = assigned.json()
    assert (
        employee_view["mode"] == "group"
        and employee_view["model_group_id"] == group["model_group_id"]
    )
    assert employee_view["configured_model_ids"] == employee_view["effective_model_ids"] == [B]
    assert (await admin.get(employee_url)).json() == employee_view

    customized = await admin.put(
        employee_url,
        headers=headers,
        json={
            "mode": "custom",
            "model_ids": [B],
            "expected_revision": employee_view["revision"],
            "expected_department_id": department,
        },
    )
    assert customized.status_code == 200, customized.text
    custom_view = customized.json()
    assert custom_view["mode"] == "custom" and custom_view["model_group_id"] is None
    assert (await admin.get(employee_url)).json() == custom_view
    rebound = await admin.put(
        employee_url,
        headers=headers,
        json=selection | {"expected_revision": custom_view["revision"]},
    )
    assert rebound.status_code == 200, rebound.text

    issued = await desktop.post(MODEL_SESSION, headers=desktop_headers)
    assert issued.status_code == 200, issued.text
    ticket = issued.json()
    assert ticket["models"] == [public_alias(B)]
    inference = {"Authorization": "Bearer " + ticket["access_token"]}
    task = {"model": public_alias(B), "messages": [{"role": "user", "content": "hello"}]}
    assert (await desktop.post(CHAT, headers=inference, json=task)).status_code == 200

    revoke = await admin.put(
        department_url,
        headers=headers,
        json={"model_ids": [A], "expected_revision": rebound.json()["revision"]},
    )
    assert revoke.status_code == 200, revoke.text
    assert revoke.json()["model_group_id"] is None
    assert (await admin.get(department_url)).json() == revoke.json()
    revoked = (await admin.get(employee_url)).json()
    assert revoked["configured_model_ids"] == [B] and revoked["effective_model_ids"] == []
    assert revoked["inactive_models"] == [{"model_id": B, "reason": "not_in_department"}]
    assert (await desktop.post(CHAT, headers=inference, json=task)).status_code == 503
    assert [entry[3]["model"] for entry in calls if entry[0] == "POST"] == [B]

    edit = {"expected_revision": revoked["revision"], "expected_department_id": department}
    rejected = await admin.put(employee_url, headers=headers, json=selection | edit)
    assert rejected.status_code == 422
    assert rejected.json() == {"error": {"code": "model_outside_department"}}
    inherited = await admin.put(employee_url, headers=headers, json=edit | {"mode": "default"})
    assert inherited.status_code == 200, inherited.text
    assert inherited.json()["mode"] == "default" and inherited.json()["model_group_id"] is None
    assert inherited.json()["effective_model_ids"] == [A]
    assert (await admin.get(employee_url)).json() == inherited.json()


async def test_model_group_assignment_requires_one_source_and_own_enterprise(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, _, ledger, _, _, department = writable_models
    url = f"departments/{department}/model-access"
    before = (await admin.get(url)).json()
    created = await admin.post(
        "model-groups", headers=headers, json={"name": "Design", "model_ids": [A]}
    )
    assert created.status_code == 201, created.text
    edit = {"model_group_id": created.json()["id"], "expected_revision": before["revision"]}
    for body in (edit | {"model_ids": [A]}, {"expected_revision": before["revision"]}):
        assert (await admin.put(url, headers=headers, json=body)).status_code == 422
    foreign = "other-" + uuid4().hex
    repository = AdminModelAccessRepository(ledger)
    try:
        digest = "foreign-catalog-digest"
        await ledger.set(f"gateway:{foreign}:deployment", digest)
        await ledger.hset(f"gateway:{foreign}:model-access:baseline", "digest", digest)
        foreign_group = await repository.create_group(
            foreign, ModelGroupCreate(name="Design", model_ids=[B]), deployment_digest=digest
        )
        rejected = await admin.put(
            url, headers=headers, json=edit | {"model_group_id": str(foreign_group.id)}
        )
        assert rejected.status_code == 404, rejected.text
        assert rejected.json() == {"error": {"code": "not_found"}}
        assert (await admin.get(url)).json() == before
        assert (await admin.get("model-groups")).json() == {"items": [created.json()]}

        foreign_config = config.model_copy(
            update={"admin_enterprise_id": foreign, "dingtalk_corp_id": foreign}
        )
        monkeypatch.setitem(api.dependency_overrides, get_settings, lambda: foreign_config)
        async with client() as other:
            assert (await login(other)).status_code == 200
            assert (await other.get("model-groups")).json() == {
                "items": [foreign_group.model_dump(mode="json")]
            }
    finally:
        async for key in ledger.scan_iter(match=f"gateway:{foreign}:*"):
            await ledger.delete(key)
