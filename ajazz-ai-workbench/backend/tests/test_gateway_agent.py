"""Synthetic provider only; exercise the serialized enterprise/native contract."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import pytest
from ajazz_workbench.config import MagpieTestPolicy
from ajazz_workbench.gateway_calls import GatewayCall
from ajazz_workbench.magpie_stream import stream_text
from pydantic import ValidationError


def request(**payload):
    return {
        "task_id": str(uuid4()),
        "call_id": str(uuid4()),
        "session_ref": "chosen-session",
        "model_policy_version": "fixture-v1",
        "model_id": "fixture/vision",
        "capability": {"text": True, "image": False, "streaming": True},
        "source": "text",
        "payload": {"prompt": "Find the selected document", **payload},
    }


def test_native_tool_round_serializes_selected_context_and_results():
    raw = request(
        messages=[
            {"role": "user", "content": "Find the selected document"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": '{"query":"fixture"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "Selected public result"},
        ],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "Search public pages",
                    "parameters": {"type": "object"},
                },
            }
        ],
    )
    try:
        parsed = GatewayCall.model_validate(raw).model_dump(mode="json", exclude_none=True)
    except ValidationError:
        parsed = {}
    expected = raw["payload"]["messages"]
    expected[1].pop("content")  # optional null is absent on the serialized wire
    assert parsed.get("payload", {}).get("messages") == expected
    assert parsed["payload"]["tools"] == raw["payload"]["tools"]


def test_active_employee_route_rejects_image_capability():
    raw = request()
    raw["capability"]["image"] = True
    with pytest.raises(ValidationError):
        GatewayCall.model_validate(raw)


@pytest.mark.parametrize(
    "fragment", [None, [], {"index": 0, "function": []}, {"index": 0, "function": "invalid"}]
)
async def test_malformed_provider_tool_fragment_fails_closed(fragment):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            row = {
                "id": "malformed",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"tool_calls": [fragment]}}],
            }
            self.wfile.write(("data: " + json.dumps(row) + "\n\n").encode())

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = MagpieTestPolicy(
                origin=f"http://127.0.0.1:{server.server_port}",
                gateway_key="fixture",
                version="test",
                employee_models={},
            )
            parts = [part async for part in stream_text(config, "fixture/text", "Find")]
        finally:
            server.shutdown()
            thread.join()
    assert parts[-1].state == "fee-or-result-pending-verification"


async def test_provider_tool_deltas_finish_as_a_completed_tool_round():
    posts = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def send(row):
                self.wfile.write(
                    (
                        "data: " + (row if isinstance(row, str) else json.dumps(row)) + "\n\n"
                    ).encode()
                )

            def delta(value, reason=None):
                send(
                    {
                        "id": "fixture-call",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": value, "finish_reason": reason}],
                    }
                )

            delta(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "web_search", "arguments": '{"query":'},
                        }
                    ]
                }
            )
            delta({"tool_calls": [{"index": 0, "function": {"arguments": '"fixture"}'}}]})
            delta({}, "tool_calls")
            send(
                {
                    "id": "fixture-call",
                    "object": "chat.completion.chunk",
                    "choices": [],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
                }
            )
            send("[DONE]")

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = MagpieTestPolicy(
                origin=f"http://127.0.0.1:{server.server_port}",
                gateway_key="fixture",
                version="test",
                employee_models={},
            )
            parts = [part async for part in stream_text(config, "fixture/vision", "Find")]
        finally:
            server.shutdown()
            thread.join()
    assert parts[-1].state == "completed"
    assert [t.model_dump() for t in parts[-1].tool_calls] == [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "web_search", "arguments": '{"query":"fixture"}'},
        }
    ]
    assert parts[-1].usage.total_tokens == 6
