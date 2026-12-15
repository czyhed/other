"""Synthetic post-recovery state in disposable loopback stores."""

import json
from uuid import UUID, uuid4

import pytest
from ajazz_workbench.gateway_deployment import publish
from ajazz_workbench.models import FirstLoginModelGroup
from test_admin_models import admin_models, writable_models
from test_first_login_model_group import employee_login, infer, model_ids, save_employee, unverify
from test_gateway_calls import call
from test_model_access_runtime import MODEL_SESSION, A, B

__all__ = ["admin_models", "writable_models"]


@pytest.fixture
async def older_ticket(writable_models):
    _, _, _, desktop, headers, *_ = writable_models
    issued = await desktop.post(MODEL_SESSION, headers=headers)
    assert issued.status_code == 200, issued.text
    return issued.json()


@pytest.fixture
async def checkpoint(writable_models, services, older_ticket):
    # The roster and its completed selection survived. Only the deployment and
    # legacy enrollment are present in the recovered model access ledger.
    _, _, config, _, _, _, _, _, employee, _ = writable_models
    engine, _ = services
    async with engine.begin() as db:
        await db.execute(
            FirstLoginModelGroup.__table__.insert().values(
                enterprise_id=config.dingtalk_corp_id,
                employee_id=UUID(employee),
                group_id=uuid4(),
                model_ids=[B],
                completed=True,
            )
        )


async def test_refresh_does_not_inherit_after_selection_loss(writable_models, checkpoint):
    _, _, _, desktop, headers, *_ = writable_models
    response = await desktop.get("me", headers=headers)
    assert response.status_code == 200, response.text
    policy = response.json()["model_policy"]
    assert policy["models"] == []
    assert policy["gateway_status"] == "unavailable"
    # A new scan must neither retry the completed selection nor switch to inheritance.
    assert await model_ids(desktop, await employee_login(desktop, "internal")) == []


async def test_reverification_does_not_replay_completed_selection_after_ledger_loss(
    writable_models, checkpoint, services
):
    _, _, _, desktop, original, _, _, _, employee, _ = writable_models
    assert await model_ids(desktop, original) == []
    await unverify(services, "union-id")  # Stable identity returned by the offline provider.
    assert (await desktop.get("me", headers=original)).status_code == 401

    renewed = await employee_login(desktop, "internal")
    response = await desktop.get("me", headers=renewed)
    assert response.status_code == 200
    profile = response.json()
    assert profile["id"] == profile["workspace_id"] == employee
    assert profile["model_policy"]["models"] == []


async def test_recovered_session_cannot_issue_default_ticket(writable_models, checkpoint):
    _, _, _, desktop, headers, *_ = writable_models
    response = await desktop.post(MODEL_SESSION, headers=headers)
    assert response.status_code == 503
    assert response.json() == {"error": "model_unavailable"}


async def test_both_call_routes_recheck_recovered_access(writable_models, checkpoint, older_ticket):
    _, _, _, desktop, headers, calls, *_ = writable_models
    native = await infer(desktop, older_ticket, A)
    request = call()
    request["model_policy_version"] = "admin-models-1"
    del request["redaction_policy_version"]
    direct = await desktop.post("gateway/calls", headers=headers, json=request)
    assert (native.status_code, direct.status_code) == (503, 503)
    assert not [request for request in calls if request[0] == "POST"]


async def test_admin_can_see_block_and_explicitly_restore_inheritance(
    writable_models, checkpoint, older_ticket
):
    admin, headers, _, desktop, _, _, _, _, employee, _ = writable_models
    access = (await admin.get(f"employees/{employee}/model-access")).json()
    assert access["effective_model_ids"] == []
    assert access["enterprise_default_model_ids"] == [A]
    assert access.get("requires_explicit_restore") is True
    restored = await save_employee(admin, headers, employee, mode="default")
    assert restored["requires_explicit_restore"] is False
    assert restored["effective_model_ids"] == [A]
    assert (await admin.get(f"employees/{employee}/model-access")).json() == restored
    assert (await infer(desktop, older_ticket, A)).status_code == 200


async def test_manual_replacement_survives_rescan_without_marker(writable_models, checkpoint):
    admin, headers, _, desktop, _, _, _, _, employee, _ = writable_models
    for models in ([A], []):
        saved = await save_employee(admin, headers, employee, mode="custom", model_ids=models)
        assert await model_ids(desktop, await employee_login(desktop, "internal")) == models
        assert (await admin.get(f"employees/{employee}/model-access")).json() == saved


async def test_explicit_deployment_baseline_still_applies(writable_models, checkpoint):
    admin, _, config, desktop, headers, _, ledger, _, employee, _ = writable_models
    path = config.gateway_deployment_file
    doc = json.loads(path.read_text())
    doc.update(version="recovered-baseline", employee_models={employee: [B]})
    path.write_text(json.dumps(doc))
    await publish(config, ledger, actor="fixture-operator")
    assert await model_ids(desktop, headers) == [B]
    access = (await admin.get(f"employees/{employee}/model-access")).json()
    assert access["effective_model_ids"] == [B]
    issued = await desktop.post(MODEL_SESSION, headers=headers)
    assert (await infer(desktop, issued.json(), B)).status_code == 200


async def test_full_access_recovery_requires_a_new_deployment_revision(writable_models, checkpoint):
    admin, csrf, config, desktop, headers, _, ledger, prefix, employee, department = writable_models
    access_key = prefix + ":model-access"
    await ledger.rename(access_key, access_key + ":synthetic-backup")
    url = f"employees/{employee}/model-access"
    before = (await admin.get(url)).json()
    assert before["effective_model_ids"] == []
    assert before["revision"] == 0
    assert await model_ids(desktop, headers) == []

    assert await publish(config, ledger, actor="fixture-operator") == "unchanged"
    blocked = await admin.put(
        url,
        headers=csrf,
        json={
            "expected_revision": 0,
            "expected_department_id": department,
            "mode": "custom",
            "model_ids": [B],
        },
    )
    assert blocked.status_code == 409

    path = config.gateway_deployment_file
    doc = json.loads(path.read_text())
    path.write_text(json.dumps(doc | {"version": "recovered-access"}))
    assert await publish(config, ledger, actor="fixture-operator") == "published"
    assert await model_ids(desktop, headers) == []
    recovered = await save_employee(admin, csrf, employee, mode="custom", model_ids=[B])
    assert recovered["revision"] > before["revision"]
    assert await model_ids(desktop, headers) == [B]
    issued = await desktop.post(MODEL_SESSION, headers=headers)
    assert issued.status_code == 200
    assert (await infer(desktop, issued.json(), B)).status_code == 200
