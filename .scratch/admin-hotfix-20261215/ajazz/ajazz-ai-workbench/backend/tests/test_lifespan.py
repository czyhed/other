from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from ajazz_workbench import cache, db
from ajazz_workbench.main import app
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine


def test_overlapping_lifespans_own_and_close_only_their_resources(monkeypatch):
    engines = [AsyncMock(spec=AsyncEngine), AsyncMock(spec=AsyncEngine)]
    clients = [AsyncMock(), AsyncMock()]
    monkeypatch.setattr(db, "create_engine", Mock(side_effect=engines))
    monkeypatch.setattr(cache, "create_redis_client", Mock(side_effect=clients))
    used = []

    def sessions(engine, **_):
        @asynccontextmanager
        async def session():
            used.append(engine)
            yield AsyncMock()

        return session

    monkeypatch.setattr("ajazz_workbench.main.async_sessionmaker", sessions)
    with TestClient(app) as outer:
        assert outer.get("/api/v1/health/ready").status_code == 200
        with TestClient(app) as inner:
            assert inner.get("/api/v1/health/ready").status_code == 200
            assert outer.get("/api/v1/health/ready").status_code == 200
        engines[1].dispose.assert_awaited_once()
        clients[1].aclose.assert_awaited_once()
        engines[0].dispose.assert_not_awaited()
        clients[0].aclose.assert_not_awaited()
        assert outer.get("/api/v1/health/ready").status_code == 200
    assert used == [engines[0], engines[1], engines[0], engines[0]]
    assert [c.ping.await_count for c in clients] == [3, 1]
    engines[0].dispose.assert_awaited_once()
    clients[0].aclose.assert_awaited_once()


def test_partial_startup_releases_database_engine(monkeypatch):
    engine = AsyncMock(spec=AsyncEngine)
    monkeypatch.setattr(db, "create_engine", lambda: engine)
    monkeypatch.setattr(cache, "create_redis_client", Mock(side_effect=RuntimeError("unavailable")))
    with pytest.raises(RuntimeError, match="unavailable"), TestClient(app):
        pytest.fail("unexpected startup success")
    engine.dispose.assert_awaited_once()
