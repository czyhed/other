"""Preserve native text and tool turns through department redaction and Magpie."""

import json
from contextlib import AsyncExitStack

import anyio
import httpx
from fastapi.responses import JSONResponse, StreamingResponse

from ajazz_workbench.gateway_calls import AdmissionError
from ajazz_workbench.magpie_stream import InvalidStream, _events
from ajazz_workbench.model_policy import magpie_client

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


def prepare_payload(body, pattern):
    def mask(value):
        if isinstance(value, str):
            result = pattern.sub("[REDACTED]", value)
            if pattern.search(result):
                raise AdmissionError(403, "redaction_not_confirmed")
            return result
        if isinstance(value, list):
            return [mask(item) for item in value]
        if isinstance(value, dict):
            if any(pattern.search(key) for key in value):
                raise AdmissionError(403, "redaction_not_confirmed")
            return {key: mask(item) for key, item in value.items()}
        return value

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
        for call in msg.get("tool_calls", []):
            fn = call["function"]
            fn["arguments"] = json.dumps(mask(json.loads(fn["arguments"])), ensure_ascii=False)
    return json.dumps(mask({k: v for k, v in body.items() if k in FIELDS}), allow_nan=False)


async def forward(reserved, alias):
    payload = json.loads(reserved.content)
    payload["model"] = reserved.model_id
    resources = AsyncExitStack()
    streaming = False
    try:
        client = await resources.enter_async_context(magpie_client(reserved.config))
        upstream = await resources.enter_async_context(
            client.stream(
                "POST", "/v1/chat/completions", json=payload, timeout=httpx.Timeout(120, connect=3)
            )
        )
        upstream.raise_for_status()
        mime = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
        if payload.get("stream") and mime == "text/event-stream":

            async def chunks():
                state = "fee-or-result-pending-verification"
                try:
                    finished = False
                    async for row in _events(upstream):
                        if row == "[DONE]" and finished:
                            state = "completed"
                            yield b"data: [DONE]\n\n"
                            return
                        chunk = json.loads(row)
                        if (
                            not isinstance(chunk, dict)
                            or "error" in chunk
                            or not isinstance(chunk.get("choices"), list)
                        ):
                            raise InvalidStream
                        for choice in chunk["choices"]:
                            if not isinstance(choice, dict):
                                raise InvalidStream
                            finished |= choice.get("finish_reason") is not None
                        chunk["model"] = alias
                        yield ("data: " + json.dumps(chunk) + "\n\n").encode()
                except (httpx.HTTPError, InvalidStream, ValueError, RecursionError):
                    yield b'data: {"error":{"code":"model_unavailable","message":"Enterprise model stream interrupted"}}\n\n'
                finally:
                    with anyio.CancelScope(shield=True):
                        await resources.aclose()
                        await reserved.ledger.hset(reserved.entry, "state", state)

            streaming = True
            return StreamingResponse(chunks(), media_type=mime, headers={"X-Accel-Buffering": "no"})
        if payload.get("stream") or mime != "application/json":
            raise InvalidStream
        data = bytearray()
        async for piece in upstream.aiter_bytes():
            if len(data) + len(piece) > LIMIT:
                raise InvalidStream
            data.extend(piece)
        reply = json.loads(data)
        if (
            not isinstance(reply, dict)
            or not isinstance(reply.get("choices"), list)
            or "error" in reply
        ):
            raise InvalidStream
        reply["model"] = alias
        await reserved.ledger.hset(reserved.entry, "state", "completed")
        return JSONResponse(reply)
    except (httpx.HTTPError, InvalidStream, ValueError, RecursionError):
        await reserved.ledger.hset(reserved.entry, "state", "fee-or-result-pending-verification")
        raise AdmissionError(502, "model_unavailable") from None
    finally:
        if not streaming:
            await resources.aclose()
