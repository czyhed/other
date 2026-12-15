"""Run one enterprise's platform audit projection with python -m ajazz_workbench.audit_projection."""

import argparse
import asyncio
import logging
from contextlib import suppress
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ajazz_workbench.audit import AuditDelivery, AuditSettings, durable_pipeline, stream
from ajazz_workbench.config import get_settings
from ajazz_workbench.models.audit import AuditLog, AuditOutbox, AuditReceipt

GROUP = "platform-audit-v1"
BATCH = 100
LOG = logging.getLogger(__name__)
# Quarantine a still-present invalid delivery without copying its payload.
_QUARANTINE = """
if #redis.call('XRANGE',KEYS[1],ARGV[1],ARGV[1]) == 0 then return 0 end
if not redis.acl_check_cmd('XACK',KEYS[1],ARGV[2],ARGV[1]) or
   not redis.acl_check_cmd('XDEL',KEYS[1],ARGV[1]) then return redis.error_reply('audit quarantine unavailable') end
redis.call('XADD',KEYS[2],'*','source_id',ARGV[1],'reason','invalid_event')
redis.call('XACK',KEYS[1],ARGV[2],ARGV[1]); redis.call('XDEL',KEYS[1],ARGV[1]); return 1
"""


# XAUTOCLAIM removes deleted IDs from the pending list. Record them in the
# same Redis operation: a lost reply must not lose or double-count the gap.
_RECLAIM = """
if redis.call('XPENDING', KEYS[1], ARGV[1])[1] == 0 then return {'0-0', {}} end
local kind = redis.call('TYPE', KEYS[2]).ok
if (kind ~= 'none' and kind ~= 'stream') or
   not redis.acl_check_cmd('XADD', KEYS[2], '*', 'source_id', '0-0', 'reason', 'deleted_pending') then
    return redis.error_reply('audit gap recording unavailable')
end
local claim = redis.call('XAUTOCLAIM', KEYS[1], ARGV[1], ARGV[2], ARGV[3], ARGV[4], 'COUNT', ARGV[5])
for _, id in ipairs(claim[3]) do
    redis.call('XADD', KEYS[2], '*', 'source_id', id, 'reason', 'deleted_pending')
end
return {claim[1], claim[2]}
"""

# Keep the event-to-delivery mapping until the outbox transaction has committed
# and the delivery has been projected. The HSET on *every* retry places a write
# after the original XADD on the connection whose offset WAITAOF confirms.
_STAGE_OUTBOX = """
local delivery = redis.call('HGET', KEYS[2], ARGV[1])
if not redis.acl_check_cmd('HSET', KEYS[2], ARGV[1], 'id') then
    return redis.error_reply('audit staging unavailable')
end
if not delivery or #redis.call('XRANGE', KEYS[1], delivery, delivery) == 0 then
    delivery = redis.call('XADD', KEYS[1], '*', 'event', ARGV[2])
end
redis.call('HSET', KEYS[2], ARGV[1], delivery)
"""


class IncompleteBatch(RedisError):
    """A retryable stage failed; preserve scan progress for the next poll."""

    def __init__(self, cursor):
        super().__init__("audit batch incomplete")
        self.cursor = cursor


async def _stage_outbox(redis, sessions, enterprise, key):
    async with sessions.begin() as db:
        rows = (
            await db.scalars(
                select(AuditOutbox)
                .where(AuditOutbox.enterprise_id == enterprise)
                .order_by(AuditOutbox.event_id)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if rows:
            async with durable_pipeline(redis) as pipe:
                for row in rows:
                    pipe.eval(
                        _STAGE_OUTBOX, 2, key, key + ":outbox", str(row.event_id), row.payload
                    )
            for row in rows:
                await db.delete(row)


def readiness_key(enterprise):
    return stream(enterprise) + ":ready"


async def project_batch(redis, sessions, enterprise, consumer, idle_ms=30000, cursor="0-0"):
    key = stream(enterprise)
    ready = readiness_key(enterprise)
    try:
        result = await _project(redis, sessions, enterprise, key, consumer, idle_ms, cursor)
        # Fresh successes cannot renew the lease over an earlier uncommitted write.
        if (await redis.xpending(key, GROUP))["pending"]:
            await redis.delete(ready)
        else:
            await redis.set(ready, 1, ex=15)
        return result
    except (RedisError, SQLAlchemyError):
        # If Redis itself is down, the last good lease still has a bounded lifetime.
        with suppress(RedisError):
            await redis.delete(ready)
        raise


async def _project(redis, sessions, enterprise, key, consumer, idle_ms, cursor):
    retry_error = None
    try:
        await _stage_outbox(redis, sessions, enterprise, key)
    except RedisError as exc:
        LOG.error("platform_audit_outbox_write_failed")
        retry_error = exc
    except SQLAlchemyError as exc:
        retry_error = exc
    try:
        await redis.xgroup_create(key, GROUP, id="0", mkstream=True)
    except ResponseError as exc:
        if not str(exc).startswith("BUSYGROUP"):
            raise
    try:
        cursor, claimed = await redis.eval(
            _RECLAIM, 2, key, key + ":dead", GROUP, consumer, idle_ms, cursor, BATCH
        )
    except RedisError as exc:
        retry_error, claimed = exc, []
    deliveries = [(delivery, dict(zip(fields[::2], fields[1::2]))) for delivery, fields in claimed]
    # A full pending batch can consist entirely of unconfirmed outbox entries.
    new = await redis.xreadgroup(GROUP, consumer, {key: ">"}, count=BATCH)
    if new:
        deliveries.extend(new[0][1])
    accepted = []
    for delivery, fields in deliveries:
        try:
            if fields.keys() != {b"event"} or len(fields[b"event"]) > 8192:
                raise ValueError
            record = AuditDelivery.validate_json(fields[b"event"], strict=True)
            if record.enterprise_id != enterprise:
                raise ValueError
        except ValueError:
            try:
                await redis.eval(_QUARANTINE, 2, key, key + ":dead", delivery, GROUP)
            except RedisError as exc:
                retry_error = exc
                continue
            LOG.warning("platform_audit_invalid_event source_id=%s", delivery.decode("ascii"))
        else:
            accepted.append((delivery, record))
    if accepted:
        async with sessions.begin() as db:
            # Another worker may still be staging some of these deliveries.
            outstanding = set(
                await db.scalars(
                    select(AuditOutbox.event_id).where(
                        AuditOutbox.enterprise_id == enterprise,
                        AuditOutbox.event_id.in_([record.event_id for _, record in accepted]),
                    )
                )
            )
            accepted = [
                (delivery, record)
                for delivery, record in accepted
                if record.event_id not in outstanding
            ]
            for _, record in accepted:
                receipt = insert(AuditReceipt).values(
                    enterprise_id=enterprise, event_id=record.event_id
                )
                if await db.scalar(
                    receipt.on_conflict_do_nothing().returning(AuditReceipt.event_id)
                ):
                    db.add(AuditLog(**record.columns()))
    if accepted:
        ids = [delivery for delivery, _ in accepted]
        async with redis.pipeline(transaction=True) as pipe:
            pipe.xack(key, GROUP, *ids).xdel(key, *ids)
            pipe.hdel(key + ":outbox", *(str(record.event_id) for _, record in accepted))
            await pipe.execute()
    if retry_error is not None:
        raise IncompleteBatch(cursor) from retry_error
    return len(deliveries), cursor


async def polls(redis, sessions, enterprise, consumer, idle_ms=30000):
    """Carry the reclaim cursor between polls, including partially successful batches."""
    cursor = "0-0"
    while True:
        try:
            count, cursor = await project_batch(
                redis, sessions, enterprise, consumer, idle_ms, cursor
            )
        except (RedisError, SQLAlchemyError) as exc:
            if isinstance(exc, IncompleteBatch):
                cursor = exc.cursor
            LOG.error("platform_audit_projection_unavailable")
            count = None
        yield count


async def run(once):
    if not AuditSettings().audit_enabled:
        return
    cfg = get_settings()
    enterprise = cfg.dingtalk_corp_id
    if not enterprise.strip():
        raise SystemExit("audit projection requires a configured enterprise")
    engine = create_async_engine(cfg.database_url)
    consumer = uuid4().hex
    try:
        async with Redis.from_url(cfg.redis_url) as redis:
            async for count in polls(redis, async_sessionmaker(engine), enterprise, consumer):
                if once:
                    if count is None:
                        raise SystemExit(1)
                    return
                if not count:
                    await asyncio.sleep(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    asyncio.run(run(parser.parse_args().once))
