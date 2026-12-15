import argparse
import asyncio
import json
import logging
import signal
import time
from calendar import monthrange
from datetime import UTC, datetime
from pathlib import Path

from asyncpg.exceptions import PostgresError
from redis.asyncio import Redis
from redis.client import NEVER_DECODE
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ajazz_workbench.config import get_settings
from ajazz_workbench.contracts.usage import UnsupportedUsageVersion, UsageEvent
from ajazz_workbench.repositories.usage import UsageRepository
from ajazz_workbench.services.usage_events import (
    HELD_CONSUMER,
    _usage_keys,
    usage_queue_status,
)
from ajazz_workbench.services.usage_events import PROJECTION_GROUP as _GROUP

_LOG = logging.getLogger(__name__)
_QUARANTINE_RETRY = "dead-letter-retry"
_TAKE = """
if redis.call('EXISTS', KEYS[1]) == 0 then return {{}, 0} end
local group = ARGV[1]
local consumer = ARGV[2]
local count = ARGV[3]
local create = redis.pcall('XGROUP', 'CREATE', KEYS[1], group, '0-0')
if create.err and string.sub(create.err, 1, 9) ~= 'BUSYGROUP' then return create end
local lost = 0
local function claim(owner)
    local rows = redis.call('XPENDING', KEYS[1], group, 'IDLE', ARGV[4], '-', '+', count, owner)
    if #rows == 0 then return {} end
    local ids = {}
    for _, row in ipairs(rows) do table.insert(ids, row[1]) end
    local claimed = redis.call('XCLAIM', KEYS[1], group, consumer, ARGV[4], unpack(ids))
    -- Redis 7 removes missing IDs from this owner's PEL on claim. Count just this
    -- claim's removals; the same atomic script cannot credit them again on restart.
    local missing = #ids - #claimed
    if missing > 0 then
        redis.call('HINCRBY', KEYS[2], 'removed', missing)
        redis.call('HSET', KEYS[2], 'gap', 1)
        lost = lost + missing
    end
    return claimed
end
local function fresh()
    local result = redis.call('XREADGROUP', 'GROUP', group, consumer, 'COUNT', count,
                              'STREAMS', KEYS[1], '>')
    return result and result[1][2] or {}
end
-- Drain interrupted database batches first. The review consumer keeps older entries pending.
local pending = redis.call('XPENDING', KEYS[1], group)
local active = 0
local retry = false
for _, owner in ipairs(pending[4] or {}) do
    if owner[1] == ARGV[6] then
        retry = true
    elseif owner[1] ~= ARGV[5] then
        active = active + tonumber(owner[2])
        local claimed = claim(owner[1])
        if #claimed > 0 then return {claimed, lost} end
    end
end
if active > lost then return {{}, lost} end
if retry then
    -- After each failed quarantine allow one fresh batch, even for batch size one.
    if redis.call('HDEL', KEYS[2], 'prefer_fresh') == 1 then
        local next_batch = fresh()
        if #next_batch > 0 then return {next_batch, lost} end
    end
    local claimed = claim(ARGV[6])
    if #claimed > 0 then return {claimed, lost} end
end
local next_batch = fresh()
return {next_batch, lost}
"""
# Transfer only IDs still owned by this batch. Redis 7 also clears a missing
# entry on XCLAIM JUSTID; a failed claim without proof of ownership is not a loss.
_TRANSFER = """
local moved = {}
local missing = 0
for i = 4, #ARGV do
    local id = ARGV[i]
    local pending = redis.call('XPENDING', KEYS[1], ARGV[1], id, id, 1)
    if pending[1] and pending[1][2] == ARGV[2] then
        if #redis.call('XCLAIM', KEYS[1], ARGV[1], ARGV[3], 0, id, 'JUSTID') == 1 then
            moved[#moved+1] = id
        else
            missing = missing + 1
        end
    end
end
if missing > 0 then
    redis.call('HINCRBY', KEYS[2], 'removed', missing)
    redis.call('HSET', KEYS[2], 'gap', 1)
end
return moved
"""
_ACK = """
local count = 0
for i = 3, #ARGV do
    local id = ARGV[i]
    local pending = redis.call('XPENDING', KEYS[1], ARGV[1], id, id, 1)
    if pending[1] and pending[1][2] == ARGV[2] then
        redis.call('XACK', KEYS[1], ARGV[1], id)
        count = count + 1
        if redis.call('XDEL', KEYS[1], id) == 0 then
            redis.call('HSET', KEYS[2], 'gap', 1)
        end
        redis.call('HINCRBY', KEYS[2], 'removed', 1)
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
    if consumer in (HELD_CONSUMER, _QUARANTINE_RETRY):
        raise ValueError("Reserved usage projection consumer")
    stream, metadata = _usage_keys(enterprise_id)
    messages, missing = await redis.execute_command(
        "EVAL", _TAKE, 2, stream, metadata, _GROUP, consumer, batch_size,
        claim_idle_ms, HELD_CONSUMER, _QUARANTINE_RETRY,
        **{NEVER_DECODE: True},
    )
    if missing:
        _LOG.warning("usage_projection_missing_pending count=%d", missing)
    if not messages:
        return 0

    now = datetime.now(UTC)
    previous_year = now.year - 1
    last_day = monthrange(previous_year, now.month)[1]
    cutoff = now.replace(year=previous_year, day=min(now.day, last_day))
    held = []
    invalid = {}
    committed = []
    async with sessions.begin() as session:
        for raw_id, fields in messages:
            stream_id = raw_id.decode("ascii")
            try:
                if (
                    len(fields) != 2
                    or fields[0] != b"event"
                    or len(fields[1]) > 8192
                ):
                    raise ValueError
                event, event_id = UsageEvent.from_wire(fields[1], stream_id)
                if event.enterprise_id != enterprise_id:
                    invalid[stream_id] = "scope_mismatch"
                    continue
                if "\0" in event.model_id:
                    raise ValueError
            except UnsupportedUsageVersion:
                invalid[stream_id] = "unsupported_version"
                continue
            except (TypeError, ValueError, OverflowError, RecursionError):
                invalid[stream_id] = "invalid_payload"
                continue
            if event.started_at < cutoff:
                held.append(stream_id)
                continue
            await UsageRepository.apply_delivery(session, event, event_id=event_id, stream_id=stream_id)
            committed.append(stream_id)
    if held:
        moved = await redis.eval(_TRANSFER, 2, stream, metadata, _GROUP, consumer, HELD_CONSUMER, *held)
        for stream_id in moved:
            _LOG.warning("usage_projection_outside_retention stream=%s id=%s", stream, stream_id)
    acknowledged = 0
    if committed:
        acknowledged = await redis.eval(_ACK, 2, stream, metadata, _GROUP, consumer, *committed)
    if invalid:
        try:
            async with redis.pipeline(transaction=True) as quarantine:
                for stream_id, reason in invalid.items():
                    quarantine.hsetnx(stream + ":dead-letter", stream_id, reason)
                quarantine.hset(metadata, "gap", 1)
                await quarantine.execute()
        except RedisError:
            async with redis.pipeline(transaction=True) as retry:
                retry.eval(_TRANSFER, 2, stream, metadata, _GROUP, consumer, _QUARANTINE_RETRY, *invalid)
                retry.hset(metadata, "prefer_fresh", 1)
                await retry.execute()
            _LOG.warning("usage_projection_dead_letter_failed stream=%s count=%d", stream, len(invalid))
            raise
        for stream_id, reason in invalid.items():
            _LOG.warning(
                "usage_projection_invalid_event stream=%s id=%s reason=%s", stream, stream_id, reason
            )
        acknowledged += await redis.eval(_ACK, 2, stream, metadata, _GROUP, consumer, *invalid)
    return acknowledged


async def _run_worker(
    redis: Redis,
    sessions: async_sessionmaker[AsyncSession],
    enterprise_id: str,
    stop: asyncio.Event,
    heartbeat: Path | None,
) -> None:
    if heartbeat:
        heartbeat.unlink(missing_ok=True)
    retry = 1
    while not stop.is_set():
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
            if heartbeat:
                heartbeat.touch()
            delay = 0 if acknowledged else 1
            retry = 1
        if delay:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass


async def _main(heartbeat: Path | None, healthcheck: Path | None) -> None:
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
            if healthcheck:
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT call_id FROM usage_calls LIMIT 0"))
                    await conn.execute(text("SELECT event_id FROM usage_projection_receipts LIMIT 0"))
                metrics = await usage_queue_status(redis, settings.dingtalk_corp_id)
                last_poll = healthcheck.stat().st_mtime
                age = time.time() - last_poll
                print(json.dumps({**metrics, "heartbeat_age_s": round(age, 2)}))
                if not 0 <= age <= 20:
                    raise SystemExit(1)
                return
            await _run_worker(
                redis, async_sessionmaker(engine), settings.dingtalk_corp_id, stop, heartbeat
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    mode = options.add_mutually_exclusive_group()
    mode.add_argument("--heartbeat", type=Path)
    mode.add_argument("--healthcheck", type=Path)
    args = options.parse_args()
    if args.healthcheck:
        try:
            asyncio.run(_main(None, args.healthcheck))
        except (OSError, RedisError, SQLAlchemyError, ValueError, PostgresError):
            raise SystemExit("usage_projection_health_unavailable") from None
    else:
        asyncio.run(_main(args.heartbeat, None))
