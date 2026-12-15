"""Employee inference routes publish metadata from disposable upstream responses."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpcore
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
    response = await client.post(CHAT, headers=headers | {"X-Request-ID": "repeatable-client-id"}, json=body)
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
    wires = [json.loads(fields["event"]) for _, fields in payloads]
    assert all("price" not in wire for wire in wires)
    assert {wire.get("request_id") for wire in wires} == {response.headers["X-Request-ID"]}
    assert UUID(response.headers["X-Request-ID"]).version == 4
    assert [wire["queue_wait_ms"] for wire in wires] == [None, None]
    assert [wire.get("schema_version") for wire in wires] == [2, 2]
    assert len({UUID(wire["event_id"]) for wire in wires}) == 2


@pytest.mark.parametrize("enabled", [False, True])
async def test_switching_wire_version_preserves_capture(native, deployed, monkeypatch, enabled):
    client, headers, alias = native
    _, _, _, ledger, _, settings, *_ = deployed
    stream, metadata = _usage_keys(settings.dingtalk_corp_id)
    try:
        monkeypatch.setattr(settings, "usage_versioned_events_enabled", enabled)
        reply = await client.post(CHAT, headers=headers, json={
            "model": alias, "messages": [{"role": "user", "content": "fixture"}],
        })
        assert reply.status_code == 200
        wires = [json.loads(fields["event"]) for _, fields in await ledger.xrange(stream)]
        assert len(wires) == 2
        assert [wire.get("schema_version") for wire in wires] == ([2, 2] if enabled else [None, None])
        for wire in wires:
            assert set(wire) == {
                "enterprise_id", "call_id", "employee_id", "department_id", "started_at",
                "model_id", "dispatched", "status", "duration_ms", "error_category",
                "input_tokens", "output_tokens", "total_tokens", "usage_status",
            } | ({"schema_version", "event_id", "request_id", "queue_wait_ms"} if enabled else set())
    finally:
        await ledger.delete(stream, metadata)


@pytest.mark.parametrize(
    ("delta", "reasons", "expected"),
    [
        ({"content": "partial"}, ["length"], "incomplete"),
        ({"content": "partial"}, ["length", "stop"], "incomplete"),
        (
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": "{}"},
                    }
                ]
            },
            ["tool_calls"],
            "completed",
        ),
    ],
)
async def test_native_stream_preserves_frames_and_records_finish_reason(
    native, deployed, usage_stream, upstream, delta, reasons, expected
):
    client, headers, alias = native
    _, _, _, ledger, prefix, *_ = deployed
    rows = [chunk([{"index": 0, "delta": delta, "finish_reason": None}])]
    for index, reason in enumerate(reasons):
        rows.append(chunk([{"index": index, "delta": {}, "finish_reason": reason}]))
    rows.append(chunk([], usage=TOKENS))
    posts = upstream(lambda: sse(*rows, "[DONE]"))
    response = await client.post(
        CHAT,
        headers=headers,
        json={"model": alias, "messages": [{"role": "user", "content": "hi"}], "stream": True},
    )
    assert response.status_code == 200 and len(posts) == 1
    assert response.text.endswith("data: [DONE]\n\n")
    frames = response.text.removesuffix("data: [DONE]\n\n").strip().split("\n\n")
    assert [json.loads(frame.removeprefix("data: ")) for frame in frames] == [
        {**row, "model": alias} for row in rows
    ]
    first, last = await usage_stream()
    assert first.status == "started" and first.call_id == last.call_id
    assert last.status == expected and last.error_category is None
    assert await ledger.hget(f"{prefix}:call:{last.call_id}", "state") == expected
    assert last.usage_status == "confirmed"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (5, 3, 8)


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


async def test_native_buffered_length_preserves_reply_and_counts_incomplete(
    native, deployed, usage_stream, magpie
):
    client, headers, alias = native
    _, _, _, ledger, prefix, *_ = deployed
    magpie[3].update(finish_reason="length", usage=TOKENS)
    response = await client.post(
        CHAT, headers=headers, json={"model": alias, "messages": [{"role": "user", "content": "hi"}]}
    )
    assert response.status_code == 200
    reply = response.json()
    assert reply["model"] == alias and reply["usage"] == TOKENS
    assert reply["choices"][0]["message"]["content"] == "synthetic upstream output"
    assert reply["choices"][0]["finish_reason"] == "length"
    first, last = await usage_stream()
    assert first.status == "started" and first.call_id == last.call_id
    assert last.status == "incomplete" and last.error_category is None
    assert await ledger.hget(f"{prefix}:call:{last.call_id}", "state") == "incomplete"
    assert last.usage_status == "confirmed"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (5, 3, 8)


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


def history(value, *, tool_id="call-1"):
    return [
        {"role": "system", "content": value},
        {"role": "user", "content": [{"type": "text", "text": value}]},
        {
            "role": "assistant",
            "tool_calls": [{
                "id": tool_id,
                "type": "function",
                "function": {
                    "name": "lookup",
                    "arguments": json.dumps({"nested": [{"image_url": value}]}).replace("@", "\\u0040"),
                },
            }],
        },
        {"role": "tool", "tool_call_id": tool_id, "content": value},
    ]


async def send_history(deployed, native, route, messages):
    client, desktop, *_ = deployed
    if route == "native":
        _, headers, alias = native
        return await client.post(CHAT, headers=headers, json={"model": alias, "messages": messages})
    request = gateway_request()
    request["payload"] = {"prompt": "ok", "messages": messages}
    return await client.post("gateway/calls", headers=desktop, json=request)


@pytest.mark.parametrize("route", ["native", "gateway"])
async def test_governance_masks_decoded_history_and_keeps_department_rules(
    deployed, native, upstream, govern, route,
):
    await govern(terms=["Hermes"])
    posts = upstream(
        lambda: httpx.Response(200, json={"choices": []}) if route == "native" else sse(
            chunk([{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]), "[DONE]",
        )
    )
    messages = history("test@example.org synthetic-private")
    if route == "native":
        messages[2]["reasoning_content"] = "test@example.org synthetic-private"
        messages.append({"role": "developer", "content": "test@example.org synthetic-private"})
    response = await send_history(deployed, native, route, messages)
    assert response.status_code == 200, response.text
    posted, = posts
    forwarded = posted["messages"]
    expected = "[hidden] [REDACTED]"
    assert forwarded[0]["content"] == forwarded[1]["content"][0]["text"] == expected
    assert forwarded[3]["content"] == expected
    arguments = forwarded[2]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(arguments) == {"nested": [{"image_url": expected}]}
    if route == "native":
        assert forwarded[2]["reasoning_content"] == forwarded[4]["content"] == expected


@pytest.mark.parametrize("route", ["native", "gateway"])
@pytest.mark.parametrize("source", ["system", "tool", "identifier", "numeric", "message"])
async def test_governance_rejection_precedes_masking_and_never_dispatches(
    deployed, native, usage_stream, govern, route, source,
):
    _, _, calls, ledger, prefix, _, _, deployment = deployed
    field = "tool" if source in ("identifier", "numeric") else source
    await govern(terms=["synthetic-private", "test@example.org", "17890000001"], fields=[field])
    messages = history("ok", tool_id="other@example.org" if source == "identifier" else "call-1")
    if source == "system":
        messages[0]["content"] = "synthetic-private"
    elif source == "tool":
        messages[2] = history("test@example.org")[2]
        assert "@" not in messages[2]["tool_calls"][0]["function"]["arguments"]
    elif source == "numeric":
        messages[2] = history(17890000001)[2]
    elif source == "message":
        messages[1]["content"][0]["text"] = "test@example.org"
    response = await send_history(deployed, native, route, messages)
    assert response.status_code == 403, response.text
    assert not [row for row in calls if row[0] == "POST"]
    department = next(iter(deployment["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "available_calls") == "1"
    rejected, = await usage_stream()
    assert not rejected.dispatched and rejected.error_category == "redaction_rejected"
    assert "example.org" not in rejected.model_dump_json()


async def test_governance_limits_verified_employee_across_both_routes(deployed, native, govern):
    client, desktop, calls, ledger, prefix, _, _, deployment = deployed
    _, headers, alias = native
    department = next(iter(deployment["departments"]))
    key = f"{prefix}:department:{department}"
    await ledger.hset(key, "available_calls", 4)
    await govern(requests_per_minute=1)
    response = await client.post(
        CHAT, headers=headers, json={"model": alias, "messages": [{"role": "user", "content": "ok"}]},
    )
    assert response.status_code == 200, response.text
    request = gateway_request()
    request["session_ref"] = str(uuid4())
    request["department_id"] = str(uuid4())
    limited = await client.post("gateway/calls", headers=desktop, json=request)
    assert limited.status_code == 429, limited.text
    assert len([row for row in calls if row[0] == "POST"]) == 1
    assert await ledger.hmget(key, "available_calls", "used_calls") == ["3", "1"]
    assert not await ledger.exists(f"{prefix}:call:{request['call_id']}")
    employee = next(iter(deployment["employee_models"]))
    bucket = f"{prefix}:rpm:{employee}"
    assert 0 < await ledger.ttl(bucket) <= 60
    await ledger.pexpire(bucket, 0)
    retry = await client.post("gateway/calls", headers=desktop, json=request)
    assert retry.status_code == 200, retry.text
    assert await ledger.hget(f"{prefix}:call:{request['call_id']}", "governance_revision") == "1"


async def test_connection_retry_uses_one_reservation_and_one_receipt(
    deployed, govern, usage_stream, monkeypatch, magpie,
):
    client, headers, calls, ledger, prefix, _, _, deployment = deployed
    await govern(timeout_seconds=7, connect_retries=1, requests_per_minute=1)
    magpie[3]["usage"] = TOKENS
    original = httpcore.AnyIOBackend.connect_tcp
    attempts = []

    async def connect(backend, host, port, **kwargs):
        attempts.append((host, port, kwargs["timeout"]))
        if len(attempts) == 2:  # Catalog connects first. Fail before the first completion POST.
            raise httpcore.ConnectError("synthetic offline")
        return await original(backend, host, port, **kwargs)

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    request = gateway_request()
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 200, response.text
    assert [timeout for _, _, timeout in attempts] == [2, 7, 7]
    assert len({(host, port) for host, port, _ in attempts}) == 1
    assert [row[0] for row in calls] == ["GET", "POST"]
    first, last = await usage_stream()
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert last.status == "completed" and last.total_tokens == 8
    department = next(iter(deployment["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "1"
    employee = next(iter(deployment["employee_models"]))
    assert await ledger.get(f"{prefix}:rpm:{employee}") == "1"


@pytest.mark.parametrize("route", ["native", "gateway"])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("configured", [False, True])
async def test_dispatch_timeout_and_no_replay_after_http_status_or_stream_start(
    deployed, native, govern, usage_stream, monkeypatch, route, stream, configured,
):
    if configured:
        await govern(timeout_seconds=7, connect_retries=2)
    client, desktop, *_ = deployed
    _, headers, alias = native
    original = httpx.AsyncHTTPTransport.handle_async_request
    timeouts = []

    async def request(transport, outgoing):
        if outgoing.method != "POST":
            return await original(transport, outgoing)
        timeouts.append(outgoing.extensions["timeout"])
        if not stream:
            return httpx.Response(503)
        return sse(chunk([{"index": 0, "delta": {"content": "partial"}}]))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", request)
    if route == "native":
        response = await client.post(CHAT, headers=headers, json={
            "model": alias, "messages": [{"role": "user", "content": "ok"}], "stream": stream,
        })
        wait, connect = 120, 3
    else:
        if stream:
            desktop = {**desktop, "Accept": "text/event-stream"}
        response = await client.post("gateway/calls", headers=desktop, json=gateway_request())
        wait, connect = (30 if stream else 2), 2
    if configured:
        wait = connect = 7
    assert timeouts == [{"connect": connect, "read": wait, "write": wait, "pool": wait}]
    assert response.status_code == (200 if stream else 502)
    if stream:
        assert "partial" in response.text
    first, last = await usage_stream()
    assert first.call_id == last.call_id
    assert last.status == ("interrupted" if stream else "failed")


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


async def test_gateway_buffered_keeps_complete_reply_with_inconsistent_usage(
    deployed, usage_stream, magpie
):
    client, headers, calls, ledger, prefix, _, _, _ = deployed
    request = gateway_request()
    magpie[3]["usage"] = {**TOKENS, "total_tokens": 9}
    response = await client.post("gateway/calls", headers=headers, json=request)
    assert response.status_code == 200
    reply = response.json()
    assert (reply["state"], reply["output_chunk"]) == ("completed", "synthetic upstream output")
    entry = await ledger.hgetall(f"{prefix}:call:{request['call_id']}")
    assert entry["state"] == "completed"
    assert reply["usage_status"] == entry["usage_status"] == "unknown"
    assert not TOKENS.keys() & entry.keys()
    assert len([item for item in calls if item[0] == "POST"]) == 1
    first, last = await usage_stream()
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert last.status == "completed" and last.usage_status == "unknown"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (None, None, None)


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
    assert rejected.request_id == UUID(denied.headers["x-request-id"])
    assert rejected.request_id != started.request_id == done.request_id == UUID(allowed.headers["x-request-id"])
    assert done.status == "completed" and done.total_tokens == 8


@pytest.mark.parametrize("historical", [None, "random", "legacy-null"])
async def test_each_rejection_summary_opens_the_same_usage_call(deployed, services, monkeypatch, historical):
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.main import api
    from ajazz_workbench.usage_projection import project_batch
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from test_admin import client, configured, login, settings
    from test_platform_audit import project

    employee, headers, _, ledger, prefix, cfg, _, deployment = deployed
    enterprise = cfg.dingtalk_corp_id
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    department = next(iter(deployment["departments"]))
    await ledger.hset(f"{prefix}:department:{department}", "available_calls", 0)
    body = gateway_request()
    if historical:
        from uuid import NAMESPACE_OID, uuid5

        # Original deployed denial key and wire formats, before the canonical ID existed.
        person = next(iter(deployment["employee_models"]))
        old_key = uuid5(NAMESPACE_OID, f"ajazz gateway rejection:{person}:{body['call_id']}")
        old_rid = uuid4() if historical == "random" else None
        old = UsageEvent(enterprise_id=enterprise, call_id=old_key, employee_id=person,
                         department_id=department, model_id=body["model_id"], started_at=datetime.now(UTC),
                         status="rejected", dispatched=False, error_category="quota_rejected",
                         schema_version=2 if old_rid else 1, request_id=old_rid)
        await ledger.xadd(_usage_keys(enterprise)[0], {"event": old.to_wire(versioned=bool(old_rid))})
        assert await project_batch(ledger, async_sessionmaker(services[0]), enterprise, consumer="old") == 1
    denied = [await employee.post("gateway/calls", headers=headers, json=body) for _ in range(2)]
    assert all(response.status_code == 429 for response in denied)
    project(enterprise)
    assert await project_batch(ledger, async_sessionmaker(services[0]), enterprise, consumer="retry") == 2
    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(enterprise)))
    async with client() as admin:
        assert (await login(admin)).status_code == 200
        summaries = (await admin.get("audit", params={"category": "model"})).json()["items"]
        assert len(summaries) == 2
        assert (await admin.get("calls")).json()["total"] == 1
        request_id = denied[0].headers["x-request-id"]
        for summary in summaries:
            detail = await admin.get(f'audit/{summary["id"]}/call')
            assert detail.status_code == 200, detail.text
            assert summary["result"] == detail.json()["status"] == "rejected"
            assert summary["request_id"] == summary["detail_json"]["request_id"] == detail.json()["request_id"] == request_id
        assert denied[1].headers["x-request-id"] == request_id


async def test_mixed_denials_open_their_own_projected_outcomes(deployed, services, monkeypatch):
    from ajazz_workbench.config import get_settings
    from ajazz_workbench.main import api
    from ajazz_workbench.usage_projection import project_batch
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from test_admin import client, configured, login, settings
    from test_platform_audit import project

    employee, headers, _, ledger, prefix, cfg, _, deployment = deployed
    enterprise = cfg.dingtalk_corp_id
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    department = next(iter(deployment["departments"]))
    budget = f"{prefix}:department:{department}"
    await ledger.hset(budget, "available_calls", 0)
    body = gateway_request()
    outcomes = {}
    for req, status, model, error in (
        (body | {"model_policy_version": "stale"}, 403, "unknown", "admission_rejected"),
        (body | {"redaction_policy_version": "stale"}, 403, body["model_id"], "redaction_rejected"),
        (body, 429, body["model_id"], "quota_rejected"),
    ):
        denied = await employee.post("gateway/calls", headers=headers, json=req)
        retry = await employee.post("gateway/calls", headers=headers, json=req)
        assert denied.status_code == retry.status_code == status
        rid = denied.headers["x-request-id"]
        assert rid == retry.headers["x-request-id"] and rid not in outcomes
        outcomes[rid] = ("rejected", model, error)
    await ledger.hset(budget, "available_calls", 1)
    admitted = await employee.post("gateway/calls", headers=headers, json=body)
    assert admitted.status_code == 200 and admitted.headers["x-request-id"] not in outcomes
    outcomes[admitted.headers["x-request-id"]] = ("completed", body["model_id"], None)
    project(enterprise)
    assert await project_batch(ledger, async_sessionmaker(services[0]), enterprise, consumer="outcomes") == 8
    monkeypatch.setitem(api.dependency_overrides, get_settings, configured(settings(enterprise)))
    async with client() as admin:
        assert (await login(admin)).status_code == 200
        summaries = (await admin.get("audit", params={"category": "model"})).json()["items"]
        assert len(summaries) == 7
        assert (await admin.get("calls")).json()["total"] == 4
        for summary in summaries:
            detail = await admin.get(f'audit/{summary["id"]}/call')
            assert detail.status_code == 200, detail.text
            row = detail.json()
            assert row["request_id"] == summary["request_id"] and row["model_id"] == summary["resource_id"]
            assert (row["status"], row["model_id"], row["error_category"]) == outcomes[row["request_id"]]


async def test_client_rejection_correlation_is_scoped_to_enterprise_employee_and_call(deployed):
    from ajazz_workbench.models import EmploymentStatus
    from ajazz_workbench.repositories.roster import RosterEntry
    from starlette.requests import Request

    _, _, _, ledger, _, cfg, _, deployment = deployed
    employee_id = UUID(next(iter(deployment["employee_models"])))
    department = UUID(next(iter(deployment["departments"])))
    call_id = uuid4()

    async def denied(enterprise, employee, call):
        request = Request({"type": "http"})
        roster = RosterEntry(employee, "Fixture", EmploymentStatus.ACTIVE, department, "Fixture", verified=True)
        usage = gateway_calls.CallUsage.for_employee(
            cfg.model_copy(update={"dingtalk_corp_id": enterprise}), roster, ledger, call, request,
        )
        await usage.reject("quota_denied", client_call_id=True)
        return UUID(request.state.request_id)

    enterprise = cfg.dingtalk_corp_id
    other = enterprise + "-other"
    try:
        assert len({
            await denied(enterprise, employee_id, call_id),
            await denied(other, employee_id, call_id),
            await denied(enterprise, uuid4(), call_id),
            await denied(enterprise, employee_id, uuid4()),
        }) == 4
    finally:
        await ledger.delete(*_usage_keys(enterprise), *_usage_keys(other))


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


@pytest.mark.parametrize("reason", [None, "length"])
async def test_native_interruption_after_dispatch_preserves_stream_error(
    native, usage_stream, upstream, reason
):
    client, headers, alias = native
    posts = upstream(
        lambda: sse(chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": reason}]))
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


@pytest.mark.parametrize("reason", ["stop", "length"])
async def test_native_stream_failure_keeps_trusted_receipt(
    native, deployed, usage_stream, upstream, reason
):
    client, headers, alias = native
    _, _, _, ledger, prefix, *_ = deployed
    upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": reason}]),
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
    assert (
        await ledger.hget(f"{prefix}:call:{last.call_id}", "state")
        == "fee-or-result-pending-verification"
    )
    assert last.status == "failed" and last.error_category == "upstream_error"
    assert last.usage_status == "confirmed" and last.total_tokens == 8


@pytest.mark.parametrize("receipt", [None, {**TOKENS, "total_tokens": "8"}])
async def test_gateway_stream_keeps_complete_reply_without_trusted_usage(
    deployed, usage_stream, upstream, receipt
):
    client, headers, _, ledger, prefix, _, _, deployment = deployed
    request = gateway_request()
    rows = [chunk([{"index": 0, "delta": {"content": "answer"}, "finish_reason": "stop"}])]
    if receipt is not None:
        rows.append(chunk([], usage=receipt))
    posts = upstream(lambda: sse(*rows, "[DONE]"))
    response = await client.post(
        "gateway/calls", headers={**headers, "Accept": "text/event-stream"}, json=request
    )
    assert response.status_code == 200 and len(posts) == 1
    delta, end = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert delta["output_chunk"] == "answer"
    assert (end["state"], end["finish_reason"]) == ("completed", "stop")
    entry = await ledger.hgetall(f"{prefix}:call:{request['call_id']}")
    assert entry["state"] == "completed"
    assert end["usage_status"] == entry["usage_status"] == "unknown"
    assert not TOKENS.keys() & entry.keys()
    department = next(iter(deployment["departments"]))
    assert await ledger.hget(f"{prefix}:department:{department}", "used_calls") == "1"
    first, last = await usage_stream()
    assert first.call_id == last.call_id == UUID(request["call_id"])
    assert last.status == "completed" and last.usage_status == "unknown"
    assert (last.input_tokens, last.output_tokens, last.total_tokens) == (None, None, None)


@pytest.mark.parametrize(
    ("reason", "tail", "status"),
    [
        ("stop", [], "interrupted"),
        (None, ["[DONE]"], "pending-verification"),
        ("stop", [chunk([], usage={}), chunk([], usage=TOKENS), "[DONE]"], "pending-verification"),
    ],
)
async def test_gateway_stream_rejects_incomplete_or_invalid_termination(
    deployed, usage_stream, upstream, reason, tail, status
):
    client, headers, *_ = deployed
    upstream(
        lambda: sse(
            chunk([{"index": 0, "delta": {"content": "partial"}, "finish_reason": reason}]),
            *tail,
        )
    )
    response = await client.post(
        "gateway/calls", headers={**headers, "Accept": "text/event-stream"}, json=gateway_request()
    )
    wire = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert [item["state"] for item in wire] == ["streaming", "fee-or-result-pending-verification"]
    _, last = await usage_stream()
    assert last.status == status and last.total_tokens is None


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


@pytest.mark.parametrize("fault", ["audit", "usage"])
async def test_model_capture_fault_leaves_inference_and_other_stream_available(
    native, deployed, monkeypatch, caplog, fault,
):
    from ajazz_workbench.audit import stream

    client, headers, alias = native
    _, _, _, ledger, _, cfg, *_ = deployed
    monkeypatch.setenv("AUDIT_ENABLED", "true")
    usage, _ = _usage_keys(cfg.dingtalk_corp_id)
    audit = stream(cfg.dingtalk_corp_id)
    broken, intact = (audit, usage) if fault == "audit" else (usage, audit)
    await ledger.set(broken, "unwritable-stream")
    try:
        body = {"model": alias, "messages": [{"role": "user", "content": "private-sample"}]}
        allowed = await client.post(CHAT, headers=headers, json=body)
        denied = await client.post(CHAT, headers=headers, json=body)
        assert allowed.status_code == 200 and allowed.json()["model"] == alias
        assert denied.status_code == 429 and denied.json()["error"] == "quota_denied"
        rows = [json.loads(fields["event"]) for _, fields in await ledger.xrange(intact)]
        outcome = "status" if fault == "audit" else "result"
        assert [(row[outcome], row["request_id"]) for row in rows[-2:]] == [
            ("completed", allowed.headers["x-request-id"]), ("rejected", denied.headers["x-request-id"]),
        ]
        assert ("platform_audit_gap" if fault == "audit" else "usage_event_write_failed") in caplog.text
        assert "private-sample" not in caplog.text + str(rows)
    finally:
        await ledger.delete(usage, audit)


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
                                    {"output_usd_per_million": "-1"}, {"effective_at": "2026-01-01T00:00:00"},
                                    {"effective_at": 86400}, {"version": "   "}, {"model_id": " fixture/chat"}])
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


def test_price_schedule_accepts_only_declared_usd_per_million_semantics():
    row = {"model_id": "fixture/chat", "version": "synthetic-v1", "effective_at": "2026-01-01T00:00:00Z",
           "input_usd_per_million": "1", "output_usd_per_million": "2"}
    for currency, unit, accepted in [("USD", "per_million_tokens", True), ("EUR", "per_million_tokens", False),
                                     ("USD", "per_token", False)]:
        try:
            Settings(_env_file=None, usage_price_schedule=[row | {"currency": currency, "unit": unit}])
            valid = True
        except ValidationError:
            valid = False
        assert valid is accepted
