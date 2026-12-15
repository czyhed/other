"""First-login defaults using synthetic identities and disposable local services."""

import asyncio
import json
from uuid import uuid4

import pytest
from ajazz_workbench.api.routes import workbench_auth as auth
from ajazz_workbench.api.routes.employee_inference import public_alias
from ajazz_workbench.dingtalk import VerifiedDepartment, VerifiedEmployee
from ajazz_workbench.gateway_deployment import publish
from ajazz_workbench.main import api
from ajazz_workbench.models import EnterpriseIdentity
from sqlalchemy import text, update
from test_admin import client
from test_admin_models import admin_models, writable_models
from test_auth_local_services import browser, scan
from test_model_access_runtime import CHAT, MODEL_SESSION, A, B

__all__ = ["admin_models", "writable_models"]  # Fixtures reused by pytest in this module.


async def create_group(admin, headers, name, *models):
    response = await admin.post(
        "model-groups", headers=headers, json={"name": name, "model_ids": models}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def configure(admin, headers, group):
    url = "model-groups/first-login-default"
    revision = (await admin.get(url)).json()["revision"]
    response = await admin.put(
        url, headers=headers, json={"expected_revision": revision, "model_group_id": group}
    )
    assert response.status_code == 200, response.text
    return response.json()


def synthetic_provider(monkeypatch, enterprise, department=None):
    class Provider:
        def authorization_url(self, state):
            return "https://provider.invalid/?state=" + state

        async def employee_identity(self, code):
            return VerifiedEmployee(enterprise, code, "合成测试员工", department)

    monkeypatch.setitem(api.dependency_overrides, auth.get_provider, Provider)


async def preregister(admin, headers, department, uid):
    response = await admin.post(
        "employees",
        headers=headers,
        json={
            "stable_user_id": uid,
            "name": "合成预登记员工",
            "department_id": department,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def employee_login(desktop, uid):
    grant = await scan(desktop, uid)
    assert isinstance(grant, dict), grant
    result = await desktop.post("auth/exchange", json=grant)
    assert result.status_code == 200, result.text
    return {"Authorization": "Bearer " + result.json()["access_token"]}


async def infer(desktop, ticket, model):
    return await desktop.post(
        CHAT,
        headers={"Authorization": "Bearer " + ticket["access_token"]},
        json={
            "model": public_alias(model),
            "messages": [
                {"role": "user", "content": "synthetic-private"},
            ],
        },
    )


async def test_default_group_configuration_is_saved_and_revision_checked(writable_models):
    admin, headers, *_ = writable_models
    group = (
        await admin.post(
            "model-groups", headers=headers, json={"name": "First login", "model_ids": [A]}
        )
    ).json()
    url = "model-groups/first-login-default"
    before = await admin.get(url)
    assert before.status_code == 200, before.text
    assert before.json()["model_group_id"] is None
    body = {"expected_revision": before.json()["revision"], "model_group_id": group["id"]}
    saved = await admin.put(url, headers=headers, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["model_group_id"] == group["id"]
    assert (await admin.get(url)).json() == saved.json()
    assert (await admin.put(url, headers=headers, json=body)).status_code == 409


async def test_catalog_selection_is_pinned_at_login_and_drives_native_dispatch(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, calls, _, _, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    url = "model-groups/first-login-default"
    manual = await create_group(admin, headers, "Manual", A)
    original_groups = (await admin.get("model-groups")).json()
    body = {"expected_revision": 0, "model_ids": [B]}
    saved = await admin.put(url, headers=headers, json=body)
    assert saved.status_code == 200, saved.text
    first = saved.json()
    assert first["model_ids"] == [B] and first["model_group_id"] != manual
    assert (await admin.get(url)).json() == first
    employee = await preregister(admin, headers, dept, "catalog-default")
    async with browser() as desktop:
        signed_in = await employee_login(desktop, "catalog-default")
        assert await model_ids(desktop, signed_in) == [B]
        access = (await admin.get(f"employees/{employee}/model-access")).json()
        assert access["mode"] == "group" and access["model_group_id"] == first["model_group_id"]
        ticket = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
        assert ticket["models"] == [public_alias(B)]
        changed = await admin.put(
            url, headers=headers, json={"expected_revision": first["revision"], "model_ids": [A]}
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["model_group_id"] == manual
        assert (await admin.put(url, headers=headers, json=body)).status_code == 409
        assert (await admin.get(url)).json() == changed.json()
        assert (await admin.get("model-groups")).json() == original_groups
        prior = (await admin.get(f"employees/{employee}/model-access")).json()
        assert prior.get("is_first_login_group") is True
        assert prior["model_group_id"] == first["model_group_id"]
        assert await model_ids(desktop, await employee_login(desktop, "catalog-default")) == [B]
        assert (await infer(desktop, ticket, A)).status_code == 403
        assert (await infer(desktop, ticket, B)).status_code == 200
        other = await preregister(admin, headers, dept, "next-default")
        assert await model_ids(desktop, await employee_login(desktop, "next-default")) == [A]
        assert (await admin.get(f"employees/{other}/model-access")).json()["model_group_id"] == manual
        manual_access = await save_employee(admin, headers, employee, mode="group", model_group_id=manual)
        assert not manual_access.get("is_first_login_group")
        await save_employee(admin, headers, employee, mode="custom", model_ids=[])
        assert await model_ids(desktop, await employee_login(desktop, "catalog-default")) == []
        assert (await infer(desktop, ticket, B)).status_code != 200
    assert [row[3]["model"] for row in calls if row[0] == "POST"] == [B]


async def test_catalog_default_is_resolvable_by_previous_login_readers(writable_models):
    admin, headers, _, _, _, _, ledger, prefix, *_ = writable_models
    url = "model-groups/first-login-default"
    result = await admin.put(url, headers=headers, json={"expected_revision": 0, "model_ids": [B]})
    assert result.status_code == 200
    group_id = result.json()["model_group_id"]
    # The previous release resolves the selected group through this named-group format.
    stored = await ledger.hget(f"{prefix}:model-access:groups", f"id:{group_id}")
    assert stored is not None
    assert json.loads(stored)["model_ids"] == [B]
    edited = await admin.put(url, headers=headers, json={"expected_revision": 1, "model_ids": [A]})
    assert edited.status_code == 200
    assert edited.json()["model_group_id"] == group_id
    stored = await ledger.hget(f"{prefix}:model-access:groups", f"id:{group_id}")
    assert json.loads(stored)["model_ids"] == [A]
    assert (await admin.get("model-groups")).json() == {"items": []}


async def test_admin_can_clear_a_corrupted_first_login_group(writable_models):
    admin, headers, _, _, _, _, ledger, prefix, *_ = writable_models
    group = await create_group(admin, headers, "First login recovery", B)
    configured = await configure(admin, headers, group)
    await ledger.hset(f"{prefix}:model-access:groups", f"id:{group}", "invalid group record")
    url = "model-groups/first-login-default"
    state = await admin.get(url)
    assert state.status_code == 200
    assert state.json() == {"revision": configured["revision"], "model_group_id": group}
    cleared = await configure(admin, headers, None)
    assert cleared["model_group_id"] is None
    repaired = await admin.put(
        url, headers=headers, json={"expected_revision": cleared["revision"], "model_ids": [A]}
    )
    assert repaired.status_code == 200
    assert repaired.json()["model_ids"] == [A]


async def test_default_membership_rejects_ambiguous_or_unapproved_selections(writable_models):
    admin, headers, *_ = writable_models
    url = "model-groups/first-login-default"
    for change in (
        {"model_ids": []},
        {"model_ids": [A], "model_group_id": None},
        {"model_ids": [A], "enterprise_id": "other"},
        {"model_ids": [A, "fixture/not-approved"]},
    ):
        rejected = await admin.put(url, headers=headers, json={"expected_revision": 0} | change)
        assert rejected.status_code == 422, rejected.text
    assert (await admin.get(url)).json() == {"revision": 0, "model_group_id": None}


async def test_first_login_default_reaches_first_catalog_and_native_call(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, calls, _, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    default_group = await create_group(admin, headers, "First login", B)
    await configure(admin, headers, default_group)
    employee = await preregister(admin, headers, department, "first-login")
    async with browser() as desktop:
        auth_headers = await employee_login(desktop, "first-login")
        profile = (await desktop.get("me", headers=auth_headers)).json()
        assert profile["id"] == profile["workspace_id"] == employee
        assert [row["id"] for row in profile["model_policy"]["models"]] == [B]
        access = (await admin.get(f"employees/{employee}/model-access")).json()
        assert access["model_group_id"] == default_group
        issued = await desktop.post(MODEL_SESSION, headers=auth_headers)
        assert issued.status_code == 200, issued.text
        assert issued.json()["models"] == [public_alias(B)]
        assert (await infer(desktop, issued.json(), A)).status_code == 403
        assert (await infer(desktop, issued.json(), B)).status_code == 200
    assert [row[3]["model"] for row in calls if row[0] == "POST"] == [B]


async def save_employee(admin, headers, employee, **change):
    url = f"employees/{employee}/model-access"
    before = (await admin.get(url)).json()
    saved = await admin.put(
        url,
        headers=headers,
        json={
            "expected_revision": before["revision"],
            "expected_department_id": before["department_id"],
        }
        | change,
    )
    assert saved.status_code == 200, saved.text
    assert (await admin.get(url)).json() == saved.json()
    return saved.json()


async def model_ids(desktop, headers):
    response = await desktop.get("me", headers=headers)
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["model_policy"]["models"]]


async def test_config_is_scoped_and_protected_by_write_gate(admin_models):
    admin, headers, *_ = admin_models
    url = "model-groups/first-login-default"
    body = {"expected_revision": 0, "model_group_id": str(uuid4())}
    async with client() as anonymous:
        assert (await anonymous.get(url)).status_code == 401
        assert (await anonymous.put(url, headers=headers, json=body)).status_code == 401
    assert (
        await admin.put(url, headers={"Origin": headers["Origin"]}, json=body)
    ).status_code == 403
    assert (await admin.put(url, headers=headers, json=body)).json() == {
        "error": {"code": "model_access_writes_disabled"},
    }


async def test_config_rejects_unknown_and_unavailable_models(writable_models, magpie):
    admin, headers, *_ = writable_models
    url = "model-groups/first-login-default"
    result = await admin.put(
        url,
        headers=headers,
        json={
            "expected_revision": 0,
            "model_group_id": str(uuid4()),
        },
    )
    assert result.status_code == 404
    group = await create_group(admin, headers, "Candidate", A)
    magpie[1].clear()
    rejected = await admin.put(
        url,
        headers=headers,
        json={
            "expected_revision": 0,
            "model_group_id": group,
        },
    )
    assert rejected.status_code == 422
    assert (await admin.get(url)).json() == {"revision": 0, "model_group_id": None}


async def test_default_group_configuration_rejects_client_enterprise(writable_models):
    admin, headers, *_ = writable_models
    url = "model-groups/first-login-default"
    response = await admin.put(
        url,
        headers=headers,
        json={
            "expected_revision": 0,
            "model_group_id": None,
            "enterprise_id": "foreign-synthetic",
        },
    )
    assert response.status_code == 422, response.text
    assert (await admin.get(url)).json() == {"revision": 0, "model_group_id": None}


async def test_employee_and_admin_both_reject_a_malformed_stored_group(writable_models, monkeypatch):
    admin, headers, config, _, _, _, ledger, prefix, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    group = await create_group(admin, headers, "First login", B)
    await configure(admin, headers, group)
    await preregister(admin, headers, department, "malformed-default-group")
    key, field = prefix + ":model-access:groups", f"id:{group}"
    original = await ledger.hget(key, field)
    await ledger.hset(key, field, json.dumps(json.loads(original) | {"name": ""}))
    async with browser() as desktop:
        try:
            assert (await admin.get("model-groups")).status_code == 503
            assert await scan(desktop, "malformed-default-group") == "service_unavailable"
        finally:
            await ledger.hset(key, field, original)
        signed_in = await employee_login(desktop, "malformed-default-group")
        assert await model_ids(desktop, signed_in) == [B]


async def test_clear_recovers_while_catalog_is_unavailable(writable_models):
    admin, headers, config, *_ = writable_models
    group = await create_group(admin, headers, "First login", B)
    selected = await configure(admin, headers, group)
    config.gateway_deployment_file.unlink()
    cleared = await configure(admin, headers, None)
    assert cleared == {"revision": selected["revision"] + 1, "model_group_id": None}
    assert (await admin.get("model-groups/first-login-default")).json() == cleared


async def test_disabled_default_and_invalid_configuration_have_distinct_retry_outcomes(
    writable_models,
    monkeypatch,
):
    admin, headers, config, _, _, _, ledger, prefix, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    async with browser() as desktop:
        before = await preregister(admin, headers, dept, "before-default")
        assert await model_ids(desktop, await employee_login(desktop, "before-default")) == [A]
        default_group = await create_group(admin, headers, "First login enabled", B)
        await configure(admin, headers, default_group)
        assert await model_ids(desktop, await employee_login(desktop, "before-default")) == [A]
        assert (await admin.get(f"employees/{before}/model-access")).json()[
            "model_group_id"
        ] is None

        employee = await preregister(admin, headers, dept, "broken-configuration")
        default_key = prefix + ":model-access"
        await ledger.hset(default_key, "first-login-group", "invalid-synthetic-record")
        try:
            assert await scan(desktop, "broken-configuration") == "service_unavailable"
            # Failed reads must not silently mark the employee verified or initialize inheritance.
            preview = (await admin.get(f"employees/{employee}/model-access")).json()
            assert preview["inactive_models"] == [{"model_id": A, "reason": "employee_unverified"}]
        finally:
            await ledger.hset(default_key, "first-login-group", default_group)
        assert await model_ids(desktop, await employee_login(desktop, "broken-configuration")) == [
            B
        ]


@pytest.mark.parametrize(("mode", "want"), [("default", [A]), ("custom", [])])
async def test_preregistered_explicit_choice_keeps_priority(
    writable_models, monkeypatch, mode, want
):
    admin, headers, config, _, _, _, _, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    group = await create_group(admin, headers, "First login", B)
    await configure(admin, headers, group)
    employee = await preregister(admin, headers, department, "preregistered")
    change = {"mode": mode} if mode == "default" else {"mode": mode, "model_ids": []}
    await save_employee(admin, headers, employee, **change)
    async with browser() as desktop:
        for _ in range(2):
            signed_in = await employee_login(desktop, "preregistered")
            assert await model_ids(desktop, signed_in) == want
    assert (await admin.get(f"employees/{employee}/model-access")).json()["model_group_id"] is None


async def test_concurrent_scans_and_republishes_do_not_reset_manual_edits(
    writable_models, monkeypatch
):
    admin, headers, config, _, _, calls, ledger, _, legacy_employee, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    first = await create_group(admin, headers, "First login", A)
    second = await create_group(admin, headers, "Second login cohort", B)
    await configure(admin, headers, first)
    employee = await preregister(admin, headers, dept, "concurrent")
    url = f"employees/{employee}/model-access"
    start = (await admin.get(url)).json()["revision"]
    async with browser() as desktop, browser() as concurrent:
        sessions = await asyncio.gather(
            employee_login(desktop, "concurrent"),
            employee_login(concurrent, "concurrent"),
        )
        for remote, auth_headers in zip((desktop, concurrent), sessions, strict=True):
            profile = (await remote.get("me", headers=auth_headers)).json()
            assert profile["id"] == profile["workspace_id"] == employee
        assigned = (await admin.get(url)).json()
        assert assigned["revision"] == start + 1 and assigned["model_group_id"] == first
        old = (await desktop.post(MODEL_SESSION, headers=sessions[0])).json()
        changed = await save_employee(admin, headers, employee, mode="group", model_group_id=second)
        assert changed["effective_model_ids"] == [B]
        assert (await infer(desktop, old, A)).status_code == 403
        newer = (await desktop.post(MODEL_SESSION, headers=sessions[0])).json()
        assert newer["models"] == [public_alias(B)]
        assert (await infer(desktop, newer, B)).status_code == 200
        path = config.gateway_deployment_file
        path.write_text(
            json.dumps(json.loads(path.read_text()) | {"version": "default-group-republish"})
        )
        await publish(config, ledger, actor="fixture-operator")
        assert await model_ids(desktop, await employee_login(desktop, "concurrent")) == [B]
        await configure(admin, headers, second)
        old_user = await employee_login(desktop, "union-id")
        assert (await desktop.get("me", headers=old_user)).json()["id"] == legacy_employee
        assert await model_ids(desktop, old_user) == [A]
        new_employee = await preregister(admin, headers, dept, "next-cohort")
        assert await model_ids(desktop, await employee_login(desktop, "next-cohort")) == [B]
        assert (await admin.get(f"employees/{new_employee}/model-access")).json()[
            "model_group_id"
        ] == second
        for models in ([A], []):
            await save_employee(admin, headers, employee, mode="custom", model_ids=models)
            assert await model_ids(desktop, await employee_login(desktop, "concurrent")) == models
    assert [row[3]["model"] for row in calls if row[0] == "POST"] == [B]


async def unverify(services, uid):
    engine, enterprise = services
    async with engine.begin() as db:
        changed = await db.execute(
            update(EnterpriseIdentity)
            .filter_by(provider="dingtalk", enterprise_id=enterprise, stable_user_id=uid)
            .values(verified_at=None)
        )
        assert changed.rowcount == 1


async def test_reverification_keeps_completed_assignment_and_manual_access(
    writable_models, services, monkeypatch
):
    admin, headers, config, _, _, _, _, _, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    await configure(admin, headers, await create_group(admin, headers, "First login", B))
    employee = await preregister(admin, headers, dept, "reverify")
    async with browser() as desktop:
        original = await employee_login(desktop, "reverify")
        assert await model_ids(desktop, original) == [B]
        manual = await save_employee(admin, headers, employee, mode="custom", model_ids=[A])
        await unverify(services, "reverify")
        assert (await desktop.get("me", headers=original)).status_code == 401
        renewed = await employee_login(desktop, "reverify")
        profile = (await desktop.get("me", headers=renewed)).json()
        assert profile["id"] == profile["workspace_id"] == employee
        assert await model_ids(desktop, renewed) == [A]
        assert (await admin.get(f"employees/{employee}/model-access")).json() == manual
        assert (await desktop.get("me", headers=original)).status_code == 401


@pytest.mark.parametrize("from_catalog", [False, True])
async def test_missing_department_has_no_fallback_until_rule_exists(
    writable_models, monkeypatch, from_catalog
):
    admin, headers, config, _, _, _, ledger, _, _, _ = writable_models
    department = VerifiedDepartment("synthetic:department-without-rule", "无规则部门")
    synthetic_provider(monkeypatch, config.dingtalk_corp_id, department)
    if from_catalog:
        saved = await admin.put(
            "model-groups/first-login-default", headers=headers,
            json={"expected_revision": 0, "model_ids": [B, A, B]},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["model_ids"] == [A, B]
        group = saved.json()["model_group_id"]
    else:
        group = await create_group(admin, headers, "First login", A, B)
        await configure(admin, headers, group)
    async with browser() as desktop:
        signed_in = await employee_login(desktop, "brand-new")
        profile = (await desktop.get("me", headers=signed_in)).json()
        assert profile["department"] == "无规则部门"
        assert profile["model_policy"]["gateway_status"] == "no-access"
        assert (await desktop.post(MODEL_SESSION, headers=signed_in)).status_code == 503
        access = (await admin.get(f"employees/{profile['id']}/model-access")).json()
        assert access["model_group_id"] == group
        assert access["effective_model_ids"] == []
        assert {item["reason"] for item in access["inactive_models"]} == {
            "department_rule_unavailable"
        }
        # A legacy employee in the same department may materialize operator onboarding.
        # That shared cache must not become an explicit ceiling for first-login groups.
        await configure(admin, headers, None)
        legacy = await employee_login(desktop, "legacy-in-same-department")
        assert await model_ids(desktop, legacy) == [A]
        assert await model_ids(desktop, signed_in) == []
        reread = (await admin.get(f"employees/{profile['id']}/model-access")).json()
        assert reread["effective_model_ids"] == []
        assert {item["reason"] for item in reread["inactive_models"]} == {
            "department_rule_unavailable"
        }
        path = config.gateway_deployment_file
        doc = json.loads(path.read_text())
        doc["departments"][access["department_id"]] = doc["verified_employee_default"]
        path.write_text(json.dumps(doc | {"version": "department-now-published"}))
        await publish(config, ledger, actor="fixture-operator")
        assert await model_ids(desktop, signed_in) == [A]
        ticket = (await desktop.post(MODEL_SESSION, headers=signed_in)).json()
        del doc["departments"][access["department_id"]]
        path.write_text(json.dumps(doc | {"version": "department-rule-removed"}))
        await publish(config, ledger, actor="fixture-operator")
        assert await model_ids(desktop, legacy) == [A]
        assert await model_ids(desktop, signed_in) == []
        assert (await infer(desktop, ticket, A)).status_code == 503
        department_url = f"departments/{access['department_id']}/model-access"
        current = (await admin.get(department_url)).json()
        ceiling = await admin.put(
            department_url,
            headers=headers,
            json={
                "expected_revision": current["revision"],
                "model_ids": [B],
            },
        )
        assert ceiling.status_code == 200, ceiling.text
        assert await model_ids(desktop, signed_in) == [B]


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("reverify", [False, True])
async def test_redis_write_failure_retries_pinned_selection_without_clobbering_manual_choice(
    writable_models,
    services,
    monkeypatch,
    manual,
    reverify,
):
    admin, headers, config, _, _, _, ledger, prefix, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    first = await create_group(admin, headers, "First login", B)
    second = await create_group(admin, headers, "Second login cohort", A)
    await configure(admin, headers, first)
    employee = await preregister(admin, headers, dept, "transient-failure")
    audit = prefix + ":model-access:audit"
    async with browser() as desktop:
        await ledger.rename(audit, audit + ":saved")
        await ledger.set(audit, "simulate non-writable audit stream")
        try:
            assert await scan(desktop, "transient-failure") == "service_unavailable"
            access = (await admin.get(f"employees/{employee}/model-access")).json()
            assert access["model_group_id"] is None
        finally:
            await ledger.rename(audit + ":saved", audit)
        await configure(admin, headers, second)
        if manual:
            await save_employee(admin, headers, employee, mode="custom", model_ids=[])
        if reverify:
            await unverify(services, "transient-failure")
        signed_in = await employee_login(desktop, "transient-failure")
        assert await model_ids(desktop, signed_in) == ([] if manual else [B])
        access = (await admin.get(f"employees/{employee}/model-access")).json()
        assert access["model_group_id"] == (None if manual else first)


async def test_configured_group_is_not_skipped_when_first_verification_has_gateway_disabled(
    writable_models, monkeypatch,
):
    admin, headers, config, _, _, _, _, _, _, department = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    group = await create_group(admin, headers, "Configured group", B)
    await configure(admin, headers, group)
    employee = await preregister(admin, headers, department, "gateway-disabled-first-login")
    monkeypatch.setitem(
        api.dependency_overrides, auth.get_settings,
        lambda: config.model_copy(update={"gateway_enabled": False}),
    )
    async with browser() as desktop:
        signed_in = await employee_login(desktop, "gateway-disabled-first-login")
        assert await model_ids(desktop, signed_in) == []
        monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: config)
        assert await model_ids(desktop, signed_in) == [B]
    access = (await admin.get(f"employees/{employee}/model-access")).json()
    assert access["model_group_id"] == group


async def test_pending_selection_cannot_be_bypassed_by_disabling_then_reenabling_gateway(
    writable_models, monkeypatch,
):
    admin, headers, config, _, _, _, ledger, prefix, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    selected = await create_group(admin, headers, "Pinned before outage", B)
    await configure(admin, headers, selected)
    employee = await preregister(admin, headers, dept, "gateway-toggle")
    audit = prefix + ":model-access:audit"
    async with browser() as desktop:
        await ledger.rename(audit, audit + ":saved")
        await ledger.set(audit, "synthetic audit failure")
        try:
            assert await scan(desktop, "gateway-toggle") == "service_unavailable"
        finally:
            await ledger.rename(audit + ":saved", audit)
        monkeypatch.setitem(
            api.dependency_overrides, auth.get_settings,
            lambda: config.model_copy(update={"gateway_enabled": False}),
        )
        signed_in = await employee_login(desktop, "gateway-toggle")
        assert await model_ids(desktop, signed_in) == []
        monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: config)
        assert await model_ids(desktop, signed_in) == [B]
        access = (await admin.get(f"employees/{employee}/model-access")).json()
        assert access["model_group_id"] == selected


async def test_postgres_completion_failure_after_redis_does_not_apply_twice(
    writable_models,
    services,
    monkeypatch,
):
    admin, headers, config, _, _, _, _, _, _, dept = writable_models
    synthetic_provider(monkeypatch, config.dingtalk_corp_id)
    first = await create_group(admin, headers, "First login", B)
    second = await create_group(admin, headers, "Second login cohort", A)
    await configure(admin, headers, first)
    employee = await preregister(admin, headers, dept, "interrupted-login")
    engine, _ = services
    constraint = "reject_completion_" + uuid4().hex
    async with engine.begin() as db:
        await db.execute(
            text(
                f"ALTER TABLE first_login_model_groups ADD CONSTRAINT {constraint} "
                f"CHECK (employee_id <> '{employee}' OR NOT completed)"
            )
        )
    async with browser() as desktop:
        try:
            assert await scan(desktop, "interrupted-login") == "service_unavailable"
            access = (await admin.get(f"employees/{employee}/model-access")).json()
            assert access["model_group_id"] == first
        finally:
            async with engine.begin() as db:
                await db.execute(
                    text(f"ALTER TABLE first_login_model_groups DROP CONSTRAINT {constraint}")
                )
        await configure(admin, headers, second)
        signed_in = await employee_login(desktop, "interrupted-login")
        assert await model_ids(desktop, signed_in) == [B]
        assert (await admin.get(f"employees/{employee}/model-access")).json() == access
