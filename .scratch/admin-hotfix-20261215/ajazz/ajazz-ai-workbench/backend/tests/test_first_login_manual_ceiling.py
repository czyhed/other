"""Department ceilings for manual access preserved at first verification."""

import json

from ajazz_workbench.gateway_deployment import publish
from test_admin_models import admin_models, writable_models
from test_auth_local_services import browser
from test_first_login_model_group import (
    configure,
    create_group,
    employee_login,
    infer,
    model_ids,
    preregister,
    save_employee,
    synthetic_provider,
)
from test_model_access_runtime import MODEL_SESSION, A, B

__all__ = ["admin_models", "writable_models"]


async def remove_department_ceiling(config, ledger, department):
    path = config.gateway_deployment_file
    policy = json.loads(path.read_text())
    del policy["departments"][department]
    path.write_text(json.dumps(policy | {"version": "automatic-only"}))
    await publish(config, ledger, actor="fixture-operator")


async def test_preserved_manual_group_needs_explicit_department_ceiling(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, _, ledger, prefix, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    manual = await create_group(admin, headers, "Manual", A)
    employee = await preregister(admin, headers, department, "manual-group")
    await save_employee(admin, headers, employee, mode="group", model_group_id=manual)

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "manual-group")
        assert await model_ids(desktop, signed_in) == [A]
        ticket = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
        assert (await infer(desktop, ticket, A)).status_code == 200

        await remove_department_ceiling(config, ledger, department)
        url = f"employees/{employee}/model-access"
        preview = (await admin.get(url)).json()
        assert preview["model_group_id"] == manual
        assert preview["configured_model_ids"] == [A]
        assert preview["effective_model_ids"] == []
        assert preview["inactive_models"] == [
            {"model_id": A, "reason": "department_rule_unavailable"}
        ]
        assert await model_ids(desktop, signed_in) == []
        assert (await desktop.post(MODEL_SESSION, headers=signed_in)).status_code == 503
        assert (await infer(desktop, ticket, A)).status_code == 503
        assert (await admin.get(url)).json() == preview

        # The manual write predates verification and can survive Redis recovery
        # even when the subsequently written first-login marker does not.
        assert await ledger.hdel(prefix + ":model-access", "first-login:" + employee) == 1
        assert await model_ids(desktop, signed_in) == []
        assert (await admin.get(url)).json() == preview
        assert (await infer(desktop, ticket, A)).status_code == 503

        saved = await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
        assert saved["effective_model_ids"] == [A]
        assert await model_ids(desktop, signed_in) == [A]


async def test_legacy_manual_group_keeps_automatic_ceiling(writable_models):
    admin, headers, config, desktop, signed_in, _, ledger, _, employee, department = writable_models
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    manual = await create_group(admin, headers, "Manual", A)
    await save_employee(admin, headers, employee, mode="group", model_group_id=manual)
    await remove_department_ceiling(config, ledger, department)

    assert await model_ids(desktop, signed_in) == [A]
    preview = (await admin.get(f"employees/{employee}/model-access")).json()
    assert preview["model_group_id"] == manual
    assert preview["effective_model_ids"] == [A]
    assert preview["group_department_model_ids"] == preview["custom_department_model_ids"] == [A]


async def test_preserved_personal_list_keeps_automatic_ceiling(writable_models, monkeypatch):
    admin, headers, config, _, _, _, ledger, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    employee = await preregister(admin, headers, department, "personal-list")
    await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
    await remove_department_ceiling(config, ledger, department)

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "personal-list")
        assert await model_ids(desktop, signed_in) == [A]
        preview = (await admin.get(f"employees/{employee}/model-access")).json()
        assert preview["mode"] == "custom"
        assert preview["effective_model_ids"] == [A]


async def test_switching_preserved_employee_to_group_requires_explicit_ceiling(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, _, ledger, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    manual = await create_group(admin, headers, "Manual", A)
    employee = await preregister(admin, headers, department, "switch-to-group")
    await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
    await remove_department_ceiling(config, ledger, department)

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "switch-to-group")
        url = f"employees/{employee}/model-access"
        before = (await admin.get(url)).json()
        assert before["effective_model_ids"] == [A]
        assert before["department_model_ids"] == before["custom_department_model_ids"] == [A]
        assert before.get("group_department_model_ids") == []
        result = await admin.put(
            url,
            headers=headers,
            json={
                "expected_revision": before["revision"],
                "expected_department_id": department,
                "mode": "group",
                "model_group_id": manual,
            },
        )
        assert result.status_code == 422, result.text
        assert result.json() == {"error": {"code": "model_outside_department"}}
        assert (await admin.get(url)).json() == before
        assert await model_ids(desktop, signed_in) == [A]


async def test_automatic_group_can_be_replaced_by_a_personal_list(writable_models, monkeypatch):
    admin, headers, config, _, _, _, ledger, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    employee = await preregister(admin, headers, department, "swap-automatic-group")

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "swap-automatic-group")
        assert await model_ids(desktop, signed_in) == [B]
        await remove_department_ceiling(config, ledger, department)
        assert await model_ids(desktop, signed_in) == []
        url = f"employees/{employee}/model-access"
        preview = (await admin.get(url)).json()
        assert preview["department_model_ids"] == []
        assert preview.get("custom_department_model_ids") == [A]

        saved = await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
        assert saved["effective_model_ids"] == [A]
        assert (await admin.get(url)).json() == saved
        assert await model_ids(desktop, signed_in) == [A]
        ticket = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
        assert (await infer(desktop, ticket, A)).status_code == 200


async def test_personal_list_does_not_depend_on_old_group_marker(writable_models, monkeypatch):
    admin, headers, config, _, _, _, ledger, prefix, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    employee = await preregister(admin, headers, department, "already-customized")

    async with browser() as desktop:
        signed_in = await employee_login(desktop, "already-customized")
        assert await model_ids(desktop, signed_in) == [B]
        await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
        await remove_department_ceiling(config, ledger, department)
        url = f"employees/{employee}/model-access"
        preview = (await admin.get(url)).json()
        assert await ledger.hdel(prefix + ":model-access", "first-login:" + employee) == 1
        assert (await admin.get(url)).json() == preview
        assert await model_ids(desktop, signed_in) == [A]
