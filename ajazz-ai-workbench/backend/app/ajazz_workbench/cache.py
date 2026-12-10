from fastapi import Request
from redis.asyncio import Redis

from ajazz_workbench.config import get_settings


def create_redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


async def get_redis_client(request: Request) -> Redis:
    return request.state.redis
