"""Bounded incremental OpenAI-compatible SSE. No request or reply text is logged."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from hashlib import sha256

import httpx

from ajazz_workbench.config import GatewayConfig
from ajazz_workbench.contracts.gateway_governance import Protection
from ajazz_workbench.contracts.gateway_v1 import TaskState, TokenUsage, ToolCall
from ajazz_workbench.contracts.usage import UsageErrorCategory
from ajazz_workbench.model_policy import gateway_usage, magpie_client, magpie_error_category


@dataclass(frozen=True)
class StreamPart:
    state: TaskState
    text: str | None = None
    usage: TokenUsage | None = None
    response_digest: str | None = None
    tool_calls: list[ToolCall] | None = None
    finish_reason: str | None = None
    error_category: UsageErrorCategory | None = None


class InvalidStream(Exception):
    pass


class StreamInterrupted(InvalidStream):
    pass


class UpstreamStreamError(InvalidStream):
    pass


def stream_error_category(exc: Exception) -> UsageErrorCategory:
    if isinstance(exc, StreamInterrupted):
        return "interrupted"
    if isinstance(exc, UpstreamStreamError):
        return "upstream_error"
    return magpie_error_category(exc)


async def _events(response: httpx.Response) -> AsyncIterator[str]:
    # No fixed read chunk size: httpx may otherwise hold a complete small delta until EOF.
    buf = bytearray()
    fields = []
    size = 0
    async for piece in response.aiter_bytes():
        buf.extend(piece)
        while (end := buf.find(b"\n")) >= 0:
            line = bytes(buf[:end]).removesuffix(b"\r")
            del buf[: end + 1]
            size += len(line) + 1
            if size > 65536:
                raise InvalidStream
            if not line:
                if fields:
                    yield b"\n".join(fields).decode("utf-8")
                fields = []
                size = 0
            elif line.startswith(b"data:"):
                fields.append(line[5:].removeprefix(b" "))
            elif line.startswith(b"event:") and line[6:].strip() == b"error":
                raise UpstreamStreamError
        if size + len(buf) > 65536:
            raise InvalidStream
    # No [DONE] was consumed. In particular do not dispatch an unterminated event.
    raise StreamInterrupted


async def stream_text(
    config: GatewayConfig,
    model_id: str,
    content: str,
    reasoning_effort: str | None = None,
    *,
    messages: list[dict] | None = None,
    tools: list[dict] | None = None,
    on_dispatch: Callable[[], None] | None = None,
    on_usage: Callable[[TokenUsage], None] | None = None,
    protection: Protection | None = None,
) -> AsyncIterator[StreamPart]:
    calls = {}
    saw_text = False
    reason = None
    usage = None
    invalid_usage = False
    stream_id = None
    try:
        async with (
            asyncio.timeout(120),
            magpie_client(
                config, on_dispatch=on_dispatch, protection=protection,
                default_timeout=httpx.Timeout(30, connect=2),
            ) as client,
            client.stream(
                "POST",
                "/v1/chat/completions",
                json={
                    "model": model_id,
                    "messages": messages
                    if messages is not None
                    else [{"role": "user", "content": content}],
                    **({"tools": tools} if tools else {}),
                    **({} if config.deployment_digest else {"max_tokens": 256}),
                    **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
                    "stream": True,
                    "stream_options": {"include_usage": True},
                },
                headers={"Accept": "text/event-stream"},
            ) as response,
        ):
            response.raise_for_status()
            if (
                response.headers.get("content-type", "").partition(";")[0].strip().lower()
                != "text/event-stream"
            ):
                raise InvalidStream
            async for data in _events(response):
                if data == "[DONE]":
                    if reason not in ("stop", "tool_calls", "length"):
                        raise InvalidStream
                    if reason == "stop" and (not saw_text or calls):
                        raise InvalidStream
                    parsed = [ToolCall.model_validate(calls[i]) for i in sorted(calls)]
                    if reason == "tool_calls" and (
                        not parsed or len({c.id for c in parsed}) != len(parsed)
                    ):
                        raise InvalidStream
                    for call in parsed:
                        if not isinstance(json.loads(call.function.arguments), dict):
                            raise InvalidStream
                    state = TaskState.INCOMPLETE if reason == "length" else TaskState.COMPLETED
                    yield StreamPart(
                        state,
                        usage=usage,
                        response_digest=sha256(stream_id.encode()).hexdigest(),
                        tool_calls=parsed or None,
                        finish_reason=reason,
                    )
                    return
                row = json.loads(data)
                if isinstance(row, dict) and "error" in row:
                    raise UpstreamStreamError
                if not isinstance(row, dict) or row.get("object") != "chat.completion.chunk":
                    raise InvalidStream
                rid = row.get("id")
                if not isinstance(rid, str) or not rid or (stream_id and rid != stream_id):
                    raise InvalidStream
                stream_id = rid
                choices = row.get("choices")
                if not isinstance(choices, list) or len(choices) > 1:
                    raise InvalidStream
                if choices:
                    ch = choices[0]
                    if (
                        reason
                        or not isinstance(ch, dict)
                        or ch.get("index") != 0
                        or not isinstance((delta := ch.get("delta")), dict)
                    ):
                        raise InvalidStream
                    if delta.get("role") not in (None, "assistant") or any(
                        delta.get(k) for k in ("function_call", "refusal")
                    ):
                        raise InvalidStream
                    fragments = delta.get("tool_calls") or []
                    if not isinstance(fragments, list) or len(fragments) > 16:
                        raise InvalidStream
                    for fragment in fragments:
                        if not isinstance(fragment, dict):
                            raise InvalidStream
                        index = fragment.get("index")
                        if type(index) is not int or not 0 <= index < 16:
                            raise InvalidStream
                        current = calls.setdefault(
                            index,
                            {
                                "id": "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if fragment.get("type", "function") != "function":
                            raise InvalidStream
                        fn = fragment.get("function", {})
                        if not isinstance(fn, dict):
                            raise InvalidStream
                        for target, key, value in (
                            (current, "id", fragment.get("id", "")),
                            (current["function"], "name", fn.get("name", "")),
                            (current["function"], "arguments", fn.get("arguments", "")),
                        ):
                            if not isinstance(value, str):
                                raise InvalidStream
                            target[key] += value
                            if len(target[key]) > (32768 if key == "arguments" else 128):
                                raise InvalidStream
                    text = delta.get("content")
                    if text is not None and not isinstance(text, str):
                        raise InvalidStream
                    reason = ch.get("finish_reason")
                    if reason not in (None, "length", "stop", "tool_calls"):
                        raise InvalidStream
                    if text:
                        saw_text = True
                        yield StreamPart(TaskState.STREAMING, text)
                if row.get("usage") is not None:
                    # Even a malformed receipt consumes the single final usage slot.
                    if not reason or invalid_usage:
                        raise InvalidStream
                    receipt = gateway_usage(row["usage"])
                    if receipt is not None and on_usage is not None:
                        on_usage(receipt)
                    if usage is not None:
                        raise InvalidStream
                    usage = receipt
                    invalid_usage = receipt is None
    except (httpx.HTTPError, InvalidStream, ValueError, TimeoutError, RecursionError) as exc:
        yield StreamPart(
            TaskState.FEE_OR_RESULT_PENDING_VERIFICATION, error_category=stream_error_category(exc)
        )
