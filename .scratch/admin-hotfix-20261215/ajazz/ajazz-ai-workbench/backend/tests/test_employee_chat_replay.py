import json

import pytest
from ajazz_workbench.gateway_deployment import publish

pytest_plugins = ("test_gateway_deployment",)


async def grant_for(client, desktop):
    grant = await client.post("https://backend.invalid/model/v1/session", headers=desktop)
    assert grant.status_code == 200
    data = grant.json()
    return data["model"], {"Authorization": "Bearer " + data["access_token"]}


async def test_native_reasoning_tool_continuation(deployed):
    client, desktop, upstream, *_ = deployed
    model, headers = await grant_for(client, desktop)
    messages = [
        {"role": "user", "content": "Create test.md"},
        {
            "role": "assistant",
            "content": None,
            "reasoning_content": "Use synthetic-private",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "write_file", "arguments": '{"path":"test.md"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "Created test.md"},
    ]
    response = await client.post(
        "https://backend.invalid/model/v1/chat/completions",
        headers=headers,
        json={"model": model, "messages": messages},
    )
    assert response.status_code == 200, response.text
    forwarded = [call[3] for call in upstream if call[0] == "POST"][-1]["messages"]
    assert forwarded[1]["reasoning_content"] == "Use [REDACTED]"
    assert forwarded[1]["tool_calls"][0]["id"] == forwarded[2]["tool_call_id"] == "call-1"


@pytest.mark.parametrize(
    "extra,role",
    [
        ({"reasoning_content": {}}, "assistant"),
        ({"reasoning_content": "text"}, "user"),
        ({"unknown": True}, "assistant"),
        ({"tool_calls": [{"function": "invalid"}]}, "assistant"),
        ({"tool_calls": [{"function": {"arguments": "{"}}]}, "assistant"),
    ],
)
async def test_unsupported_history_is_rejected_before_dispatch(deployed, extra, role):
    client, desktop, upstream, *_ = deployed
    model, headers = await grant_for(client, desktop)
    response = await client.post(
        "https://backend.invalid/model/v1/chat/completions",
        headers=headers,
        json={"model": model, "messages": [{"role": role, "content": "text", **extra}]},
    )
    assert response.status_code == 400
    assert not [call for call in upstream if call[0] == "POST"]


async def test_department_structural_collision_still_prevents_dispatch(deployed, govern):
    client, desktop, posts, ledger, _, settings, path, document = deployed
    department = next(iter(document["departments"]))
    document["departments"][department]["mask_literals"] = ["role"]
    document["version"] = "structural"
    path.write_text(json.dumps(document))
    await publish(settings, ledger, actor="fixture-operator")
    await govern(fields=[])
    model, headers = await grant_for(client, desktop)
    response = await client.post(
        "https://backend.invalid/model/v1/chat/completions", headers=headers,
        json={"model": model, "messages": [{"role": "user", "content": "safe"}]},
    )
    assert response.status_code == 403
    assert not [row for row in posts if row[0] == "POST"]


async def test_employee_chat_under_unlimited_department_policy(deployed):
    client, desktop, _, ledger, prefix, settings, path, document = deployed
    department, rule = next(iter(document["departments"].items()))
    rule["call_limit"] = None
    document["version"] = "unlimited-test"
    path.write_text(json.dumps(document))
    await publish(settings, ledger, actor="test")
    model, headers = await grant_for(client, desktop)
    for turn in range(5):
        response = await client.post(
            "https://backend.invalid/model/v1/chat/completions",
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": str(turn)}]},
        )
        assert response.status_code == 200, response.text
    assert await ledger.hmget(
        f"{prefix}:department:{department}", "available_calls", "used_calls"
    ) == ["unlimited", "5"]
