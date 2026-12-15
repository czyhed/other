import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench.contracts.usage import UsageEvent

_LOG = logging.getLogger(__name__)
_PROCESS_NONCE = uuid4().hex
_unpersisted_gaps: set[str] = set()
_APPEND = """
if redis.call('XLEN', KEYS[1]) >= 10000 then
    redis.call('HSET', KEYS[2], 'gap', 1)
    return false
end
local server = string.match(redis.call('INFO', 'server'), 'run_id:([^%c]+)')
local old_server = redis.call('HGET', KEYS[2], 'redis_run')
if ARGV[3] == '1' or (old_server and old_server ~= server) then
    redis.call('HSET', KEYS[2], 'gap', 1)
end
local id = redis.call('XADD', KEYS[1], '*', 'event', ARGV[1])
if redis.call('HGET', KEYS[2], 'capture_process') ~= ARGV[2] then
    redis.call('HSET', KEYS[2], 'first_id', id, 'capture_process', ARGV[2])
end
redis.call('HSET', KEYS[2], 'last_id', id, 'redis_run', server)
redis.call('HINCRBY', KEYS[2], 'published', 1)
return id
"""


def _usage_keys(enterprise_id: str) -> tuple[str, str]:
    digest = sha256(enterprise_id.encode()).hexdigest()
    prefix = f"usage-reports:v1:{{{digest}}}"
    return f"{prefix}:events", f"{prefix}:coverage"


def _capture_process() -> str:
    return f"{_PROCESS_NONCE}:{os.getpid()}"


@dataclass(frozen=True)
class UsageCoverage:
    collecting_since: datetime | None = None
    projected_through: datetime | None = None
    has_gaps: bool = True
    pending_events: int | None = None
    oldest_pending_ms: int | None = None
    known_loss: bool | None = None


def _as_text(value: str | bytes | None) -> str | None:
    return value.decode() if isinstance(value, bytes) else value


def _stream_time(entry_id: str | bytes) -> datetime:
    millis, _ = _as_text(entry_id).split("-", 1)
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(millis))


async def read_usage_coverage(redis: Redis, enterprise_id: str) -> UsageCoverage:
    """Read verifiable ingestion coverage from the process that records events."""
    stream, metadata = _usage_keys(enterprise_id)
    try:
        async with asyncio.timeout(0.5), redis.pipeline(transaction=True) as pipeline:
            pipeline.hmget(
                metadata,
                [
                    "first_id",
                    "last_id",
                    "published",
                    "removed",
                    "gap",
                    "capture_process",
                    "redis_run",
                ],
            )
            pipeline.xinfo_stream(stream)
            pipeline.info("server")
            pipeline.time()
            fields, info, server, clock = await pipeline.execute()
        first, last, published, removed, gap, capture_process, redis_run = fields
        if (
            first is None
            or _as_text(capture_process) != _capture_process()
            or _as_text(redis_run) != server["run_id"]
            or last != info["last-generated-id"]
            or int(published) != info["entries-added"]
            or int(published) - int(removed or 0) != info["length"]
        ):
            return UsageCoverage()
        collecting_since = _stream_time(first)
        # The consumer deletes each entry on ACK. Compare stream IDs with the
        # Redis clock from the same transaction, not the reporting host's clock.
        pending = info["length"]
        loss = bool(gap) or metadata in _unpersisted_gaps
        age = None
        if pending:
            first_pending = _stream_time(info["first-entry"][0])
            now = datetime.fromtimestamp(clock[0], UTC) + timedelta(microseconds=clock[1])
            age = max(0, (now - first_pending) // timedelta(milliseconds=1))
        return UsageCoverage(
            collecting_since=collecting_since,
            projected_through=None if loss or pending else _stream_time(last),
            has_gaps=loss or pending > 0,
            pending_events=pending,
            oldest_pending_ms=age,
            known_loss=loss,
        )
    except (RedisError, TimeoutError, TypeError, ValueError, KeyError, OverflowError):
        return UsageCoverage()


class UsageRecorder:
    """Capture report metadata without changing employee inference outcomes."""

    def __init__(self, redis: Redis):
        self._redis = redis

    async def emit(self, event: UsageEvent) -> None:
        stream, metadata = _usage_keys(event.enterprise_id)
        failed_before = metadata in _unpersisted_gaps
        try:
            async with asyncio.timeout(0.25):
                appended = await self._redis.eval(
                    _APPEND,
                    2,
                    stream,
                    metadata,
                    event.model_dump_json(exclude={"price"} if event.price is None else None),
                    _capture_process(),
                    int(failed_before),
                )
        except (RedisError, TimeoutError, ValueError, asyncio.CancelledError) as exc:
            _unpersisted_gaps.add(metadata)
            _LOG.warning("usage_event_write_failed")
            if isinstance(exc, asyncio.CancelledError):
                raise
        else:
            if not appended:
                _LOG.warning("usage_event_write_failed reason=backlog_full")
            if failed_before:
                _unpersisted_gaps.discard(metadata)
