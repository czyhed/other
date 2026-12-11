"""A verified employee inherits only the deployment operator's published defaults."""

import json

import pytest
from ajazz_workbench.gateway_deployment import publish
from test_gateway_calls import call


async def test_verified_employee_inherits_open_model_and_bounded_department_budget(deployed):
    client, headers, calls, ledger, _, settings, path, doc = deployed
    doc["version"] = "onboarding-2"
    doc["verified_employee_default"] = next(iter(doc["departments"].values()))
    doc["employee_models"] = {}
    doc["departments"] = {}
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    profile = (await client.get("me", headers=headers)).json()["model_policy"]
    assert profile["gateway_status"] == "ready"
    assert [m["id"] for m in profile["models"]] == ["fixture/employee-chat"]
    for status in (200, 429):
        req = call()
        req["model_policy_version"] = profile["version"]
        del req["redaction_policy_version"]
        assert (await client.post("gateway/calls", headers=headers, json=req)).status_code == status
    assert len([r for r in calls if r[0] == "POST"]) == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_employee_chat_leaves_output_size_to_the_deployed_model(deployed, stream):
    client, headers, calls, _, _, _, _, _ = deployed
    req = call()
    req["model_policy_version"] = "server-1"
    del req["redaction_policy_version"]
    response = await client.post(
        "gateway/calls",
        headers={**headers, "Accept": "text/event-stream" if stream else "application/json"},
        json=req,
    )
    assert response.status_code == 200
    [body] = [row[3] for row in calls if row[0] == "POST"]
    assert "max_tokens" not in body and "max_completion_tokens" not in body


async def test_unlimited_default_counts_usage_and_later_finite_quota_is_not_refilled(deployed):
    client, headers, calls, ledger, _, settings, path, doc = deployed
    rule = next(iter(doc["departments"].values())).copy()
    doc.update(verified_employee_default=rule, employee_models={}, departments={})
    for version, limit, expected in [("uncapped", None, [200, 200]), ("recapped", 2, [429])]:
        rule["call_limit"] = limit
        doc["version"] = version
        path.write_text(json.dumps(doc))
        await publish(settings, ledger, actor="fixture-operator")
        for status in expected:
            req = call()
            req["model_policy_version"] = version
            del req["redaction_policy_version"]
            assert (
                await client.post("gateway/calls", headers=headers, json=req)
            ).status_code == status
    assert len([r for r in calls if r[0] == "POST"]) == 2


async def test_default_does_not_regrant_withdrawn_or_explicit_empty_employee(deployed):
    client, headers, calls, ledger, prefix, settings, path, doc = deployed
    emp = next(iter(doc["employee_models"]))
    doc.update(
        verified_employee_default=next(iter(doc["departments"].values())),
        employee_models={},
        version="inherited",
    )
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")

    async def status():
        return (await client.get("me", headers=headers)).json()["model_policy"]["gateway_status"]

    assert await status() == "ready"
    await ledger.hdel(f"{prefix}:employee:{emp}", "fixture/employee-chat")
    assert await status() == "no-access"
    doc.update(employee_models={emp: []}, version="explicit-deny")
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    assert await status() == "no-access"
    assert not [r for r in calls if r[0] == "POST"]
