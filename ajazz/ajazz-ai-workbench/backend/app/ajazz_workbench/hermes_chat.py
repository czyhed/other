"""Preserve native text and tool turns through department redaction and Magpie."""

import asyncio
import json
from contextlib import AsyncExitStack

import httpx
from fastapi.responses import JSONResponse

from ajazz_workbench.contracts.usage import UsageErrorCategory
from ajazz_workbench.gateway_calls import AdmissionError, InferenceStreamResponse, PayloadGuard
from ajazz_workbench.magpie_stream import (
    InvalidStream,
    UpstreamStreamError,
    _events,
    stream_error_category,
)
from ajazz_workbench.model_policy import gateway_usage, magpie_client

LIMIT = 8 * 1024 * 1024
FIELDS = {
    "messages",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "stream",
    "stream_options",
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "reasoning_effort",
    "stop",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "response_format",
}


def prepare_payload(body, guard: PayloadGuard):
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AdmissionError(400, "invalid_messages")
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") not in (
            "user",
            "system",
            "developer",
            "assistant",
            "tool",
        ):
            raise AdmissionError(400, "invalid_messages")
        allowed = {"role", "name", "content", "tool_call_id", "tool_calls"}
        # Hermes replays the assistant's reasoning on DeepSeek follow-up and tool turns.
        if msg["role"] == "assistant" and isinstance(msg.get("reasoning_content"), str):
            allowed.add("reasoning_content")
        if msg.keys() - allowed:
            raise AdmissionError(400, "unsupported_message")
        content = msg.get("content")
        if isinstance(content, list):
            if not all(
                isinstance(p, dict)
                and p.keys() == {"text", "type"}
                and p["type"] == "text"
                and isinstance(p["text"], str)
                for p in content
            ):
                raise AdmissionError(400, "unsupported_content")
        elif content is not None and not isinstance(content, str):
            raise AdmissionError(400, "unsupported_content")
        guard.message(msg)
    payload = {"messages": messages}
    for key, value in body.items():
        if key not in FIELDS or key == "messages":
            continue
        if key == "tools" and isinstance(value, list):
            payload[key] = [guard.tool(tool, invocation=False) for tool in value]
        elif key in ("tools", "tool_choice", "response_format"):
            payload[key] = guard.tree("tool", value, preserve=True)
        else:
            payload[key] = guard.tree("message", value)
    guard.check_keys(payload)
    return json.dumps(payload, allow_nan=False)


async def forward(reserved, alias):
    payload = json.loads(reserved.content)
    payload["model"] = reserved.model_id
    resources = AsyncExitStack()
    streaming = False
    try:
        client = await resources.enter_async_context(
            magpie_client(
                reserved.config, on_dispatch=reserved.usage.mark_dispatched,
                protection=reserved.governance.protection,
                default_timeout=httpx.Timeout(120, connect=3),
            )
        )
        upstream = await resources.enter_async_context(
            client.stream("POST", "/v1/chat/completions", json=payload)
        )
        upstream.raise_for_status()
        mime = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
        if payload.get("stream") and mime == "text/event-stream":
            state = "fee-or-result-pending-verification"
            error: UsageErrorCategory | None = "interrupted"

            async def chunks():
                nonlocal state, error
                finished_id = None
                try:
                    finished = False
                    truncated = False
                    async for row in _events(upstream):
                        if row == "[DONE]" and finished:
                            state = "incomplete" if truncated else "completed"
                            error = None
                            yield b"data: [DONE]\n\n"
                            return
                        chunk = json.loads(row)
                        if isinstance(chunk, dict) and "error" in chunk:
                            raise UpstreamStreamError
                        if not isinstance(chunk, dict) or not isinstance(chunk.get("choices"), list):
                            raise InvalidStream
                        terminal = False
                        for choice in chunk["choices"]:
                            if not isinstance(choice, dict):
                                raise InvalidStream
                            reason = choice.get("finish_reason")
                            finished |= reason is not None
                            truncated |= reason == "length"
                            terminal |= reason in ("stop", "length", "tool_calls", "content_filter", "function_call")
                        if chunk.get("object") == "chat.completion.chunk":
                            chunk_id = chunk.get("id")
                            if terminal and isinstance(chunk_id, str) and chunk_id:
                                finished_id = chunk_id
                            if finished_id and chunk_id == finished_id and (terminal or not chunk["choices"]):
                                reserved.usage.confirm(gateway_usage(chunk.get("usage")))
                        chunk["model"] = alias
                        yield ("data: " + json.dumps(chunk) + "\n\n").encode()
                except (httpx.HTTPError, InvalidStream, ValueError, RecursionError) as exc:
                    error = stream_error_category(exc)
                    yield b'data: {"error":{"code":"model_unavailable","message":"Enterprise model stream interrupted"}}\n\n'

            async def close():
                try:
                    await resources.aclose()
                    await reserved.ledger.hset(reserved.entry, "state", state)
                finally:
                    if error is None:
                        await reserved.usage.finish(state)
                    else:
                        await reserved.usage.fail(error)

            streaming = True
            return InferenceStreamResponse(
                chunks(), media_type=mime, headers={"X-Accel-Buffering": "no"}, on_close=close,
            )
        if payload.get("stream") or mime != "application/json":
            raise InvalidStream
        data = bytearray()
        async for piece in upstream.aiter_bytes():
            if len(data) + len(piece) > LIMIT:
                raise InvalidStream
            data.extend(piece)
        reply = json.loads(data)
        if isinstance(reply, dict) and "error" in reply:
            raise UpstreamStreamError
        if not isinstance(reply, dict) or not isinstance(reply.get("choices"), list):
            raise InvalidStream
        reply["model"] = alias
        if reply.get("object") == "chat.completion":
            reserved.usage.confirm(gateway_usage(reply.get("usage")))
        truncated = any(
            isinstance(choice, dict) and choice.get("finish_reason") == "length"
            for choice in reply["choices"]
        )
        state = "incomplete" if truncated else "completed"
        await reserved.ledger.hset(reserved.entry, "state", state)
        response = JSONResponse(reply)
        await reserved.usage.finish(state)
        return response
    except (httpx.HTTPError, InvalidStream, ValueError, RecursionError) as exc:
        try:
            await reserved.ledger.hset(reserved.entry, "state", "fee-or-result-pending-verification")
        finally:
            await reserved.usage.fail(stream_error_category(exc))
        raise AdmissionError(502, "model_unavailable") from None
    except asyncio.CancelledError:
        await reserved.usage.fail("interrupted")
        raise
    finally:
        if not streaming:
            await resources.aclose()
