"""Employee inference routes publish metadata from disposable upstream responses."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from ajazz_workbench import gateway_calls
from ajazz_workbench.config import Settings
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.main import app
from ajazz_workbench.services.usage_events import _usage_keys
from pydantic import ValidationError
from test_gateway_calls import call

CHAT = "https://backend.invalid/model/v1/chat/completions"
SESSION = "https://backend.invalid/model/v1/session"
TOKENS = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}


@pytest.fixture
async def usage_stream(deployed):
    _, _, _, ledger, _, settings, _, _ = deployed
    events, coverage = _usage_keys(settings.dingtalk_corp_id)

    async def read():
        return [
            UsageEvent.model_validate_json(item["event"]) for _, item in await ledger.xrange(events)
        ]

    try:
        yield read
    finally:
        await ledger.delete(events, coverage)


@pytest.fixture
async def native(deployed):
    client, desktop, *_ = deployed
    grant = (await client.post(SESSION, headers=desktop)).json()
    return client, {"Authorization": "Bearer " + grant["access_token"]}, grant["model"]


@pytest.fixture
def upstream(monkeypatch, magpie):
    sent = []
    original = httpx.AsyncHTTPTransport.handle_async_request

    def use(response):
        async def request(transport, outgoing):
            if str(outgoing.url) == magpie[0] + "/v1/chat/completions":
                sent.append(json.loads(await outgoing.aread()))
                return response()
            return await original(transport, outgoing)

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", request)
        return sent

    return use


def chunk(choices, **fields):
    return {
        "object": "chat.completion.chunk",
        "id": "fixture-upstream-id",
        "choices": choices,
        **fields,
    }


def sse(*rows):
    frames = [
        "data: " + (row if isinstance(row, str) else json.dumps(row)) + "\n\n" for row in rows
    ]
    return httpx.Response(200, text="".join(frames), headers={"Content-Type": "text/event-stream"})


async def test_native_stream_tracks_employee_without_body(native, deployed, usage_stream, upstream):
    client, headers, alias = native
    _, _, _, ledger, prefix, settings, _, deployment = deployed
    sent = upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "synthetic-reply"}, "finish_reason": "stop"}]),
            chunk([], usage={**TOKENS, "private_receipt_field": "synthetic-receipt-detail"}),
            "[DONE]",
        )
    )
    body = {
        "model": alias,
        "messages": [{"role": "user", "content": "synthetic-private"}],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    response = await client.post(CHAT, headers=headers, json=body)
    assert response.status_code == 200
    assert response.text.endswith("data: [DONE]\n\n")
    assert f'"model": "{alias}"' in response.text
    assert [item["messages"] for item in sent] == [[{"role": "user", "content": "[REDACTED]"}]]
    assert sent[0]["stream_options"] == {"include_usage": True}
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    employee = UUID(next(iter(deployment["employee_models"])))
    department = UUID(next(iter(deployment["departments"])))
    assert first.employee_id == last.employee_id == employee
    assert first.department_id == last.department_id == department
    assert first.enterprise_id == last.enterprise_id == settings.dingtalk_corp_id
    assert first.call_id == last.call_id
    assert first.started_at == last.started_at
    assert first.model_id == last.model_id == "fixture/employee-chat"
    assert await ledger.hget(f"{prefix}:call:{first.call_id}", "state") == "completed"
    assert first.dispatched and first.status == "started" and first.total_tokens is None
    assert last.dispatched and last.status == "completed" and last.usage_status == "confirmed"
    assert last.duration_ms is not None
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (5, 3, 8)
    raw, _ = _usage_keys(settings.dingtalk_corp_id)
    payloads = await ledger.xrange(raw)
    assert "synthetic-" not in json.dumps(payloads)
    assert all("price" not in json.loads(fields["event"]) for _, fields in payloads)


async def test_native_capture_snapshots_rate_for_resolved_model(
    native, deployed, usage_stream, magpie, monkeypatch,
):
    client, headers, alias = native
    settings = deployed[5]
    started_at = datetime(2026, 2, 1, tzinfo=UTC)
    timestamps = iter((started_at, datetime(2026, 4, 1, tzinfo=UTC)))

    class CallClock:
        @staticmethod
        def now(_zone):
            # The next clock read would be after the rate changes.
            return next(timestamps)

    monkeypatch.setattr(gateway_calls, "datetime", CallClock)
    catalog = [
        {
            "model_id": model,
            "version": version,
            "effective_at": date,
            "input_usd_per_million": "0.12345678",
            "output_usd_per_million": "2.43219876",
        }
        for model, version, date in [
            ("fixture/employee-chat", "future", "2026-03-01T00:00:00Z"),
            ("fixture/employee-chat", "current", "2026-02-01T00:00:00Z"),
            ("fixture/employee-chat", "old", "2026-01-01T00:00:00Z"),
            ("fixture/other-model", "unrelated", "2026-02-01T00:00:00Z"),
        ]
    ]
    settings.usage_price_schedule = Settings(_env_file=None, usage_price_schedule=catalog).usage_price_schedule
    magpie[3]["usage"] = TOKENS

    response = await client.post(
        CHAT, headers=headers, json={"model": alias, "messages": [{"role": "user", "content": "hi"}]}
    )

    assert response.status_code == 200
    start, receipt = await usage_stream()
    assert start.started_at == receipt.started_at == started_at
    assert start.price == receipt.price
    assert start.price.model_dump(mode="json") == {
        "version": "current",
        "input_usd_per_million": "0.12345678",
        "output_usd_per_million": "2.43219876",
    }


async def test_native_buffered_tracks_trusted_zero(native, deployed, usage_stream, magpie):
    client, headers, alias = native
    magpie[3]["usage"] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    response = await client.post(
        CHAT,
        headers=headers,
        json={"model": alias, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200 and response.json()["model"] == alias
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    _, _, _, ledger, prefix, settings, _, deployment = deployed
    assert first.employee_id == last.employee_id == UUID(next(iter(deployment["employee_models"])))
    assert first.department_id == last.department_id == UUID(next(iter(deployment["departments"])))
    assert first.enterprise_id == last.enterprise_id == settings.dingtalk_corp_id
    assert first.call_id == last.call_id and first.started_at == last.started_at
    assert await ledger.hget(f"{prefix}:call:{last.call_id}", "state") == "completed"
    assert last.status == "completed" and last.dispatched and last.usage_status == "confirmed"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (0, 0, 0)


@pytest.mark.parametrize("receipt", [None, {**TOKENS, "total_tokens": "8"}])
@pytest.mark.parametrize("stream", [False, True])
async def test_missing_usage_keeps_valid_native_reply(
    native, usage_stream, upstream, stream, receipt
):
    client, headers, alias = native
    if stream:
        rows = [chunk([{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}])]
        if receipt is not None:
            rows.append(chunk([], usage=receipt))
        upstream(lambda: sse(*rows, "[DONE]"))
    else:
        upstream(
            lambda: httpx.Response(
                200,
                json={
                    "object": "chat.completion",
                    "choices": [],
                    **({"usage": receipt} if receipt else {}),
                },
            )
        )
    response = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": stream,
        },
    )
    assert response.status_code == 200
    if stream:
        assert response.text.endswith("data: [DONE]\n\n")
    else:
        assert response.json()["model"] == alias
    first, last = await usage_stream()
    assert first.status == "started" and last.status == "completed"
    assert last.usage_status == "unknown"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (None, None, None)


@pytest.mark.parametrize(
    ("receipt_form", "expected_status", "expected_total"),
    [("mismatched", "unknown", None), ("inline", "confirmed", 8), ("conflict", "pending", None)],
)
async def test_native_stream_only_settles_correlated_receipts(
    native,
    usage_stream,
    upstream,
    receipt_form,
    expected_status,
    expected_total,
):
    client, headers, alias = native
    terminal = chunk([{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}])
    rows = [terminal]
    if receipt_form == "mismatched":
        rows.append({**chunk([], usage=TOKENS), "id": "different-upstream-id"})
    elif receipt_form == "inline":
        terminal["usage"] = TOKENS
    else:
        rows.extend(
            [
                chunk([], usage=TOKENS),
                chunk([], usage={**TOKENS, "prompt_tokens": 4, "total_tokens": 7}),
            ]
        )
    upstream(lambda: sse(*rows, "[DONE]"))
    response = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    )
    assert response.status_code == 200 and response.text.endswith("data: [DONE]\n\n")
    _, last = await usage_stream()
    assert (last.usage_status, last.total_tokens) == (expected_status, expected_total)


def gateway_request():
    request = call()
    request["model_policy_version"] = "server-1"
    del request["redaction_policy_version"]
    return request


async def test_gateway_replay_does_not_emit_or_dispatch_twice(deployed, usage_stream, magpie):
    client, headers, calls, ledger, prefix, settings, _, deployment = deployed
    request = gateway_request()
    request["department_id"] = str(uuid4())
    magpie[3]["usage"] = TOKENS
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 200 and response.json()["usage_status"] == "reconciled"
    duplicate = await client.post("gateway/calls", headers=headers, json=request)
    assert duplicate.status_code == 409 and duplicate.json() == {"error": "duplicate_call"}
    assert len([item for item in calls if item[0] == "POST"]) == 1
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    employee = UUID(next(iter(deployment["employee_models"])))
    department = UUID(next(iter(deployment["departments"])))
    assert first.employee_id == last.employee_id == employee
    assert first.department_id == last.department_id == department
    assert first.enterprise_id == last.enterprise_id == settings.dingtalk_corp_id
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert first.status == "started" and last.status == "completed"
    assert first.dispatched and last.dispatched and last.usage_status == "confirmed"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (5, 3, 8)
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "1"


async def test_gateway_buffered_upstream_failure_keeps_original_error(
    deployed, usage_stream, upstream
):
    client, headers, _, ledger, prefix, _, _, _ = deployed
    request = gateway_request()
    posts = upstream(
        lambda: httpx.Response(503, json={"error": "synthetic-upstream-error", "usage": TOKENS})
    )
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 502 and response.json() == {
        "error": "result_pending_verification"
    }
    assert len(posts) == 1
    assert await ledger.hget(f"{prefix}:call:{request['call_id']}", "state") == "pending"
    first, last = await usage_stream()
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert last.status == "failed" and last.error_category == "upstream_error" and last.dispatched
    assert last.usage_status == "unknown" and last.total_tokens is None


async def test_gateway_rejected_employee_can_retry_same_call_id(deployed, usage_stream, magpie):
    client, headers, calls, ledger, prefix, _, _, deployment = deployed
    department = next(iter(deployment["departments"]))
    budget = f"{prefix}:department:{department}"
    request = gateway_request()
    await ledger.hset(budget, "available_calls", 0)
    denied = await client.post("gateway/calls", headers=headers, json=request)
    assert denied.status_code == 429 and denied.json() == {"error": "quota_denied"}
    assert len([item for item in calls if item[0] == "POST"]) == 0
    assert await ledger.hget(budget, "available_calls") == "0"
    events = await usage_stream()
    assert len(events) == 1
    rejected = events[0]
    assert rejected.employee_id == UUID(next(iter(deployment["employee_models"])))
    assert rejected.department_id == UUID(department)
    assert rejected.status == "rejected" and not rejected.dispatched
    assert rejected.error_category == "quota_rejected" and rejected.total_tokens is None

    await ledger.hset(budget, "available_calls", 1)
    magpie[3]["usage"] = TOKENS
    allowed = await client.post("gateway/calls", headers=headers, json=request)
    assert allowed.status_code == 200
    rejected, started, done = await usage_stream()
    assert rejected.call_id != started.call_id == done.call_id == UUID(request["call_id"])
    assert done.status == "completed" and done.total_tokens == 8


async def test_native_rejected_employee_does_not_dispatch(native, deployed, usage_stream):
    client, headers, alias = native
    _, _, calls, ledger, prefix, _, _, deployment = deployed
    department = next(iter(deployment["departments"]))
    await ledger.hset(f"{prefix}:department:{department}", "available_calls", 0)
    denied = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert denied.status_code == 429 and denied.json() == {"error": "quota_denied"}
    assert len([item for item in calls if item[0] == "POST"]) == 0
    events = await usage_stream()
    assert len(events) == 1
    rejected = events[0]
    assert rejected.employee_id == UUID(next(iter(deployment["employee_models"])))
    assert rejected.department_id == UUID(department)
    assert rejected.model_id == "fixture/employee-chat"
    assert rejected.status == "rejected" and not rejected.dispatched
    assert rejected.error_category == "quota_rejected" and rejected.total_tokens is None
    assert not await ledger.exists(f"{prefix}:call:{rejected.call_id}")


async def test_native_rejection_excludes_unverified_model_and_identity(native, usage_stream):
    client, headers, _ = native
    denied = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": "synthetic-private",
            "employee_id": str(uuid4()),
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert denied.status_code == 403 and denied.json() == {"error": "model_not_authorized"}
    (rejected,) = await usage_stream()
    assert rejected.status == "rejected" and not rejected.dispatched
    assert rejected.model_id == "unknown" and rejected.error_category == "admission_rejected"

    unverified = await client.post(CHAT, json={"model": "synthetic-private"})
    assert unverified.status_code == 401
    assert await usage_stream() == [rejected]


async def test_native_interruption_after_dispatch_preserves_stream_error(
    native, usage_stream, upstream
):
    client, headers, alias = native
    posts = upstream(
        lambda: sse(chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": None}]))
    )
    response = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    )
    assert response.status_code == 200 and len(posts) == 1
    assert "partial" in response.text and "model_unavailable" in response.text
    assert "[DONE]" not in response.text
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    assert first.status == "started" and first.call_id == last.call_id
    assert last.dispatched and last.status == "interrupted" and last.error_category == "interrupted"
    assert last.usage_status == "unknown" and last.total_tokens is None


async def test_native_stream_failure_keeps_trusted_receipt(native, usage_stream, upstream):
    client, headers, alias = native
    upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": "stop"}]),
            chunk([], usage=TOKENS),
            {"error": {"message": "synthetic-upstream-error", "code": "synthetic-upstream-code"}},
        )
    )
    response = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    )
    assert response.status_code == 200
    assert "model_unavailable" in response.text and "[DONE]" not in response.text
    assert "synthetic-upstream" not in response.text
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    assert first.call_id == last.call_id and last.dispatched
    assert last.status == "failed" and last.error_category == "upstream_error"
    assert last.usage_status == "confirmed" and last.total_tokens == 8


async def test_gateway_stream_failure_keeps_receipt_and_existing_response(
    deployed, usage_stream, upstream
):
    client, headers, _, ledger, prefix, _, _, _ = deployed
    request = gateway_request()
    posts = upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": "stop"}]),
            chunk([], usage=TOKENS),
            {"error": {"message": "synthetic-upstream-error"}},
        )
    )
    response = await client.post(
        "gateway/calls",
        headers={**headers, "Accept": "text/event-stream"},
        json=request,
    )
    assert response.status_code == 200 and len(posts) == 1
    wire = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert [item["state"] for item in wire] == ["streaming", "fee-or-result-pending-verification"]
    assert wire[-1]["usage_status"] == "unknown" and "synthetic-upstream-error" not in response.text
    legacy = await ledger.hgetall(f"{prefix}:call:{request['call_id']}")
    assert legacy["usage_status"] == "unknown" and "total_tokens" not in legacy
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert first.status == "started" and last.status == "failed"
    assert last.error_category == "upstream_error" and last.dispatched
    assert last.usage_status == "confirmed" and last.total_tokens == 8


async def drop_response(path, headers, body, *, on_message):
    async def asgi_app(scope, receive, send):
        async def disconnected(message):
            if message["type"] == on_message:
                raise OSError("synthetic ASGI disconnect")
            await send(message)

        await app({**scope, "asgi": {"spec_version": "2.4"}}, receive, disconnected)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=asgi_app), base_url="https://backend.invalid/"
    ) as client:
        with pytest.raises(OSError, match="synthetic ASGI disconnect"):
            await client.post(path, headers=headers, json=body)


async def test_gateway_stream_reservation_without_dispatch_is_not_usage(
    deployed,
    usage_stream,
    monkeypatch,
):
    client, headers, calls, ledger, prefix, _, _, deployment = deployed
    request = gateway_request()
    original = httpx.AsyncClient.build_request

    def build(client, method, url, **kwargs):
        if str(url) == "/v1/chat/completions":
            raise httpx.LocalProtocolError("synthetic request could not be built")
        return original(client, method, url, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "build_request", build)
    response = await client.post(
        "gateway/calls",
        headers={**headers, "Accept": "text/event-stream"},
        json=request,
    )
    assert response.status_code == 200 and "fee-or-result-pending-verification" in response.text
    department = next(iter(deployment["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "1"
    assert (
        await ledger.hget(f"{prefix}:call:{request['call_id']}", "state")
        == "fee-or-result-pending-verification"
    )
    assert [item for item in calls if item[0] == "POST"] == []
    assert await usage_stream() == []


@pytest.mark.parametrize("on_message", ["http.response.start", "http.response.body"])
async def test_native_disconnect_after_dispatch_finalizes(
    native, usage_stream, upstream, on_message
):
    _, headers, alias = native
    posts = upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": None}]),
        )
    )
    await drop_response(
        CHAT,
        headers,
        {
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
        on_message=on_message,
    )
    assert len(posts) == 1
    events = await usage_stream()
    assert len(events) == 2
    first, last = events
    assert first.status == "started" and first.call_id == last.call_id
    assert last.dispatched and last.status == "interrupted" and last.total_tokens is None


async def test_gateway_tool_continuation_counts_as_a_new_call(deployed, usage_stream, upstream):
    client, headers, _, ledger, prefix, _, _, deployment = deployed
    department = next(iter(deployment["departments"]))
    await ledger.hset(f"{prefix}:department:{department}", "available_calls", 2)
    tool_call = {
        "id": "tool-1",
        "type": "function",
        "function": {"name": "lookup", "arguments": '{"query":"synthetic-private"}'},
    }
    responses = iter(
        [
            sse(
                chunk(
                    [
                        {
                            "index": 0,
                            "delta": {"tool_calls": [{"index": 0, **tool_call}]},
                            "finish_reason": "tool_calls",
                        }
                    ]
                ),
                chunk([], usage=TOKENS),
                "[DONE]",
            ),
            sse(
                chunk([{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}]),
                chunk([], usage={"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}),
                "[DONE]",
            ),
        ]
    )
    posts = upstream(lambda: next(responses))
    request = gateway_request()
    prompt = {"role": "user", "content": "synthetic-private"}
    request["payload"]["messages"] = [prompt]
    request["payload"]["tools"] = [{"type": "function", "function": {"name": "lookup"}}]
    first = await client.post("gateway/calls", headers=headers, json=request)
    assert first.status_code == 200 and first.json()["finish_reason"] == "tool_calls"
    continuation = {**request, "call_id": str(uuid4())}
    continuation["payload"]["messages"] = [
        prompt,
        {"role": "assistant", "tool_calls": first.json()["tool_calls"]},
        {"role": "tool", "tool_call_id": "tool-1", "content": "synthetic-private"},
    ]
    second = await client.post("gateway/calls", headers=headers, json=continuation)
    assert second.status_code == 200 and second.json()["output_chunk"] == "done"
    assert len(posts) == 2 and posts[-1]["messages"][-1]["content"] == "[REDACTED]"
    events = await usage_stream()
    assert [(event.call_id, event.status, event.total_tokens) for event in events] == [
        (UUID(request["call_id"]), "started", None),
        (UUID(request["call_id"]), "completed", 8),
        (UUID(continuation["call_id"]), "started", None),
        (UUID(continuation["call_id"]), "completed", 3),
    ]
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "2"


async def test_capture_write_failure_preserves_reply_and_quota(
    native, deployed, usage_stream, caplog
):
    client, headers, alias = native
    _, _, calls, ledger, prefix, settings, _, deployment = deployed
    events, _ = _usage_keys(settings.dingtalk_corp_id)
    await ledger.set(events, "fixture-wrong-type")
    response = await client.post(
        CHAT,
        headers=headers,
        json={
            "model": alias,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert response.status_code == 200 and response.json()["model"] == alias
    assert len([item for item in calls if item[0] == "POST"]) == 1
    assert caplog.text.count("usage_event_write_failed") == 2
    department = next(iter(deployment["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "1"


@pytest.mark.parametrize("updates", [{"input_usd_per_million": "NaN"}, {"input_usd_per_million": "0.000000001"},
                                    {"output_usd_per_million": "-1"}, {"effective_at": "2026-01-01T00:00:00"}])
def test_price_schedule_rejects_invalid_rates_at_startup(monkeypatch, updates):
    row = {"model_id": "fixture/employee-chat", "version": "v1", "effective_at": "2026-01-01T00:00:00Z",
           "input_usd_per_million": "0", "output_usd_per_million": "0"}
    monkeypatch.setenv("USAGE_PRICE_SCHEDULE", json.dumps([row | updates]))
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_price_schedule_rejects_ambiguous_effective_time(monkeypatch):
    row = {"model_id": "fixture/employee-chat", "version": "v1", "effective_at": "2026-01-01T00:00:00Z",
           "input_usd_per_million": "0", "output_usd_per_million": "0"}
    monkeypatch.setenv("USAGE_PRICE_SCHEDULE", json.dumps([row, row | {"version": "v2"}]))
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
