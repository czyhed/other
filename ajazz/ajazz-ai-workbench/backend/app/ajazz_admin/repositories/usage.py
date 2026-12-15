from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from ajazz_workbench.models import Department, Employee
from ajazz_workbench.models.usage_call import UsageCall
from sqlalchemy import Select, and_, case, func, null, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from ajazz_admin.contracts.usage import (
    CallMetadata,
    UsageCallsFilter,
    UsageFilter,
    UsageGroup,
    UsageScope,
    UsageSummaryFilter,
    UsageTrendDimension,
    UsageTrendFilter,
    UsageTrendPoint,
    UsageTrendTotals,
    UsageWindow,
)


@dataclass(frozen=True)
class UsageTrendSeriesBucket:
    time: datetime
    series_id: str | None  # None is the aggregate of IDs outside the top six.
    series_name: str | None
    dispatched_calls: int
    cost_usd: Decimal | None
    unpriced_calls: int


class UsageRepository:
    @staticmethod
    async def summary(
        session: AsyncSession,
        enterprise: str,
        filters: UsageSummaryFilter,
        window: UsageWindow,
        *,
        covered: bool,
    ) -> tuple[list[UsageGroup], int]:
        call = UsageCall
        group_by = filters.group_by
        group_id = call.employee_id if group_by == "employee" else call.department_id
        rollup = (
            select(
                group_id.label("group_id"),
                *_dispatch_metrics(),
                func.count()
                .filter(call.status.not_in(("completed", "started")))
                .label("abnormal_calls"),
            )
            .where(*_dispatch_scope(enterprise, filters, window))
            .group_by(group_id)
            .subquery()
        )
        metrics = [column for column in rollup.c if column.key != "group_id"]
        if group_by == "employee":
            # Current roster supplies names and zero-call candidates, not call attribution.
            roster = (
                select(Employee.id, Employee.name, Employee.department_id)
                .where(Employee.enterprise_id == enterprise)
                .subquery()
            )
            candidates = [roster.c.id.is_not(None)]
            if filters.employee_id is not None:
                candidates.append(roster.c.id == filters.employee_id)
            if filters.department_id is not None:
                candidates.append(roster.c.department_id == filters.department_id)
            group_key = func.coalesce(rollup.c.group_id, roster.c.id)
            query = (
                select(group_key.label("group_id"), roster.c.name.label("group_name"), *metrics)
                .select_from(rollup.join(roster, rollup.c.group_id == roster.c.id, full=True))
                .where(or_(rollup.c.group_id.is_not(None), and_(*candidates)))
            )
        else:
            group_key = rollup.c.group_id
            query = select(group_key, Department.name.label("group_name"), *metrics).outerjoin(
                Department, and_(Department.enterprise_id == enterprise, Department.id == group_key)
            )
        order = [group_key]
        if filters.sort == "confirmed_tokens":
            tokens = rollup.c.confirmed_tokens
            if covered and group_by == "employee":
                # Idle roster entries report zero in covered windows. Pending receipts stay null.
                tokens = case((rollup.c.dispatched_calls.is_(None), 0), else_=tokens)
            order.insert(0, tokens.desc().nulls_last())
        rows, total = await _page(session, query, filters, *order)
        return [UsageGroup.model_validate(row) for row in rows], total

    @staticmethod
    async def trend(
        session: AsyncSession,
        enterprise: str,
        filters: UsageTrendFilter,
        window: UsageWindow,
    ) -> tuple[list[UsageTrendPoint], UsageTrendTotals, list[UsageTrendSeriesBucket]]:
        started_at = UsageCall.started_at
        bucket_start = func.date_trunc(filters.bucket, started_at, "UTC", type_=started_at.type)
        scope = _dispatch_scope(enterprise, filters, window)
        if filters.dimension is None:
            query = (
                select(bucket_start.label("time"), *_dispatch_metrics())
                .where(*scope)
                .group_by(func.rollup(bucket_start))
                .order_by(bucket_start.asc().nulls_first())
            )
        else:
            query = _trend_analysis_query(enterprise, filters.dimension, bucket_start, scope)
        # ROLLUP returns the overall aggregate first, even when there are no dispatches.
        overall, *buckets = (await session.execute(query)).mappings()
        points = []
        analysis = []
        for row in buckets:
            if filters.dimension is None or row["is_subtotal"]:
                points.append(
                    UsageTrendPoint(
                        time=row["time"],
                        input_tokens=row["confirmed_input_tokens"],
                        output_tokens=row["confirmed_output_tokens"],
                    )
                )
            else:
                series_id = row["series_id"]
                analysis.append(
                    UsageTrendSeriesBucket(
                        time=row["time"],
                        series_id=None if series_id is None else str(series_id),
                        series_name=row["series_name"],
                        dispatched_calls=int(row["dispatched_calls"]),
                        cost_usd=row["cost_usd"],
                        unpriced_calls=int(row["unpriced_calls"]),
                    )
                )
        return points, UsageTrendTotals.model_validate(overall), analysis

    @staticmethod
    async def calls(
        session: AsyncSession,
        enterprise: str,
        filters: UsageCallsFilter,
        window: UsageWindow,
    ) -> tuple[list[CallMetadata], int]:
        call = UsageCall
        query = _call_metadata(enterprise).where(*_scope(enterprise, filters, window))
        if filters.status is not None:
            query = query.where(call.status == filters.status)
        if filters.call_id is not None:
            query = query.where(call.call_id == filters.call_id)
        rows, total = await _page(
            session, query, filters, call.started_at.desc(), call.call_id.desc()
        )
        return [CallMetadata.model_validate(row) for row in rows], total

    @staticmethod
    async def linked_call(session: AsyncSession, enterprise: str, request_id: UUID) -> CallMetadata | None:
        # Count distinct ledger rows within the enterprise, including direct/alternate collisions.
        query = _call_metadata(enterprise).where(or_(
            UsageCall.request_id == request_id,
            UsageCall.denial_request_ids.contains([request_id]),
        )).limit(2)
        rows = (await session.execute(query)).mappings().all()
        if len(rows) != 1:
            return None
        # Detail identifies this exact observed link. Ordinary call listings keep the original ID.
        return CallMetadata.model_validate(dict(rows[0]) | {"request_id": request_id})


def _call_metadata(enterprise: str):
    call = UsageCall
    return (
        select(
            call.call_id,
            call.request_id,
            call.queue_wait_ms,
            call.employee_id,
            Employee.name.label("employee_name"),
            call.department_id,
            Department.name.label("department_name"),
            call.model_id,
            call.started_at,
            call.dispatched,
            call.status,
            call.duration_ms,
            call.error_category,
            call.input_tokens,
            call.output_tokens,
            call.total_tokens,
            call.usage_status,
            _confirmed_cost_usd().label("cost_usd"),
            call.price_version,
            call.input_usd_per_million,
            call.output_usd_per_million,
        )
        .outerjoin(
            Employee,
            and_(Employee.enterprise_id == enterprise, Employee.id == call.employee_id),
        )
        .outerjoin(
            Department,
            and_(Department.enterprise_id == enterprise, Department.id == call.department_id),
        )
        .where(call.enterprise_id == enterprise)
    )


def _trend_analysis_query(
    enterprise: str,
    dimension: UsageTrendDimension,
    time: ColumnElement[datetime],
    scope: Iterable[ColumnElement[bool]],
) -> Select:
    series_id = UsageCall.model_id if dimension == "model" else UsageCall.department_id
    buckets = (
        select(time.label("time"), series_id.label("series_id"), *_dispatch_metrics())
        .where(*scope)
        .group_by(time, series_id)
        .cte("series_buckets")
    )
    series_key = buckets.c.series_id
    tie_breaker = series_key.collate("C") if dimension == "model" else series_key
    leaders = (
        select(series_key)
        .group_by(series_key)
        .order_by(func.sum(buckets.c.dispatched_calls).desc(), tie_breaker)
        .limit(6)
        .subquery()
    )
    leader = leaders.c.series_id
    # Keep totals and breakdown in one snapshot; fold the tail in SQL before returning rows.
    # A null ID in a detail row is 其他; GROUPING distinguishes it from a bucket subtotal.
    rollup = (
        select(
            buckets.c.time,
            leader,
            func.grouping(leader).label("is_subtotal"),
            func.coalesce(func.sum(buckets.c.dispatched_calls), 0).label("dispatched_calls"),
            *(
                func.sum(column).label(column.key)
                for column in buckets.c
                if column.key not in {"time", "series_id", "dispatched_calls"}
            ),
        )
        .select_from(buckets.outerjoin(leaders, series_key == leader))
        .group_by(func.rollup(buckets.c.time, leader))
        .subquery()
    )
    if dimension == "department":
        query = select(rollup, Department.name.label("series_name")).outerjoin(
            Department,
            and_(Department.enterprise_id == enterprise, Department.id == rollup.c.series_id),
        )
    else:
        query = select(rollup, null().label("series_name"))
    return query.order_by(rollup.c.time.asc().nulls_first())


def _confirmed_cost_usd():
    # A conflicting receipt leaves the first estimate stored even while usage is pending.
    return case((UsageCall.usage_status == "confirmed", UsageCall.cost_usd))


def _dispatch_metrics():
    call = UsageCall
    confirmed = call.usage_status == "confirmed"
    cost = _confirmed_cost_usd()
    return (
        func.count().label("dispatched_calls"),
        func.count().filter(call.status == "completed").label("successful_calls"),
        func.count().filter(~confirmed).label("pending_usage_calls"),
        func.sum(call.input_tokens).filter(confirmed).label("confirmed_input_tokens"),
        func.sum(call.output_tokens).filter(confirmed).label("confirmed_output_tokens"),
        func.sum(call.total_tokens).filter(confirmed).label("confirmed_tokens"),
        func.sum(cost).label("cost_usd"),
        func.count().filter(cost.is_(None)).label("unpriced_calls"),
    )


def _dispatch_scope(enterprise: str, filters: UsageScope, window: UsageWindow):
    yield from _scope(enterprise, filters, window)
    yield UsageCall.dispatched.is_(True)


def _scope(enterprise: str, filters: UsageScope, window: UsageWindow):
    call = UsageCall
    yield call.enterprise_id == enterprise
    yield call.started_at >= window.from_at
    yield call.started_at < window.to_at
    if filters.employee_id is not None:
        yield call.employee_id == filters.employee_id
    if filters.department_id is not None:
        yield call.department_id == filters.department_id
    if filters.model_id is not None:
        yield call.model_id == filters.model_id


async def _page(session: AsyncSession, query: Select, filters: UsageFilter, *order):
    # One statement keeps both reads in the same snapshot. The count survives an empty page.
    totals = select(func.count().label("total")).select_from(query.subquery()).subquery()
    page = (
        query.add_columns(func.row_number().over(order_by=order).label("position"))
        .order_by(*order)
        .offset((filters.page - 1) * filters.page_size)
        .limit(filters.page_size)
        .subquery()
    )
    result = await session.execute(
        select(totals, page).select_from(totals.outerjoin(page, true())).order_by(page.c.position)
    )
    rows = result.mappings().all()
    return [row for row in rows if row["position"] is not None], rows[0]["total"]
