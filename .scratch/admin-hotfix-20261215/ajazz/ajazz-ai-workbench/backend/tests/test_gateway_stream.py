"""Drive actual ASGI response frames; the producer cannot send its tail until the client has a token."""

import asyncio
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import httpx
import pytest
import uvicorn
from ajazz_workbench.main import app
from test_auth_local_services import configure_test_policy
from test_gateway_calls import call


@pytest.fixture
async def http_api():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        sock.setblocking(False)
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="off", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}/api/workbench/",
                trust_env=False,
                timeout=5,
            ) as client:
                yield client
        finally:
            server.should_exit = True
            await task


@pytest.fixture
def streaming_magpie():
    release = Event()
    posts = []
    mode = {"end": "done"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"object":"list","data":[{"id":"fixture/employee-chat"}]}')

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append(body)
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/event-stream" if body.get("stream") else "application/json"
            )
            self.end_headers()
            if not body.get("stream"):
                self.wfile.write(
                    b'{"object":"chat.completion","choices":[{"message":{"role":"assistant","content":"buffered"},"finish_reason":"stop"}]}'
                )
                return

            def send(data):
                data = data if isinstance(data, str) else json.dumps(data)
                self.wfile.write(("data: " + data + "\n\n").encode())
                self.wfile.flush()

            def chunk(content, reason=None):
                return {
                    "id": "chatcmpl-test",
                    "object": "chat.completion.chunk",
                    "model": "employee-chat",
                    "choices": [
                        {"index": 0, "delta": {"content": content}, "finish_reason": reason}
                    ],
                }

            send(chunk("one"))
            release.wait(3)
            if mode["end"] == "drop":
                return
            if mode["end"] == "early-done":
                send("[DONE]")
                return
            send(chunk("two"))
            send(chunk(None, "length" if mode["end"] == "length" else "stop"))
            if mode["end"] == "missing-done":
                return
            send(
                {
                    "id": "chatcmpl-test",
                    "object": "chat.completion.chunk",
                    "model": "employee-chat",
                    "choices": [],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
                }
            )
            send("[DONE]")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", release, posts, mode
        finally:
            release.set()
            server.shutdown()
            thread.join()


async def events(response):
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            yield json.loads(line[6:])


async def test_first_delta_arrives_before_upstream_may_finish(
    http_api, permitted, services, streaming_magpie, monkeypatch
):
    _, headers, _, ledger, key, employee_id = permitted
    origin, release, posts, _ = streaming_magpie
    configure_test_policy(monkeypatch, services[1], origin, employee_id)
    req = call()
    req["reasoning_effort"] = "high"
    del req["redaction_policy_version"]
    async with http_api.stream(
        "POST", "gateway/calls", headers={**headers, "Accept": "text/event-stream"}, json=req
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        stream = events(response)
        first = await asyncio.wait_for(anext(stream), 1)
        assert first["state"] == "streaming" and first["output_chunk"] == "one"
        assert first["call_id"] == req["call_id"] and first["task_id"] == req["task_id"]
        release.set()
        remaining = [e async for e in stream]
        assert [(e["state"], e["output_chunk"]) for e in remaining] == [
            ("streaming", "two"),
            ("completed", None),
        ]
    assert len(posts) == 1 and posts[0]["stream"] is True
    assert posts[0]["reasoning_effort"] == "high"
    assert "synthetic-private" not in str(posts) and "[REDACTED]" in str(posts)
    assert await ledger.hget(key, "available_calls") == "0"
    entry = key.split(":department:")[0] + ":call:" + req["call_id"]
    receipt = await ledger.hgetall(entry)
    assert remaining[-1]["usage_status"] == receipt["usage_status"] == "reconciled"
    assert [receipt[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")] == [
        "1",
        "2",
        "3",
    ]
    assert receipt["fee_status"] == "unknown"
