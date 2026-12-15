"""Compatibility only, never evidence of a business entry. Isolated DB and stream namespace per run."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from uuid import UUID, uuid4

import asyncpg
from ajazz_workbench import audit, audit_projection, usage_projection
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.services.usage_events import UsageRecorder, _usage_keys
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def business_chain():
    """Independently match the two actual HTTP readbacks with committed Stream deliveries."""
    samples = json.load(sys.stdin)
    assert len(samples) == 2 and len({row["call_id"] for row in samples}) == 2
    tenant = "audit11-local"
    stream, coverage = _usage_keys(tenant)
    async with Redis.from_url("redis://redis:6379/0", decode_responses=True) as redis:
        published, removed = map(int, await redis.hmget(coverage, "published", "removed"))
        pending = (await redis.xpending(stream, "projection"))["pending"]
        remaining, dead = await redis.xlen(stream), await redis.hlen(stream + ":dead-letter")
        assert published == removed and pending == remaining == dead == 0
    db = await asyncpg.connect("postgresql://postgres@postgres/ajazz_workbench")
    try:
        for row in samples:
            call_id = UUID(row["call_id"])
            deliveries = await db.fetch(
                "SELECT event_id,stream_id FROM usage_projection_receipts WHERE enterprise_id=$1 AND call_id=$2",
                tenant,
                call_id,
            )
            assert (
                len({r["event_id"] for r in deliveries})
                == len({r["stream_id"] for r in deliveries})
                == len(deliveries)
                == 2
            )
            linked = await db.fetch(
                """SELECT u.total_tokens FROM usage_calls u JOIN audit_log a ON
                a.request_id=u.request_id::text AND a.detail_json->>'enterprise_id'=u.enterprise_id
                WHERE u.call_id=$1 AND u.enterprise_id=$2 AND u.request_id=$3 AND a.id=$4 AND a.category='model' """,
                call_id,
                tenant,
                UUID(row["request_id"]),
                row["audit_id"],
            )
            assert [r["total_tokens"] for r in linked] == [row["tokens"]]
            row["deliveries"] = list(map(dict, deliveries))
    finally:
        await db.close()
    return {
        "enterprise": tenant,
        "time": datetime.now(UTC).isoformat(),
        "calls": samples,
        "published": published,
        "removed": removed,
        "pending": pending,
        "remaining": remaining,
        "dead_letters": dead,
    }


async def main():
    assert os.environ["DATABASE_URL"] == "postgresql+asyncpg://postgres@postgres/ajazz_workbench"
    assert os.environ["APP_ENV"] == "test" and os.environ["DINGTALK_CORP_ID"] == "audit11-local"
    if sys.argv[1:] == ["business-chain"]:
        print(json.dumps(await business_chain()))
        return
    run = uuid4().hex
    db = "contract11_" + run
    tenant = "compat-" + run
    admin = await asyncpg.connect("postgresql://postgres@postgres/postgres")
    try:
        await admin.execute("CREATE DATABASE " + db)
    finally:
        await admin.close()
    url = "postgresql+asyncpg://postgres@postgres/" + db
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-I", "-m", "alembic", "upgrade", "head"],
        env={**os.environ, "DATABASE_URL": url},
        check=True,
    )
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine)
    try:
        async with Redis.from_url("redis://redis:6379/1") as queue:
            us, _ = _usage_keys(tenant)
            au = audit.stream(tenant)
            assert await queue.exists(us, au) == 0
            now = datetime.now(UTC)
            # Frozen backlog shape: no version, event identity, request_id or queue_wait_ms.
            original = {
                "call_id": str(uuid4()),
                "enterprise_id": tenant,
                "employee_id": str(uuid4()),
                "department_id": str(uuid4()),
                "started_at": now.isoformat(),
                "model_id": "fixture/compat",
                "dispatched": True,
                "status": "completed",
                "usage_status": "confirmed",
                "input_tokens": 2,
                "output_tokens": 3,
                "total_tokens": 5,
            }
            legacy_id = (await queue.xadd(us, {"event": json.dumps(original)})).decode()
            v1 = {
                **original,
                "schema_version": 1,
                "event_id": str(uuid4()),
                "call_id": str(uuid4()),
            }
            await queue.xadd(us, {"event": json.dumps(v1)})
            new = UsageEvent(
                **{**original, "call_id": uuid4()},
                schema_version=2,
                request_id=uuid4(),
                queue_wait_ms=7,
            )
            for _ in range(2):
                await UsageRecorder(queue).emit(new)
            bad_usage = await queue.xadd(us, {"event": '{"schema_version":99}'})
            record = audit.event(
                None,
                tenant,
                "application_start",
                actor="system",
                role="system",
                source="system",
                result="success",
            )
            for _ in range(2):
                await audit.enqueue(queue, record)
            bad_audit = await queue.xadd(au, {"event": '{"version":99}'})
            assert (await queue.xlen(us), await queue.xlen(au)) == (5, 3)
            assert (
                await usage_projection.project_batch(queue, sessions, tenant, consumer="compat")
                == 5
            )
            assert (await audit_projection.project_batch(queue, sessions, tenant, "compat"))[0] == 3
            assert await queue.hgetall(us + ":dead-letter") == {bad_usage: b"unsupported_version"}
            dead = await queue.xrange(au + ":dead")
            assert len(dead) == 1 and dead[0][1] == {
                b"source_id": bad_audit,
                b"reason": b"invalid_event",
            }
            for key, group in ((us, "projection"), (au, audit_projection.GROUP)):
                assert (
                    await queue.xlen(key) == 0
                    and (await queue.xpending(key, group))["pending"] == 0
                )
        async with sessions() as session:
            receipts = (
                await session.execute(
                    text("SELECT event_id, stream_id FROM usage_projection_receipts")
                )
            ).all()
            assert {r.event_id for r in receipts} == {legacy_id, v1["event_id"], str(new.event_id)}
            calls = (
                await session.execute(
                    text(
                        "SELECT call_id, department_id, total_tokens, request_id, queue_wait_ms, price_version FROM usage_calls"
                    )
                )
            ).all()
            assert len(calls) == 3 and all(
                str(r.department_id) == original["department_id"]
                and r.total_tokens == 5
                and r.price_version is None
                for r in calls
            )
            assert {(str(r.call_id), r.request_id, r.queue_wait_ms) for r in calls} == {
                (original["call_id"], None, None),
                (v1["call_id"], None, None),
                (str(new.call_id), new.request_id, 7),
            }
            assert (
                await session.execute(text("SELECT event_id FROM audit_projection_receipts"))
            ).scalars().all() == [record.event_id]
            assert (
                await session.execute(text("SELECT action FROM audit_log"))
            ).scalars().all() == ["application_start"]
        print(
            json.dumps(
                {
                    "time": now.isoformat(),
                    "scope": "isolated contract fixtures only",
                    "database": db,
                    "usage": {
                        "before": 5,
                        "retained_events": dict(receipts),
                        "legacy_stream_id": legacy_id,
                        "unique_calls": 3,
                        "confirmed_tokens": 15,
                        "quarantined": {bad_usage.decode(): "unsupported_version"},
                        "remaining": 0,
                        "pending": 0,
                    },
                    "audit": {
                        "before": 3,
                        "unique_events": 1,
                        "accepted_event_id": str(record.event_id),
                        "quarantined": {bad_audit.decode(): "invalid_event"},
                        "remaining": 0,
                        "pending": 0,
                    },
                }
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
