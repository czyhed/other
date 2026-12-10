"""Server configuration uses private files and the same employee admission route."""

import json
from uuid import uuid4

import pytest
from ajazz_workbench.api.routes import workbench_auth as auth
from ajazz_workbench.config import Settings
from ajazz_workbench.main import api
from test_gateway_calls import call


def write_deployment(tmp_path, corp, origin, employee, department):
    key = tmp_path / "magpie-key"
    key.write_text("synthetic-server-gateway-key\n")
    key.chmod(0o600)
    document = {
        "enterprise_id": corp,
        "version": "server-1",
        "origin": origin,
        "gateway_key_file": str(key),
        "employee_models": {employee: ["fixture/employee-chat"]},
        "departments": {
            department: {
                "call_limit": 1,
                "model_ids": ["fixture/employee-chat"],
                "redaction_version": "server-rules-1",
                "mask_literals": ["synthetic-private"],
            }
        },
    }
    path = tmp_path / "gateway-deployment.json"
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    settings = Settings(
        _env_file=None,
        app_env="production",
        dingtalk_corp_id=corp,
        gateway_enabled=True,
        gateway_deployment_file=path,
    )
    return settings, path, document


def test_server_connection_requires_opt_in_and_keeps_credential_private(tmp_path):
    from ajazz_workbench.gateway_deployment import gateway_config

    settings, _, _ = write_deployment(
        tmp_path, "corp", "http://magpie:41000", str(uuid4()), str(uuid4())
    )
    config = gateway_config(settings)
    assert str(config.origin) == "http://magpie:41000/"
    assert config.gateway_key.get_secret_value() == "synthetic-server-gateway-key"
    assert "synthetic-server-gateway-key" not in repr(config)
    assert gateway_config(settings.model_copy(update={"gateway_enabled": False})) is None


@pytest.mark.parametrize(
    "origin",
    [
        "http://public.example:41000",
        "https://user:pass@gateway.invalid",
        "https://gateway.invalid/v1",
        "https://gateway.invalid/?x=1",
        "https://gateway.invalid/#x",
    ],
)
def test_invalid_server_origin_refuses_configuration(tmp_path, origin):
    from ajazz_workbench.gateway_deployment import DeploymentUnavailable, gateway_config

    settings, _, _ = write_deployment(tmp_path, "corp", origin, str(uuid4()), str(uuid4()))
    with pytest.raises(DeploymentUnavailable):
        gateway_config(settings)


@pytest.mark.parametrize(
    "change", ["wrong-enterprise", "missing-key", "loose-key", "symlink", "malformed"]
)
def test_invalid_private_material_refuses_without_secret_in_error(tmp_path, change):
    from ajazz_workbench.gateway_deployment import DeploymentUnavailable, gateway_config

    settings, path, _ = write_deployment(
        tmp_path, "corp", "https://gateway.invalid", str(uuid4()), str(uuid4())
    )
    key = tmp_path / "magpie-key"
    if change == "wrong-enterprise":
        settings = settings.model_copy(update={"dingtalk_corp_id": "another-corp"})
    elif change == "missing-key":
        key.unlink()
    elif change == "loose-key":
        key.chmod(0o644)
    elif change == "symlink":
        key.rename(tmp_path / "real-key")
        key.symlink_to(tmp_path / "real-key")
    else:
        path.write_text('{"gateway_key": "synthetic-server-gateway-key"')
    with pytest.raises(DeploymentUnavailable) as error:
        gateway_config(settings)
    assert "synthetic-server-gateway-key" not in str(error.value)


@pytest.fixture
async def deployed(permitted, services, magpie, tmp_path, monkeypatch):
    from ajazz_workbench.gateway_deployment import publish

    client, headers, calls, ledger, key, employee = permitted
    department = key.split(":")[-1]
    settings, path, document = write_deployment(
        tmp_path, services[1], magpie[0], employee, department
    )
    monkeypatch.setitem(api.dependency_overrides, auth.get_settings, lambda: settings)
    await publish(settings, ledger, actor="fixture-operator")
    prefix = f"gateway:{services[1]}"
    try:
        yield client, headers, calls, ledger, prefix, settings, path, document
    finally:
        async for item in ledger.scan_iter(match=prefix + ":*"):
            await ledger.delete(item)


@pytest.mark.parametrize("usage_case", ["absent", "null", "valid"])
async def test_deployed_employee_call_uses_server_credential_and_redaction(
    deployed, magpie, usage_case
):
    if usage_case == "null":
        magpie[3]["usage"] = None
    elif usage_case == "valid":
        magpie[3]["usage"] = {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}
    client, headers, calls, ledger, prefix, _, _, document = deployed
    profile = await client.get("me", headers=headers)
    assert profile.status_code == 200
    policy = profile.json()["model_policy"]
    assert policy["gateway_status"] == "ready"
    assert [m["id"] for m in policy["models"]] == ["fixture/employee-chat"]
    assert "synthetic-server-gateway-key" not in profile.text
    request = call()
    request["model_policy_version"] = "server-1"
    del request["redaction_policy_version"]
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed"
    posts = [r for r in calls if r[0] == "POST"]
    assert len(posts) == 1
    assert posts[0][2] == "Bearer synthetic-server-gateway-key"
    assert posts[0][3]["messages"] == [
        {"role": "user", "content": "note [REDACTED]\n\nsay [REDACTED]"}
    ]
    department = next(iter(document["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "available_calls") == "0"
    metadata = await ledger.hgetall(f"{prefix}:call:{request['call_id']}")
    if usage_case == "valid":
        assert metadata["usage_status"] == response.json()["usage_status"] == "reconciled"
        assert metadata["total_tokens"] == "12"
    else:
        assert metadata["usage_status"] == response.json()["usage_status"] == "unknown"
        assert "total_tokens" not in metadata
    assert metadata["fee_status"] == "unknown"
    assert "synthetic-private" not in str(metadata)


async def test_republish_and_higher_limit_preserve_consumed_quota(deployed):
    from ajazz_workbench.gateway_deployment import publish

    client, headers, _, ledger, prefix, settings, path, doc = deployed
    request = call()
    request["model_policy_version"] = "server-1"
    del request["redaction_policy_version"]
    assert (await client.post("gateway/calls", headers=headers, json=request)).status_code == 200
    await publish(settings, ledger, actor="fixture-operator")
    dept = next(iter(doc["departments"]))
    key = f"{prefix}:department:{dept}"
    assert await ledger.hget(key, "available_calls") == "0"
    doc["version"] = "server-2"
    doc["departments"][dept]["call_limit"] = 3
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    assert await ledger.hget(key, "available_calls") == "2"
    doc["version"] = "server-3"
    doc["departments"][dept]["call_limit"] = 0
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    assert await ledger.hget(key, "available_calls") == "0"


async def test_policy_withdrawal_stale_republish_and_replay_cannot_dispatch(deployed):
    from ajazz_workbench.gateway_deployment import DeploymentUnavailable, publish

    client, headers, calls, ledger, _, settings, path, doc = deployed
    old = json.dumps(doc)
    doc["version"] = "server-2"
    doc["employee_models"] = {}
    path.write_text(json.dumps(doc))
    await publish(settings, ledger, actor="fixture-operator")
    request = call()
    request["model_policy_version"] = "server-2"
    del request["redaction_policy_version"]
    denied = await client.post("gateway/calls", headers=headers, json=request)
    assert denied.status_code == 403
    path.write_text(old)
    with pytest.raises(DeploymentUnavailable):
        await publish(settings, ledger, actor="fixture-operator")
    request["model_policy_version"] = "server-1"
    assert (await client.post("gateway/calls", headers=headers, json=request)).status_code == 503
    assert not [r for r in calls if r[0] == "POST"]


async def test_publication_during_admission_cannot_spend_old_policy(deployed, monkeypatch):
    from ajazz_workbench import gateway_calls
    from ajazz_workbench.gateway_deployment import publish

    client, headers, calls, ledger, prefix, settings, path, doc = deployed
    original = gateway_calls.employee_model_policy

    async def catalog_then_change(*args, **kwargs):
        policy = await original(*args, **kwargs)
        doc["version"] = "server-2"
        path.write_text(json.dumps(doc))
        await publish(settings, ledger, actor="fixture-operator")
        return policy

    monkeypatch.setattr(gateway_calls, "employee_model_policy", catalog_then_change)
    request = call()
    request["model_policy_version"] = "server-1"
    del request["redaction_policy_version"]
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code in {403, 409}
    assert not [r for r in calls if r[0] == "POST"]
    dept = next(iter(doc["departments"]))
    assert await ledger.hget(f"{prefix}:department:{dept}", "available_calls") == "1"


@pytest.mark.parametrize("withdrawal", ["department", "department-model", "employee-ledger"])
async def test_profile_does_not_advertise_withdrawn_effective_grants(deployed, withdrawal):
    from ajazz_workbench.gateway_deployment import publish

    client, headers, calls, ledger, prefix, settings, path, doc = deployed
    if withdrawal == "employee-ledger":
        employee = next(iter(doc["employee_models"]))
        await ledger.hdel(f"{prefix}:employee:{employee}", "fixture/employee-chat")
    else:
        doc["version"] = "server-2"
        if withdrawal == "department":
            doc["departments"] = {}
        else:
            doc["departments"][next(iter(doc["departments"]))]["model_ids"] = ["fixture/other-chat"]
        path.write_text(json.dumps(doc))
        await publish(settings, ledger, actor="fixture-operator")
    response = await client.get("me", headers=headers)
    assert response.status_code == 200
    assert response.json()["model_policy"]["models"] == []
    assert response.json()["model_policy"]["gateway_status"] == "no-access"
    assert not [r for r in calls if r[0] == "POST"]


async def test_unpublished_or_changed_same_version_is_not_effective(deployed):
    client, headers, calls, _, _, _, path, doc = deployed
    doc["departments"][next(iter(doc["departments"]))]["mask_literals"] = ["different"]
    path.write_text(json.dumps(doc))
    request = call()
    request["model_policy_version"] = "server-1"
    del request["redaction_policy_version"]
    assert (await client.post("gateway/calls", headers=headers, json=request)).status_code == 503
    assert not [r for r in calls if r[0] == "POST"]
