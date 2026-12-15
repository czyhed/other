import asyncio
import json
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
from ajazz_workbench import usage_projection
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall, UsageProjectionReceipt
from ajazz_workbench.repositories.usage import UsageRepository
from ajazz_workbench.services.usage_events import UsageRecorder, read_usage_coverage
from ajazz_workbench.usage_projection import project_batch
from pydantic import ValidationError
from redis.asyncio import Connection, ConnectionPool, Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from sqlalchemy import delete, event, select, text
from sqlalchemy.exc import DBAPIError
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
            await redis.delete(f"{prefix}:events", f"{prefix}:coverage", f"{prefix}:events:dead-letter")
            async with sessions.begin() as session:
                await session.execute(
                    delete(UsageProjectionReceipt).where(UsageProjectionReceipt.enterprise_id == enterprise)
                )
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


@pytest.mark.parametrize("stalled", [False, True])
async def test_worker_health_reports_queue_age_without_reading_payload_to_logs(pipeline, tmp_path, stalled):
    redis, _, enterprise, stream = pipeline
    heartbeat = tmp_path / "heartbeat"
    heartbeat.touch()
    if stalled:
        os.utime(heartbeat, (1, 1))
    await redis.xadd(stream, {"event": "private-canary"}, id="1000-0")
    await redis.xgroup_create(stream, "projection", id="0")
    await redis.xreadgroup("projection", "outside-retention", {stream: ">"}, count=1)
    await redis.xadd(stream, {"event": "active-canary"})
    probe = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "ajazz_workbench.usage_projection", "--healthcheck", str(heartbeat),
        env=os.environ | {"DINGTALK_CORP_ID": enterprise, "REDIS_URL": os.environ["AUTH_TEST_REDIS_URL"],
                          "DATABASE_URL": os.environ["ROSTER_TEST_DATABASE_URL"]},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(probe.communicate(), timeout=8)
    assert probe.returncode == int(stalled), err
    metrics = json.loads(out)
    assert metrics["queued"] == 2 and metrics["oldest_ms"] > 60_000
    assert metrics.get("held") == 1 and metrics.get("active") == 1
    assert metrics.get("active_limit") == 10_000 and metrics.get("available_capacity") == 9_999
    assert b"private-canary" not in out + err and b"active-canary" not in out + err
    assert await redis.xlen(stream) == 2


async def test_linked_call_keeps_measured_queue_wait_and_ignores_unrelated_receipt(pipeline):
    redis, sessions, enterprise, stream = pipeline
    terminal = receipt(enterprise, schema_version=2, request_id=uuid4(), queue_wait_ms=17)
    start = terminal.model_dump(mode="json") | {
        "event_id": str(uuid4()), "status": "started", "input_tokens": None,
        "output_tokens": None, "total_tokens": None, "usage_status": "unknown", "queue_wait_ms": None,
    }
    await redis.xadd(stream, {"event": json.dumps(start)})
    await UsageRecorder(redis).emit(terminal)
    await UsageRecorder(redis).emit(terminal.model_copy(update={
        "event_id": uuid4(), "request_id": uuid4(), "input_tokens": 6, "total_tokens": 9,
    }))
    await project_batch(redis, sessions, enterprise, consumer="fixture")
    async with sessions() as db:
        row = await db.get(UsageCall, (enterprise, terminal.call_id))
        assert (row.request_id, row.queue_wait_ms, row.total_tokens) == (terminal.request_id, 17, 8)


async def test_republished_identity_only_applies_its_first_snapshot(pipeline):
    redis, sessions, enterprise, stream = pipeline
    call = receipt(enterprise)
    recorder = UsageRecorder(redis)
    await recorder.emit(call)
    await recorder.emit(call)
    entries = await redis.xrange(stream)
    assert entries[0][0] != entries[1][0]
    wire = json.loads(entries[0][1]["event"])
    assert wire["event_id"] == json.loads(entries[1][1]["event"])["event_id"]
    # A redelivery with inconsistent counters must not change the committed receipt.
    await redis.xadd(stream, {"event": json.dumps(wire | {"input_tokens": 6, "total_tokens": 9})})
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 3
    async with sessions() as session:
        row = await session.get(UsageCall, (enterprise, call.call_id))
        assert (row.usage_status, row.total_tokens) == ("confirmed", 8)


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


async def test_failed_call_insert_rolls_back_receipt_and_retains_delivery(pipeline):
    redis, sessions, enterprise, stream = pipeline
    call = receipt(enterprise)
    await UsageRecorder(redis).emit(call)
    [(source, _)] = await redis.xrange(stream)
    engine = create_async_engine(os.environ["ROSTER_TEST_DATABASE_URL"], connect_args={
        "server_settings": {"lock_timeout": "100ms"},
    })
    try:
        async with sessions.begin() as blocker:
            await blocker.execute(text("LOCK TABLE usage_calls IN SHARE MODE"))
            with pytest.raises(DBAPIError) as failure:
                await project_batch(redis, async_sessionmaker(engine), enterprise, consumer="worker")
            assert failure.value.orig.sqlstate == "55P03"
        async with sessions() as session:
            assert await session.get(UsageProjectionReceipt, (enterprise, str(call.event_id))) is None
            assert await session.get(UsageCall, (enterprise, call.call_id)) is None
        [pending] = await redis.xpending_range(stream, "projection", "-", "+", 1)
        assert pending["message_id"] == source and await redis.xlen(stream) == 1
        assert await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0) == 1
        async with sessions() as session:
            row = await session.get(UsageCall, (enterprise, call.call_id))
            assert row.total_tokens == 8
    finally:
        await engine.dispose()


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
    invalid = await redis.xadd(stream, {"event": "not-json-sensitive-fixture"})
    wrong = await redis.xadd(stream, {"event": wrong_scope.model_dump_json()})
    await UsageRecorder(redis).emit(call)

    try:
        acknowledged = await project_batch(redis, sessions, enterprise, consumer="worker")
    except ValidationError:
        acknowledged = 0
    assert acknowledged == 3
    assert await redis.hgetall(stream + ":dead-letter") == {
        invalid: "invalid_payload", wrong: "scope_mismatch",
    }
    assert invalid in caplog.text and stream in caplog.text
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


async def test_unwritable_dead_letter_does_not_block_later_batches(pipeline):
    redis, sessions, enterprise, stream = pipeline
    dead_letters = stream + ":dead-letter"
    bad = await redis.xadd(stream, {"event": "bad"})
    await redis.set(dead_letters, "unwritable-fixture")
    with pytest.raises(ResponseError, match="WRONGTYPE"):
        await project_batch(redis, sessions, enterprise, consumer="worker", batch_size=1)
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(
        redis, sessions, enterprise, consumer="restart", batch_size=1, claim_idle_ms=0
    ) == 1
    assert await redis.xrange(stream) == [(bad, {"event": "bad"})]
    await redis.delete(dead_letters)
    assert await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0) == 1
    assert await redis.hgetall(dead_letters) == {bad: "invalid_payload"}


async def test_quarantine_failure_and_interrupted_ack_keep_source_recoverable(pipeline, caplog):
    redis, sessions, enterprise, stream = pipeline
    source = await redis.xadd(stream, {"event": b"\xffprivate-synthetic"})
    dead_letters = stream + ":dead-letter"
    await redis.set(dead_letters, "unwritable-fixture")
    await UsageRecorder(redis).emit(receipt(enterprise))
    with pytest.raises(ResponseError, match="WRONGTYPE"):
        await project_batch(redis, sessions, enterprise, consumer="worker")
    assert await redis.xlen(stream) == 1
    [pending] = await redis.xpending_range(stream, "projection", "-", "+", 1)
    assert pending["message_id"] == source
    await redis.delete(dead_letters)

    class AckDisconnected(Redis):
        async def eval(self, *args, **kwargs):
            # Interrupt at the Redis ACK after observing quarantine through a separate connection.
            assert await redis.hgetall(dead_letters) == {source: "invalid_payload"}
            assert source in caplog.text and "reason=invalid_payload" in caplog.text
            raise RedisConnectionError("synthetic interruption before ACK")

    async with AckDisconnected.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as disconnected:
        with pytest.raises(RedisConnectionError):
            await project_batch(disconnected, sessions, enterprise, consumer="restart", claim_idle_ms=0)
    assert (await redis.xpending(stream, "projection"))["pending"] == 1
    assert await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0) == 1
    assert await redis.hgetall(dead_letters) == {source: "invalid_payload"}
    assert await redis.xlen(stream) == 0
    assert "private-synthetic" not in caplog.text


@pytest.mark.parametrize(("updates", "reason"), [
    ({"schema_version": 3}, "unsupported_version"),
    ({"schema_version": 2, "request_id": None}, "invalid_payload"),
    ({"schema_version": 2, "request_id": str(uuid4()), "queue_wait_ms": -1}, "invalid_payload"),
    ({"schema_version": 1, "request_id": str(uuid4())}, "invalid_payload"),
    ({"schema_version": True}, "unsupported_version"),
    ({"schema_version": None}, "unsupported_version"),
    ({"event_id": None}, "invalid_payload"),
    ({"event_id": "missing"}, "invalid_payload"),
    ({"schema_version": "missing"}, "invalid_payload"),
])
async def test_unrecognized_wire_is_quarantined(pipeline, updates, reason):
    redis, sessions, enterprise, stream = pipeline
    wire = receipt(enterprise).model_dump(mode="json") | updates
    wire = {key: value for key, value in wire.items() if value != "missing"}
    source = await redis.xadd(stream, {"event": json.dumps(wire)})
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    assert await redis.hgetall(stream + ":dead-letter") == {source: reason}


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


async def test_legacy_call_at_calendar_cutoff_is_reconciled_by_stream_id(pipeline, monkeypatch):
    redis, sessions, enterprise, stream = pipeline

    class LeapDay(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2028, 2, 29, 10, tzinfo=tz)

    monkeypatch.setattr(usage_projection, "datetime", LeapDay)
    wire = {
        "enterprise_id": enterprise,
        "call_id": str(uuid4()), "employee_id": str(uuid4()), "department_id": str(uuid4()),
        "started_at": "2027-02-28T10:00:00Z", "model_id": "legacy/model", "dispatched": True,
        "status": "completed", "usage_status": "confirmed", "duration_ms": None,
        "input_tokens": 5, "output_tokens": 3, "total_tokens": 8,
    }
    source = await redis.xadd(stream, {"event": json.dumps(wire)})
    assert await project_batch(redis, sessions, enterprise, consumer="worker") == 1
    async with sessions() as session:
        row = await session.get(UsageCall, (enterprise, wire["call_id"]))
        assert row is not None
        assert (row.request_id, row.queue_wait_ms) == (None, None)
        assert (row.total_tokens, str(row.department_id), row.price_version) == (8, wire["department_id"], None)
        receipt_row = await session.get(UsageProjectionReceipt, (enterprise, source))
        assert receipt_row.stream_id == source and receipt_row.call_id == row.call_id


async def test_held_older_event_survives_restart_and_allows_fresh_calls(pipeline, caplog):
    redis, sessions, enterprise, stream = pipeline
    old = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(days=370))
    await UsageRecorder(redis).emit(old)
    [(held_id, held_fields)] = await redis.xrange(stream)
    assert await project_batch(redis, sessions, enterprise, consumer="worker", batch_size=1) == 0
    fresh = receipt(enterprise)
    await UsageRecorder(redis).emit(fresh)
    assert await project_batch(redis, sessions, enterprise, consumer="restart", batch_size=1) == 1
    assert await redis.xrange(stream) == [(held_id, held_fields)]
    [pending] = await redis.xpending_range(stream, "projection", "-", "+", 10)
    assert pending["message_id"] == held_id
    assert held_id in caplog.text and "outside_retention" in caplog.text
    async with sessions() as session:
        assert await session.get(UsageCall, (enterprise, old.call_id)) is None
        assert (await session.get(UsageCall, (enterprise, fresh.call_id))).total_tokens == 8


async def test_legacy_held_backlog_preserves_active_capacity_for_concurrent_producers(pipeline):
    redis, sessions, enterprise, stream = pipeline
    old = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(days=370))
    original = {"event": old.to_wire(versioned=False)}
    async with redis.pipeline(transaction=False) as seed:
        for _ in range(10_000):
            seed.xadd(stream, original)
        held_ids = await seed.execute()
    # Recreate a full previous worker backlog without running a new worker.
    await redis.xgroup_create(stream, "projection", id="0")
    await redis.xreadgroup("projection", "outside-retention", {stream: ">"}, count=10_000)
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await project_batch(redis, sessions, enterprise, consumer="worker", batch_size=1) == 1
    fresh = receipt(enterprise).to_wire(versioned=False)
    async with redis.pipeline(transaction=False) as seed:
        for _ in range(9_999):
            seed.xadd(stream, {"event": fresh})
        await seed.execute()

    contenders = [receipt(enterprise), receipt(enterprise)]
    await asyncio.gather(*(UsageRecorder(redis).emit(event) for event in contenders))
    assert await redis.xlen(stream) == 20_000
    assert await redis.xrange(stream, max=held_ids[-1]) == [(entry, original) for entry in held_ids]
    pending = await redis.xpending(stream, "projection")
    assert pending["consumers"] == [{"name": "outside-retention", "pending": 10_000}]
    assert await project_batch(redis, sessions, enterprise, consumer="restart", batch_size=1) == 1
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await redis.xlen(stream) == 20_000

    # Redis retains a pending ID after external stream damage. It cannot buy another slot.
    await redis.xdel(stream, held_ids[0])
    await UsageRecorder(redis).emit(receipt(enterprise))
    assert await redis.xlen(stream) == 19_999


async def test_delayed_ack_preserves_a_hold_placed_after_commit(pipeline, monkeypatch):
    redis, sessions, enterprise, stream = pipeline
    original = {"event": receipt(enterprise).to_wire(versioned=True)}
    source = await redis.xadd(stream, original)

    class AfterRetention(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.now(tz) + timedelta(days=370)

    class DelayedAck(Redis):
        async def eval(self, *args, **kwargs):
            # Resume the first worker after a replacement reclaimed its now-expired entry.
            monkeypatch.setattr(usage_projection, "datetime", AfterRetention)
            assert await project_batch(redis, sessions, enterprise, consumer="replacement", claim_idle_ms=0) == 0
            return await super().eval(*args, **kwargs)

    async with DelayedAck.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as delayed:
        assert await project_batch(delayed, sessions, enterprise, consumer="first") == 0
    assert await redis.xrange(stream) == [(source, original)]
    [pending] = await redis.xpending_range(stream, "projection", "-", "+", 1)
    assert (pending["message_id"], pending["consumer"]) == (source, "outside-retention")


@pytest.mark.parametrize("old_first", [True, False], ids=["old-first", "new-first"])
@pytest.mark.parametrize("random_id", [True, False], ids=["historical-random", "legacy-null"])
async def test_retry_links_only_observed_denial_ids_across_upgrade(pipeline, old_first, random_id):
    from ajazz_admin.repositories.usage import UsageRepository as Reports

    redis, sessions, enterprise, stream = pipeline
    old_id = uuid4() if random_id else None
    canonical = uuid4()
    old = receipt(enterprise, schema_version=2 if random_id else 1, request_id=old_id,
                  status="rejected", dispatched=False, error_category="quota_rejected",
                  usage_status="unknown", input_tokens=None, output_tokens=None, total_tokens=None)
    retry = old.model_copy(update={"schema_version": 2, "request_id": canonical, "event_id": uuid4(),
                                   "started_at": old.started_at + timedelta(seconds=1)})
    first, second = (old, retry) if old_first else (retry, old)
    for item in (first, second, second):  # Also replay an interrupted delivery.
        await redis.xadd(stream, {"event": item.to_wire(versioned=item.schema_version == 2)})
        await project_batch(redis, sessions, enterprise, consumer="upgraded")
    async with sessions() as session:
        calls = (await session.scalars(select(UsageCall).where(UsageCall.enterprise_id == enterprise))).all()
        assert len(calls) == 1 and calls[0].request_id == first.request_id
        # The other scope has a real row with the same base call ID, but saw neither link.
        await UsageRepository.apply(session, old.model_copy(update={
            "enterprise_id": enterprise + "-other", "request_id": uuid4(), "schema_version": 2,
        }))
        for observed in {old_id, canonical} - {None}:
            detail = await Reports.linked_call(session, enterprise, observed)
            assert detail is not None and detail.call_id == old.call_id and detail.request_id == observed
            assert await Reports.linked_call(session, enterprise + "-other", observed) is None
        assert await Reports.linked_call(session, enterprise, uuid4()) is None


async def test_mixed_historical_denials_keep_ambiguous_links_closed(pipeline):
    from ajazz_admin.repositories.usage import UsageRepository as Reports

    redis, sessions, enterprise, stream = pipeline
    reused = uuid4()
    one = receipt(enterprise, schema_version=2, request_id=reused, status="rejected", dispatched=False,
                  error_category="quota_rejected", usage_status="unknown", input_tokens=None,
                  output_tokens=None, total_tokens=None)
    two = one.model_copy(update={"event_id": uuid4(), "model_id": "second-verified-model"})
    first_retry = one.model_copy(update={"event_id": uuid4(), "request_id": uuid4()})
    second_retry = two.model_copy(update={"event_id": uuid4(), "request_id": uuid4()})
    third_model = two.model_copy(update={"event_id": uuid4(), "request_id": uuid4(), "model_id": "third-model"})
    for item in (one, two, first_retry, second_retry, third_model, two):
        await redis.xadd(stream, {"event": item.to_wire(versioned=True)})
    assert await project_batch(redis, sessions, enterprise, consumer="restart") == 6
    async with sessions() as session:
        assert await Reports.linked_call(session, enterprise, reused) is None
        for retry in (first_retry, second_retry, third_model):
            linked = await Reports.linked_call(session, enterprise, retry.request_id)
            assert linked is not None and linked.model_id == retry.model_id
            evidence = await session.get(UsageProjectionReceipt, (enterprise, str(retry.event_id)))
            assert evidence.call_id == linked.call_id
        # A receipt cannot link a new row that reuses the old scoped ledger key.
        await session.execute(delete(UsageCall).where(UsageCall.enterprise_id == enterprise))
        await UsageRepository.apply(session, one.model_copy(update={"started_at": one.started_at + timedelta(seconds=1)}))
        assert await Reports.linked_call(session, enterprise, first_retry.request_id) is None


async def test_reclaimed_losses_restore_only_the_proven_active_capacity(pipeline):
    from ajazz_workbench.services.usage_events import usage_queue_status

    redis, sessions, enterprise, stream = pipeline
    await redis.xgroup_create(stream, "projection", id="0", mkstream=True)
    held = [await redis.xadd(stream, {"event": "held"}) for _ in range(5)]
    await redis.xreadgroup("projection", "outside-retention", {stream: ">"}, count=5)
    for owner in ("interrupted", "also-interrupted", "dead-letter-retry"):
        missing = await redis.xadd(stream, {"event": "lost"})
        await redis.xreadgroup("projection", owner, {stream: ">"}, count=1)
        await redis.xdel(stream, missing)
    # One unexplained deficit is a dangling hold. Never credit it, even between polls.
    await redis.xdel(stream, held[0])
    before = await usage_queue_status(redis, enterprise)
    assert (before["held"], before["available_capacity"]) == (1, 9_997)
    for _ in range(2):
        await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0)
        after = await usage_queue_status(redis, enterprise)
        assert (after["held"], after["active"], after["available_capacity"]) == (4, 0, 10_000)
    assert await redis.xrange(stream) == [(entry, {"event": "held"}) for entry in held[1:]]


async def test_ack_observes_an_active_deletion_without_charging_a_hold(pipeline):
    from ajazz_workbench.services.usage_events import usage_queue_status

    redis, sessions, enterprise, stream = pipeline
    held = await redis.xadd(stream, {"event": "held"})
    await redis.xgroup_create(stream, "projection", id="0")
    await redis.xreadgroup("projection", "outside-retention", {stream: ">"}, count=1)
    active = await redis.xadd(stream, {"event": receipt(enterprise).to_wire(versioned=False)})

    class DisappearsBeforeAck(Redis):
        async def eval(self, *args, **kwargs):
            # The transaction committed, but another writer deleted the active stream item.
            assert await redis.xdel(stream, active) == 1
            return await super().eval(*args, **kwargs)

    async with DisappearsBeforeAck.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as interrupted:
        assert await project_batch(interrupted, sessions, enterprise, consumer="worker") == 1
    assert await project_batch(redis, sessions, enterprise, consumer="restart", claim_idle_ms=0) == 0
    status = await usage_queue_status(redis, enterprise)
    assert (status["held"], status["active"], status["available_capacity"]) == (1, 0, 10_000)
    assert await redis.xrange(stream) == [(held, {"event": "held"})]


async def test_active_loss_during_retention_handoff_does_not_hide_an_intact_hold(pipeline):
    from ajazz_workbench.services.usage_events import usage_queue_status

    redis, sessions, enterprise, stream = pipeline
    held = await redis.xadd(stream, {"event": "held"})
    await redis.xgroup_create(stream, "projection", id="0")
    await redis.xreadgroup("projection", "outside-retention", {stream: ">"}, count=1)
    old = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(days=370))
    active = await redis.xadd(stream, {"event": old.to_wire(versioned=False)})
    class DeletedAfterDelivery(Redis):
        async def execute_command(self, *args, **kwargs):
            result = await super().execute_command(*args, **kwargs)
            if await redis.xrange(stream, min=active, max=active):
                await redis.xdel(stream, active)
            return result

    async with DeletedAfterDelivery.from_url(os.environ["AUTH_TEST_REDIS_URL"]) as interrupted:
        assert await project_batch(interrupted, sessions, enterprise, consumer="worker") == 0
    status = await usage_queue_status(redis, enterprise)
    assert (status["held"], status["active"]) == (1, 0)
    assert await redis.xrange(stream) == [(held, {"event": "held"})]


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


async def test_module_worker_stops_and_catches_up_after_restart(pipeline, tmp_path):
    redis, sessions, enterprise, stream = pipeline
    env = os.environ | {
        "DATABASE_URL": os.environ["ROSTER_TEST_DATABASE_URL"],
        "REDIS_URL": os.environ["AUTH_TEST_REDIS_URL"],
        "DINGTALK_CORP_ID": enterprise,
    }
    recorder = UsageRecorder(redis)

    async def run_worker_until_projected(call):
        heartbeat = tmp_path / str(call.call_id)
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "ajazz_workbench.usage_projection",
            "--heartbeat", str(heartbeat),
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
        assert heartbeat.is_file()
        async with sessions() as session:
            row = await session.get(UsageCall, (enterprise, call.call_id))
            assert row is not None and row.total_tokens == 8

    historical = receipt(enterprise, started_at=datetime.now(UTC) - timedelta(days=45))
    async with sessions.begin() as session:
        await UsageRepository.apply(session, historical)
    first = receipt(enterprise)
    await recorder.emit(first)
    await run_worker_until_projected(first)

    offline = receipt(enterprise)
    await recorder.emit(offline)
    assert await redis.xlen(stream) == 1
    assert (await read_usage_coverage(redis, enterprise)).projected_through is None
    await run_worker_until_projected(offline)
    async with sessions() as session:
        row = await session.get(UsageCall, (enterprise, historical.call_id))
        assert row is not None and row.total_tokens == 8
        ledger = UsageService(session, partial(read_usage_coverage, redis))
        assert (await ledger.calls(enterprise, UsageCallsFilter())).total == 2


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
