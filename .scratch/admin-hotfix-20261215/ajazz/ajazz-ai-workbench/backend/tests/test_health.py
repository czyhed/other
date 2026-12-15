import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from ajazz_workbench.api.routes import health
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.db import get_session_factory
from ajazz_workbench.main import api, app
from fastapi.testclient import TestClient


@pytest.fixture
def probes(monkeypatch):
    database, redis = AsyncMock(), AsyncMock()
    events = []

    @asynccontextmanager
    async def session():
        try:
            yield database
        finally:
            events.append("database released")

    async def ping():
        events.append("redis pinged")

    redis.ping.side_effect = ping
    monkeypatch.setitem(api.dependency_overrides, get_session_factory, lambda: session)
    monkeypatch.setitem(api.dependency_overrides, get_redis_client, lambda: redis)
    return database, redis, events


def test_ready_succeeds_with_dependency_overrides(probes):
    _, _, events = probes
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok", "redis": "ok"}
    assert events == ["database released", "redis pinged"]


@pytest.mark.parametrize("check", ["database", "redis"])
@pytest.mark.parametrize("failure", ["exception", "timeout"])
def test_ready_failure_is_bounded_and_logs_only_safe_fields(
    probes, check, failure, monkeypatch, caplog
):
    database, redis, events = probes
    probe = database.execute if check == "database" else redis.ping
    if failure == "timeout":

        async def stalled(*_):
            await asyncio.Event().wait()

        monkeypatch.setattr(health, "READINESS_TIMEOUT_SECONDS", 0.05)
        probe.side_effect = stalled
        kind = "TimeoutError"
    else:
        probe.side_effect = RuntimeError("private-detail")
        kind = "RuntimeError"
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready", headers={"X-Request-ID": "probe-123"})
    assert response.status_code == 503
    assert response.headers["x-request-id"] == "probe-123"
    assert response.json() == {
        "error": {
            "code": "READINESS_FAILED",
            "message": "Service readiness check failed",
            "request_id": "probe-123",
        }
    }
    assert f"check={check} kind={kind} request_id=probe-123" in caplog.text
    assert "private-detail" not in caplog.text + response.text
    assert events == ["database released"]
    if check == "database":
        redis.ping.assert_not_awaited()


@pytest.mark.parametrize(
    "origin, allowed", [("http://localhost:5173", True), ("https://other.invalid", False)]
)
def test_unexpected_dependency_error_keeps_cors_policy(monkeypatch, origin, allowed):
    def broken_dependency():
        raise RuntimeError("private-detail")

    monkeypatch.setitem(api.dependency_overrides, get_session_factory, broken_dependency)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/health/ready", headers={"Origin": origin})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "private-detail" not in response.text
    assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
