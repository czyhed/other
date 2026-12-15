import os
from asyncio import TaskGroup
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.repositories.usage import UsageRepository
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
async def session():
    url = os.environ.get("ROSTER_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set ROSTER_TEST_DATABASE_URL to a migrated PostgreSQL test database")
    engine = create_async_engine(url)
    try:
        async with async_sessionmaker(engine)() as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
def call():
    return {
        "enterprise_id": "usage-test",
        "call_id": uuid4(),
        "employee_id": uuid4(),
        "department_id": uuid4(),
        "started_at": datetime(2026, 1, 1, tzinfo=UTC),
        "model_id": "provider/test-model",
        "dispatched": True,
        "status": "started",
    }


def confirmed(call, **updates):
    return UsageEvent.model_validate(
        call
        | {
            "status": "completed",
            "duration_ms": 20,
            "usage_status": "confirmed",
            "input_tokens": 5,
            "output_tokens": 3,
            "total_tokens": 8,
        }
        | updates
    )


async def calls(session, call):
    return (
        await session.scalars(select(UsageCall).where(UsageCall.call_id == call["call_id"]))
    ).all()


async def test_first_snapshot_and_exact_amount_survive_replay(session, call):
    old = {"version": "old", "input_usd_per_million": "0.12345678", "output_usd_per_million": "2.43219876"}
    changed = {"version": "new", "input_usd_per_million": "30", "output_usd_per_million": "70"}
    await UsageRepository.apply(session, UsageEvent.model_validate(call | {"price": old}))
    await UsageRepository.apply(session, confirmed(call, price=changed))
    await UsageRepository.apply(session, confirmed(call, price=changed))
    await UsageRepository.apply(session, confirmed(call, price=changed, total_tokens=9, input_tokens=6))

    row, = await calls(session, call)
    assert row.price_version == "old"
    assert row.input_usd_per_million == Decimal("0.12345678")
    assert row.output_usd_per_million == Decimal("2.43219876")
    assert row.cost_usd == Decimal("0.00000791388018")
    assert row.usage_status == "pending"


async def test_legacy_snapshot_cannot_be_added_by_later_event(session, call):
    await UsageRepository.apply(session, UsageEvent.model_validate(call))
    await UsageRepository.apply(session, confirmed(call, price={
        "version": "new", "input_usd_per_million": "1", "output_usd_per_million": "1",
    }))
    row, = await calls(session, call)
    assert row.usage_status == "confirmed"
    assert row.cost_usd is None and row.price_version is None


async def test_replay_does_not_double_count(session, call):
    await UsageRepository.apply(session, UsageEvent.model_validate(call))
    receipt = confirmed(call)
    for _ in range(3):
        await UsageRepository.apply(session, receipt)

    rows = await calls(session, call)
    assert len(rows) == 1
    assert rows[0].total_tokens == 8
    assert rows[0].usage_status == "confirmed"


async def test_late_start_does_not_overwrite_terminal_call(session, call):
    await UsageRepository.apply(
        session, confirmed(call, status="failed", error_category="upstream_error")
    )
    await UsageRepository.apply(session, UsageEvent.model_validate(call | {"dispatched": False}))

    (row,) = await calls(session, call)
    assert (row.status, row.dispatched, row.duration_ms, row.error_category) == (
        "failed",
        True,
        20,
        "upstream_error",
    )
    assert (row.input_tokens, row.output_tokens, row.total_tokens) == (5, 3, 8)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("employee_id", uuid4()),
        ("department_id", uuid4()),
        ("model_id", "provider/different-model"),
        ("started_at", datetime(2026, 2, 1, tzinfo=UTC)),
    ],
)
async def test_conflicting_attribution_cannot_update_report(session, call, field, value):
    await UsageRepository.apply(session, UsageEvent.model_validate(call))
    await UsageRepository.apply(session, confirmed(call, **{field: value}))

    (row,) = await calls(session, call)
    assert (row.employee_id, row.department_id, row.model_id, row.started_at) == (
        call["employee_id"],
        call["department_id"],
        call["model_id"],
        call["started_at"],
    )
    assert (row.status, row.usage_status, row.total_tokens) == ("started", "unknown", None)


async def test_conflicting_receipts_remain_pending_after_replay(session, call):
    original = confirmed(call)
    conflicting = confirmed(call, input_tokens=4, output_tokens=4)
    for event in (original, conflicting, original, conflicting):
        await UsageRepository.apply(session, event)

    (row,) = await calls(session, call)
    assert row.status == "completed"
    assert (row.usage_status, row.input_tokens, row.output_tokens, row.total_tokens) == (
        "pending",
        None,
        None,
        None,
    )


async def test_same_call_id_is_isolated_by_enterprise(session, call):
    await UsageRepository.apply(session, confirmed(call))
    other = call | {"enterprise_id": "another-enterprise", "employee_id": uuid4()}
    await UsageRepository.apply(session, UsageEvent.model_validate(other))
    await UsageRepository.apply(session, confirmed(call))

    rows = await calls(session, call)
    assert {row.enterprise_id: (row.employee_id, row.total_tokens) for row in rows} == {
        "usage-test": (call["employee_id"], 8),
        "another-enterprise": (other["employee_id"], None),
    }


async def test_confirmed_zero_is_distinct_from_unknown_usage(session, call):
    await UsageRepository.apply(session, UsageEvent.model_validate(call | {"status": "completed"}))
    (row,) = await calls(session, call)
    assert (row.usage_status, row.input_tokens, row.output_tokens, row.total_tokens) == (
        "unknown",
        None,
        None,
        None,
    )

    await UsageRepository.apply(
        session, confirmed(call, input_tokens=0, output_tokens=0, total_tokens=0)
    )
    (row,) = await calls(session, call)
    assert (row.usage_status, row.input_tokens, row.output_tokens, row.total_tokens) == (
        "confirmed",
        0,
        0,
        0,
    )


@pytest.mark.parametrize("rejection_first", [True, False])
async def test_rejection_and_dispatch_do_not_merge(session, call, rejection_first):
    rejected = UsageEvent.model_validate(
        call | {"dispatched": False, "status": "rejected", "error_category": "admission_rejected"}
    )
    dispatched = UsageEvent.model_validate(call)
    events = (rejected, dispatched) if rejection_first else (dispatched, rejected)
    for event in events:
        await UsageRepository.apply(session, event)

    (row,) = await calls(session, call)
    assert (row.status, row.dispatched, row.usage_status, row.total_tokens) == (
        events[0].status,
        events[0].dispatched,
        "unknown",
        None,
    )


def test_usage_event_normalizes_start_to_utc(call):
    offset = timezone(timedelta(hours=8))
    event = UsageEvent.model_validate(call | {"started_at": datetime(2026, 1, 1, 8, tzinfo=offset)})
    assert event.model_dump(mode="json")["started_at"] == "2026-01-01T00:00:00Z"


async def test_apply_leaves_rollback_and_retry_to_caller(session, call):
    start = UsageEvent.model_validate(call)
    await UsageRepository.apply(session, start)
    await session.rollback()
    assert await calls(session, call) == []

    await UsageRepository.apply(session, start)
    await UsageRepository.apply(session, confirmed(call))
    (row,) = await calls(session, call)
    assert row.total_tokens == 8


@pytest.mark.parametrize(
    "updates",
    [
        {"prompt": "synthetic request text"},
        {"response": "synthetic response text"},
        {"access_token": "synthetic credential"},
        {"tool_arguments": {"example": "raw argument"}},
        {"error_category": "raw upstream error"},
        {"input_tokens": "5"},
        {"input_tokens": True},
        {"input_tokens": -1},
        {"total_tokens": 9},
        {"input_tokens": None},
        {"dispatched": False},
        {"started_at": "2026-01-01T00:00:00"},
        {"usage_status": "unknown"},
    ],
)
def test_invalid_metadata_is_rejected(call, updates):
    with pytest.raises(ValidationError):
        confirmed(call, **updates)


async def test_concurrent_receipts_merge_in_separate_transactions(session, call):
    sessions = async_sessionmaker(session.bind)
    await UsageRepository.apply(session, UsageEvent.model_validate(call))
    await session.commit()

    async def apply(event):
        async with sessions.begin() as consumer:
            await UsageRepository.apply(consumer, event)

    try:
        async with TaskGroup() as writers:
            writers.create_task(apply(confirmed(call)))
            writers.create_task(apply(confirmed(call, input_tokens=6, total_tokens=9)))

        (row,) = await calls(session, call)
        assert (row.usage_status, row.total_tokens) == ("pending", None)
    finally:
        await session.rollback()
        await session.execute(
            delete(UsageCall).where(
                UsageCall.enterprise_id == call["enterprise_id"],
                UsageCall.call_id == call["call_id"],
            )
        )
        await session.commit()
