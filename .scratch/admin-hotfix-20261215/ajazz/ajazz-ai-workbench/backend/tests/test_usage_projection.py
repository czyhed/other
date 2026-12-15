import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from hashlib import sha256
from uuid import uuid4

import pytest
from ajazz_admin.contracts.usage import UsageCallsFilter
from ajazz_admin.services.usage import UsageService
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.repositories.usage import UsageRepository
from ajazz_workbench.services.usage_events import UsageRecorder, read_usage_coverage
from ajazz_workbench.usage_projection import expire_reports, project_batch
from pydantic import ValidationError
from redis.asyncio import Connection, ConnectionPool, Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
async def pipeline():
    redis_url = os.environ.get("AUTH_TEST_REDIS_URL")
    database_url = os.environ.get("ROSTER_TEST_DATABASE_URL")
    if not redis_url or not database_url:
        pytest.skip("Requires the isolated Redis and migrated PostgreSQL test fixtures")
    enterprise = f"projection-{uuid4()}"
    prefix = f"usage-reports:v1:{{{sha256(enterprise.encode()).hexdigest()}}}"
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine)
    async with Redis.from_url(redis_url, decode_responses=True) as redis:
        try:
            yield redis, sessions, enterprise, f"{prefix}:events"
        finally:
            await redis.delete(f"{prefix}:events", f"{prefix}:coverage")
            async with sessions.begin() as session:
                await session.execute(
                    delete(UsageCall).where(UsageCall.enterprise_id == enterprise)
                )
            await engine.dispose()


def receipt(enterprise: str, **updates) -> UsageEvent:
    return UsageEvent.model_validate(
        {
            "enterprise_id": enterprise,
            "call_id": uuid4(),
            "employee_id": uuid4(),
            "department_id": uuid4(),
            "started_at": datetime.now(UTC),
            "model_id": "synthetic/model",
            "dispatched": True,
            "status": "completed",
            "usage_status": "confirmed",
            "input_tokens": 5,
            "output_tokens": 3,
            "total_tokens": 8,
        }
        | updates
    )


async def test_calls_total_and_page_share_a_snapshot_during_projection(pipeline):
    redis, sessions, enterprise, _ = pipeline
    recorder = UsageRecorder(redis)
    earlier = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(minutes=2))
    later = receipt(enterprise, started_at=earlier.started_at + timedelta(minutes=1))
    await recorder.emit(earlier)
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    await recorder.emit(later)

    def project_after_first_read(connection, *_):
        # Commit on a separate connection after PostgreSQL has taken the reader's snapshot.
        connection.connection.dbapi_connection.run_async(
            lambda _: project_batch(redis, sessions, enterprise, consumer="worker")
        )

    async with sessions() as session:
        ledger = UsageService(session, partial(read_usage_coverage, redis))
        reader = (await session.connection()).sync_connection
        event.listen(reader, "after_cursor_execute", project_after_first_read, once=True)
        filters = UsageCallsFilter(page_size=1)
        page = await ledger.calls(enterprise, filters)
        assert (page.total, [row.call_id for row in page.items]) == (1, [earlier.call_id])

        refreshed = await ledger.calls(enterprise, filters)
        assert (refreshed.total, [row.call_id for row in refreshed.items]) == (2, [later.call_id])


async def test_empty_calls_page_keeps_the_matching_total(pipeline):
    redis, sessions, enterprise, _ = pipeline
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    async with sessions() as session:
        ledger = UsageService(session, partial(read_usage_coverage, redis))
        past_end = await ledger.calls(enterprise, UsageCallsFilter(page=2, page_size=1))
        assert (past_end.items, past_end.total) == ([], 1)
        no_matches = await ledger.calls(enterprise, UsageCallsFilter(status="failed"))
        assert (no_matches.items, no_matches.total) == ([], 0)


async def test_worker_reclaims_unacked_after_commit(pipeline):
    redis, sessions, enterprise, stream = pipeline
    call = receipt(enterprise, price={
        "version": "fixture-v1", "input_usd_per_million": "0.00000001", "output_usd_per_million": "0",
    })
    await UsageRecorder(redis).emit(call)

    # Lose the worker's Redis connection just after PostgreSQL commits.
    class DisconnectedRedis(Redis):
        disconnected = False

        async def execute_command(self, *args, **kwargs):
            if self.disconnected:
                raise RedisConnectionError("simulated crash before acknowledgement")
            return await super().execute_command(*args, **kwargs)

    async with DisconnectedRedis.from_url(
        os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True
    ) as old_worker:

        def disconnect(_session):
            old_worker.disconnected = True

        event.listen(sessions.class_.sync_session_class, "after_commit", disconnect)
        try:
            with pytest.raises(RedisConnectionError):
                await project_batch(old_worker, sessions, enterprise, consumer="old-worker")
        finally:
            event.remove(sessions.class_.sync_session_class, "after_commit", disconnect)

    async with sessions() as session:
        rows = (
            await session.scalars(select(UsageCall).where(UsageCall.enterprise_id == enterprise))
        ).all()
        assert [row.total_tokens for row in rows] == [8]
    assert (await redis.xpending(stream, "projection"))["pending"] == 1
    assert (
        await project_batch(redis, sessions, enterprise, consumer="new-worker", claim_idle_ms=0)
        == 1
    )
    async with sessions() as session:
        rows = (
            await session.scalars(select(UsageCall).where(UsageCall.enterprise_id == enterprise))
        ).all()
        assert [(row.total_tokens, row.cost_usd, row.price_version) for row in rows] == [
            (8, Decimal("0.00000000000005"), "fixture-v1")
        ]
    assert (await redis.xpending(stream, "projection"))["pending"] == 0


async def test_worker_catches_up_after_offline_without_claiming_zero(pipeline):
    redis, sessions, enterprise, stream = pipeline
    uncollected = await read_usage_coverage(redis, enterprise)
    assert uncollected.collecting_since is None
    assert uncollected.projected_through is None
    assert uncollected.has_gaps

    recorder = UsageRecorder(redis)
    await recorder.emit(receipt(enterprise))
    await recorder.emit(receipt(enterprise))
    backlog = await read_usage_coverage(redis, enterprise)
    assert backlog.collecting_since is not None
    assert backlog.projected_through is None
    assert backlog.has_gaps
    assert await redis.xlen(stream) == 2

    assert await project_batch(redis, sessions, enterprise, consumer="worker", batch_size=1) == 1
    assert await redis.xlen(stream) == 1
    assert (await read_usage_coverage(redis, enterprise)).projected_through is None
    assert await project_batch(redis, sessions, enterprise, consumer="restart") == 1
    coverage = await read_usage_coverage(redis, enterprise)
    assert coverage.collecting_since == backlog.collecting_since
    assert coverage.collecting_since <= coverage.projected_through <= datetime.now(UTC)
    assert not coverage.has_gaps
    assert await redis.xlen(stream) == 0

    other = await read_usage_coverage(redis, f"{enterprise}-other")
    assert other.projected_through is None and other.has_gaps


async def test_worker_isolates_malformed_or_wrong_enterprise_messages(pipeline, caplog):
    redis, sessions, enterprise, stream = pipeline
    call = receipt(enterprise)
    wrong_scope = receipt(f"{enterprise}-other")
    await redis.xadd(stream, {"event": "not-json-sensitive-fixture"})
    await redis.xadd(stream, {"event": wrong_scope.model_dump_json()})
    await UsageRecorder(redis).emit(call)

    try:
        acknowledged = await project_batch(redis, sessions, enterprise, consumer="worker")
    except ValidationError:
        acknowledged = 0
    assert acknowledged == 3
    assert (await redis.xpending(stream, "projection"))["pending"] == 0
    coverage = await read_usage_coverage(redis, enterprise)
    assert coverage.projected_through is None and coverage.has_gaps
    assert "usage_projection_invalid_event" in caplog.text
    assert "not-json-sensitive-fixture" not in caplog.text
    try:
        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(UsageCall).where(
                        UsageCall.call_id.in_([call.call_id, wrong_scope.call_id])
                    )
                )
            ).all()
            assert [row.call_id for row in rows] == [call.call_id]
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(UsageCall).where(UsageCall.call_id == wrong_scope.call_id))


async def test_expiry_is_bounded_and_keeps_cutoff_and_other_ledgers(pipeline):
    redis, sessions, enterprise, stream = pipeline
    cutoff = datetime.now(UTC) - timedelta(days=30)
    old = receipt(enterprise, started_at=cutoff - timedelta(microseconds=1))
    older = receipt(enterprise, started_at=cutoff - timedelta(days=1))
    exact = receipt(enterprise, started_at=cutoff)
    other = receipt(f"{enterprise}-other", started_at=older.started_at)
    ids = [item.call_id for item in (old, older, exact, other)]
    quota = f"gateway:{enterprise}:synthetic-protected-ledger"
    try:
        async with sessions.begin() as session:
            for item in (old, older, exact, other):
                await UsageRepository.apply(session, item)
        await redis.set(quota, "42")
        await UsageRecorder(redis).emit(receipt(enterprise))

        assert await expire_reports(sessions, cutoff, enterprise_id=enterprise, batch_size=1) == 1
        async with sessions() as session:
            remaining = set(
                await session.scalars(select(UsageCall.call_id).where(UsageCall.call_id.in_(ids)))
            )
        assert remaining == {old.call_id, exact.call_id, other.call_id}
        assert await expire_reports(sessions, cutoff, enterprise_id=enterprise) == 1
        assert await expire_reports(sessions, cutoff, enterprise_id=enterprise) == 0
        assert await redis.get(quota) == "42"
        assert await redis.xlen(stream) == 1
    finally:
        await redis.delete(quota)
        async with sessions.begin() as session:
            await session.execute(delete(UsageCall).where(UsageCall.call_id.in_(ids)))


async def test_failed_redis_append_alarms_without_breaking_employee_reply(pipeline, caplog):
    redis, sessions, enterprise, stream = pipeline
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    assert not (await read_usage_coverage(redis, enterprise)).has_gaps

    class UnreachableConnection(Connection):
        async def connect(self):
            raise RedisConnectionError("unsafe-synthetic-detail")

    pool = ConnectionPool(connection_class=UnreachableConnection)
    async with Redis.from_pool(pool) as offline:
        unavailable = await read_usage_coverage(offline, enterprise)
        assert unavailable.has_gaps and unavailable.projected_through is None
        try:
            await UsageRecorder(offline).emit(receipt(enterprise))
            replied = True
        except RedisConnectionError:
            replied = False
        assert replied

    assert "usage_event_write_failed" in caplog.text
    assert "unsafe-synthetic-detail" not in caplog.text
    assert await redis.xlen(stream) == 0
    coverage = await read_usage_coverage(redis, enterprise)
    assert coverage.has_gaps and coverage.projected_through is None
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    assert (await read_usage_coverage(redis, enterprise)).has_gaps


async def test_fresh_api_process_cannot_attest_previous_capture(pipeline):
    redis, sessions, enterprise, _ = pipeline
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    assert not (await read_usage_coverage(redis, enterprise)).has_gaps

    program = """
import asyncio, os, sys
from redis.asyncio import Redis
from ajazz_workbench.services.usage_events import read_usage_coverage

async def main():
    async with Redis.from_url(os.environ['AUTH_TEST_REDIS_URL'], decode_responses=True) as redis:
        coverage = await read_usage_coverage(redis, sys.argv[1])
        print(coverage.has_gaps, coverage.projected_through is None)

asyncio.run(main())
"""
    restarted = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        program,
        enterprise,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(restarted.communicate(), timeout=5)
    assert restarted.returncode == 0, stderr.decode()
    assert stdout.decode().strip() == "True True"


async def test_restart_waits_for_prior_pending_batch_before_claiming_fresh_work(pipeline):
    redis, sessions, enterprise, stream = pipeline
    recorder = UsageRecorder(redis)
    await recorder.emit(receipt(enterprise))
    await redis.xgroup_create(stream, "projection", id="0-0")
    await redis.xreadgroup("projection", "old-worker", {stream: ">"}, count=1)
    await recorder.emit(receipt(enterprise))

    assert await project_batch(redis, sessions, enterprise, consumer="restart") == 0
    assert (await redis.xpending(stream, "projection"))["pending"] == 1
    assert await redis.xlen(stream) == 2
    assert (
        await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0) == 1
    )
    assert await project_batch(redis, sessions, enterprise, consumer="restart") == 1


async def test_worker_does_not_resurrect_an_expired_call(pipeline):
    redis, sessions, enterprise, _ = pipeline
    old = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(days=31))
    await UsageRecorder(redis).emit(old)
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    async with sessions() as session:
        assert await session.get(UsageCall, (enterprise, old.call_id)) is None


async def test_worker_detects_a_missing_pending_entry(pipeline, caplog):
    redis, sessions, enterprise, stream = pipeline
    recorder = UsageRecorder(redis)
    await recorder.emit(receipt(enterprise))
    await redis.xgroup_create(stream, "projection", id="0-0")
    [(_, [(lost, _)])] = await redis.xreadgroup("projection", "dead", {stream: ">"}, count=1)
    await redis.xdel(stream, lost)  # Simulated out-of-band stream damage on this test key only.
    await recorder.emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker", claim_idle_ms=0) == 1
    coverage = await read_usage_coverage(redis, enterprise)
    assert coverage.has_gaps and coverage.projected_through is None
    assert "usage_projection_missing_pending" in caplog.text


async def test_module_worker_stops_and_catches_up_after_restart(pipeline):
    redis, sessions, enterprise, stream = pipeline
    env = os.environ | {
        "DATABASE_URL": os.environ["ROSTER_TEST_DATABASE_URL"],
        "REDIS_URL": os.environ["AUTH_TEST_REDIS_URL"],
        "DINGTALK_CORP_ID": enterprise,
    }
    recorder = UsageRecorder(redis)

    async def run_worker_until_projected(call):
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "ajazz_workbench.usage_projection",
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(5):
                while worker.returncode is None:
                    if (await read_usage_coverage(redis, enterprise)).projected_through is not None:
                        break
                    await asyncio.sleep(0.02)
        finally:
            if worker.returncode is None:
                worker.terminate()
            try:
                _, stderr = await asyncio.wait_for(worker.communicate(), timeout=5)
            except TimeoutError:
                worker.kill()
                await worker.wait()
                raise
        assert worker.returncode == 0, stderr.decode()
        async with sessions() as session:
            row = await session.get(UsageCall, (enterprise, call.call_id))
            assert row is not None and row.total_tokens == 8

    first = receipt(enterprise)
    await recorder.emit(first)
    await run_worker_until_projected(first)

    offline = receipt(enterprise)
    await recorder.emit(offline)
    assert await redis.xlen(stream) == 1
    assert (await read_usage_coverage(redis, enterprise)).projected_through is None
    await run_worker_until_projected(offline)


async def test_full_stream_keeps_queued_events_and_alarms(pipeline, caplog):
    redis, _, enterprise, stream = pipeline
    recorder = UsageRecorder(redis)
    for _ in range(10_000):
        await recorder.emit(receipt(enterprise))

    backlog = await read_usage_coverage(redis, enterprise)
    assert backlog.known_loss is False and backlog.pending_events == 10_000
    oldest = await redis.xrange(stream, count=1)
    await recorder.emit(receipt(enterprise))
    assert await redis.xlen(stream) == 10_000
    assert await redis.xrange(stream, count=1) == oldest
    assert "usage_event_write_failed reason=backlog_full" in caplog.text
    coverage = await read_usage_coverage(redis, enterprise)
    assert coverage.known_loss is True and coverage.pending_events == 10_000
    assert coverage.has_gaps and coverage.projected_through is None
