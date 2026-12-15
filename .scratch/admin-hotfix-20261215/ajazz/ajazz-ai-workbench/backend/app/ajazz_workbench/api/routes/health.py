import asyncio

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.db import get_session_factory

router = APIRouter(prefix="/health", tags=["health"])
READINESS_TIMEOUT_SECONDS = 3.0


class ReadinessCheckError(Exception):
    def __init__(self, check: str, kind: str):
        self.check = check
        self.kind = kind


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    sessions: async_sessionmaker[AsyncSession] = Depends(get_session_factory),  # noqa: B008
    redis: Redis = Depends(get_redis_client),  # noqa: B008
) -> dict[str, str]:
    check = "database"
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            async with sessions() as session:
                await session.execute(text("SELECT 1"))
            check = "redis"
            await redis.ping()
    except Exception as exc:  # noqa: BLE001 -- sanitize driver failures; never catch cancellation.
        raise ReadinessCheckError(check, type(exc).__name__) from None
    return {"status": "ready", "database": "ok", "redis": "ok"}
