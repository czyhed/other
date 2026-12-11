import asyncio
import logging
import signal
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ajazz_workbench.config import get_settings
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.repositories.usage import UsageRepository
from ajazz_workbench.services.usage_events import _usage_keys

_LOG = logging.getLogger(__name__)
_GROUP = "projection"
_RETENTION = timedelta(days=30)
_TAKE = """
if redis.call('EXISTS', KEYS[1]) == 0 then return {{}, 0} end
local group = ARGV[1]
local consumer = ARGV[2]
local count = ARGV[3]
local create = redis.pcall('XGROUP', 'CREATE', KEYS[1], group, '0-0')
if create.err and string.sub(create.err, 1, 9) ~= 'BUSYGROUP' then return create end
local claimed = redis.call('XAUTOCLAIM', KEYS[1], group, consumer, ARGV[4], '0-0', 'COUNT', count)
local lost = #claimed[3]
if lost > 0 then redis.call('HSET', KEYS[2], 'gap', 1) end
if #claimed[2] > 0 then return {claimed[2], lost} end
-- Do not grow the pending list if this worker or its predecessor failed to commit.
if redis.call('XPENDING', KEYS[1], group)[1] > 0 then return {{}, lost} end
local fresh = redis.call('XREADGROUP', 'GROUP', group, consumer, 'COUNT', count,
                         'STREAMS', KEYS[1], '>')
if fresh then return {fresh[1][2], lost} end
return {{}, lost}
"""
_ACK = """
if ARGV[2] == '1' then
    redis.call('HSET', KEYS[2], 'gap', 1)
end
local count = 0
for i = 3, #ARGV do
    local id = ARGV[i]
    if redis.call('XACK', KEYS[1], ARGV[1], id) == 1 then
        count = count + 1
        if redis.call('XDEL', KEYS[1], id) == 1 then
            redis.call('HINCRBY', KEYS[2], 'removed', 1)
        end
    end
end
return count
"""


async def project_batch(
    redis: Redis,
    sessions: async_sessionmaker[AsyncSession],
    enterprise_id: str,
    *,
    consumer: str,
    batch_size: int = 50,
    claim_idle_ms: int = 30_000,
) -> int:
    """Commit an enterprise's batch before acknowledging its delivery."""
    if not 1 <= batch_size <= 100 or claim_idle_ms < 0:
        raise ValueError("Projection requires a batch size of 1–100 and a nonnegative idle time")
    stream, metadata = _usage_keys(enterprise_id)
    messages, missing = await redis.eval(
        _TAKE, 2, stream, metadata, _GROUP, consumer, batch_size, claim_idle_ms
    )
    if missing:
        _LOG.warning("usage_projection_missing_pending count=%d", missing)
    if not messages:
        return 0

    cutoff = datetime.now(UTC) - _RETENTION
    invalid = 0
    async with sessions.begin() as session:
        for _, fields in messages:
            try:
                if (
                    len(fields) != 2
                    or fields[0] not in ("event", b"event")
                    or len(fields[1]) > 8192
                ):
                    raise ValueError
                event = UsageEvent.model_validate_json(fields[1])
                if event.enterprise_id != enterprise_id or "\0" in event.model_id:
                    raise ValueError
            except ValueError:
                invalid += 1
                continue
            if event.started_at >= cutoff:
                await UsageRepository.apply(session, event)
    if invalid:
        _LOG.warning("usage_projection_invalid_event count=%d", invalid)
    return await redis.eval(
        _ACK, 2, stream, metadata, _GROUP, int(bool(invalid)), *(key for key, _ in messages)
    )


async def expire_reports(
    sessions: async_sessionmaker[AsyncSession],
    before_utc: datetime,
    *,
    enterprise_id: str,
    batch_size: int = 500,
) -> int:
    """Delete one bounded batch strictly before the cutoff, only in this report."""
    if before_utc.utcoffset() is None or not 1 <= batch_size <= 1000:
        raise ValueError("Expiry requires an aware cutoff and a batch size of 1–1000")
    oldest = (
        select(UsageCall.call_id)
        .where(UsageCall.enterprise_id == enterprise_id, UsageCall.started_at < before_utc)
        .order_by(UsageCall.started_at, UsageCall.call_id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
        # Materialize once; a re-evaluated SKIP LOCKED subquery can exceed the limit.
        .cte("oldest")
        .prefix_with("MATERIALIZED", dialect="postgresql")
    )
    async with sessions.begin() as session:
        result = await session.execute(
            delete(UsageCall)
            .where(
                UsageCall.enterprise_id == enterprise_id,
                UsageCall.call_id.in_(select(oldest.c.call_id)),
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount


async def _run_worker(
    redis: Redis,
    sessions: async_sessionmaker[AsyncSession],
    enterprise_id: str,
    stop: asyncio.Event,
) -> None:
    loop = asyncio.get_running_loop()
    next_expiry = loop.time()
    retry = 1
    while not stop.is_set():
        if loop.time() >= next_expiry:
            try:
                async with asyncio.timeout(10):
                    expired = await expire_reports(
                        sessions, datetime.now(UTC) - _RETENTION, enterprise_id=enterprise_id
                    )
            except (SQLAlchemyError, OSError, TimeoutError):
                _LOG.warning("usage_projection_expiry_failed")
                next_expiry = loop.time() + 60
            else:
                # Continue draining old rows in later iterations without starving projection.
                next_expiry = loop.time() + (0 if expired == 500 else 60)
        if stop.is_set():
            break
        try:
            async with asyncio.timeout(10):
                acknowledged = await project_batch(
                    redis, sessions, enterprise_id, consumer="usage-projection"
                )
        except (RedisError, SQLAlchemyError, OSError, TimeoutError):
            delay = retry
            retry = min(retry * 2, 30)
            _LOG.warning("usage_projection_retry delay_seconds=%d", delay)
        else:
            delay = 0 if acknowledged else 1
            retry = 1
        if delay:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass


async def _main() -> None:
    settings = get_settings()
    if not settings.dingtalk_corp_id.strip():
        raise SystemExit("DINGTALK_CORP_ID is required for usage projection")
    logging.basicConfig(level=settings.log_level)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    engine = create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": 3,
            "command_timeout": 8,
            "server_settings": {"statement_timeout": "8000", "lock_timeout": "2000"},
        },
    )
    try:
        async with Redis.from_url(
            settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
        ) as redis:
            await _run_worker(redis, async_sessionmaker(engine), settings.dingtalk_corp_id, stop)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
