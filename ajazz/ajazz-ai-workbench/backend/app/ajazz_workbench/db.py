from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ajazz_workbench.config import get_settings


def create_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


async def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.state.session_factory


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = await get_session_factory(request)
    async with factory() as session:
        yield session
