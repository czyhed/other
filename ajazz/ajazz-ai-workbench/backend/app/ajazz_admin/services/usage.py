"""Query the workbench call projection; never infer coverage from observed rows."""

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from ajazz_workbench.services.usage_events import UsageCoverage as CoverageMetadata
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_admin.contracts.gateway_overview import Overview
from ajazz_admin.contracts.usage import (
    ComparisonCounts,
    SourceTotals,
    UsageBucket,
    UsageCalls,
    UsageCallsFilter,
    UsageCoverage,
    UsageCoverageStatus,
    UsageReconciliation,
    UsageScope,
    UsageSummary,
    UsageSummaryFilter,
    UsageTrend,
    UsageTrendAnalysis,
    UsageTrendAnalysisPoint,
    UsageTrendFilter,
    UsageTrendPoint,
    UsageTrendSeries,
    UsageTrendSeriesValue,
    UsageTrendTotals,
    UsageWindow,
)
from ajazz_admin.repositories.usage import UsageRepository, UsageTrendSeriesBucket

type CoverageReader = Callable[[str], Awaitable[CoverageMetadata]]


class InvalidUsageWindow(ValueError):
    """The requested half-open interval violates retention or bucket limits."""


class UsageService:
    def __init__(self, session: AsyncSession, read_coverage: CoverageReader):
        self._session = session
        self._read_coverage = read_coverage

    async def summary(
        self,
        enterprise: str,
        filters: UsageSummaryFilter,
    ) -> UsageSummary:
        window = _window(filters)
        coverage = await self._coverage(enterprise, window)
        covered = coverage.status == "complete"
        items, total = await UsageRepository.summary(
            self._session, enterprise, filters, window, covered=covered
        )
        if covered:
            for item in items:
                if item.dispatched_calls is None:
                    # A covered window with no matching dispatches is a measured zero.
                    item.dispatched_calls = item.successful_calls = item.abnormal_calls = 0
                    item.pending_usage_calls = 0
                    item.confirmed_input_tokens = item.confirmed_output_tokens = 0
                    item.confirmed_tokens = 0
                    item.cost_usd = Decimal(0)
                    item.unpriced_calls = 0
        return UsageSummary(
            items=items,
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            group_by=filters.group_by,
            window=window,
            coverage=coverage,
        )

    async def trend(self, enterprise: str, filters: UsageTrendFilter) -> UsageTrend:
        window = _window(filters)
        if filters.bucket == "hour" and window.to_at - window.from_at > timedelta(hours=24):
            raise InvalidUsageWindow
        coverage = await self._coverage(enterprise, window)
        observed, totals, series_buckets = await UsageRepository.trend(
            self._session, enterprise, filters, window
        )
        if totals.dispatched_calls == 0:
            empty = 0 if coverage.status == "complete" else None
            totals = UsageTrendTotals(
                dispatched_calls=empty,
                successful_calls=empty,
                confirmed_tokens=empty,
                pending_usage_calls=empty,
                cost_usd=None if empty is None else Decimal(0),
                unpriced_calls=empty,
            )
        buckets = list(_trend_buckets(window, coverage, filters.bucket))
        by_time = {point.time: point for point in observed}
        return UsageTrend(
            window=window,
            coverage=coverage,
            bucket=filters.bucket,
            points=[
                by_time.get(time)
                or UsageTrendPoint(time=time, input_tokens=empty, output_tokens=empty)
                for time, empty in buckets
            ],
            totals=totals,
            analysis=_trend_analysis(buckets, series_buckets) if filters.dimension else None,
        )

    async def calls(self, enterprise: str, filters: UsageCallsFilter) -> UsageCalls:
        window = _window(filters)
        coverage = await self._coverage(enterprise, window)
        items, total = await UsageRepository.calls(self._session, enterprise, filters, window)
        return UsageCalls(
            items=items,
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            window=window,
            coverage=coverage,
        )

    async def reconcile(self, enterprise: str, model_id: str, gateway: Overview) -> UsageReconciliation:
        report = UsageReconciliation(model_id=model_id)
        if gateway.scope != "dedicated":
            report.reason = "scope_unverified"
        elif gateway.state == "unavailable":
            report.reason = "upstream_unavailable"
        elif not gateway.since or not gateway.verified_until_exclusive or gateway.period != report.period:
            report.reason = "window_unverified"
        if report.reason:
            return report
        models = [row for row in gateway.models if row.id == model_id]
        if len(models) != 1:
            report.reason = "model_unverified"
            return report
        try:
            filters = UsageTrendFilter.model_validate({
                "from": gateway.since, "to": gateway.verified_until_exclusive,
                "model_id": model_id, "bucket": "day",
            })
        except ValueError:
            report.reason = "window_unverified"
            return report
        try:
            ledger = await self.trend(enterprise, filters)
        except InvalidUsageWindow:
            report.reason = "window_unverified"
            return report
        totals, model = ledger.totals, models[0]
        report.window, report.coverage = ledger.window, ledger.coverage
        report.ledger = SourceTotals(calls=totals.dispatched_calls, tokens=totals.confirmed_tokens,
                                     unpriced=totals.unpriced_calls, cost_usd=totals.cost_usd)
        tokens = None if model.input_tokens is None or model.output_tokens is None else model.input_tokens + model.output_tokens
        report.magpie = SourceTotals(calls=model.calls, tokens=tokens, unpriced=model.unpriced_calls, cost_usd=model.cost_usd)
        differences = {}
        for field in ComparisonCounts.model_fields:
            left, right = getattr(report.magpie, field), getattr(report.ledger, field)
            differences[field] = None if left is None or right is None else left - right
        report.difference = ComparisonCounts(**differences)
        return report

    async def _coverage(self, enterprise: str, window: UsageWindow) -> UsageCoverage:
        # Read before the SQL query: a newly committed checkpoint cannot certify an earlier read.
        metadata = await self._read_coverage(enterprise)
        since, through = metadata.collecting_since, metadata.projected_through
        status: UsageCoverageStatus = "unavailable"
        if since is not None and through is not None:
            since, through = since.astimezone(UTC), through.astimezone(UTC)
            if max(since, window.from_at) < min(through, window.to_at):
                status = "partial"
                if not metadata.has_gaps and since <= window.from_at and through >= window.to_at:
                    status = "complete"
        return UsageCoverage(
            status=status,
            collecting_since=since,
            projected_through=through,
            has_gaps=metadata.has_gaps,
            pending_events=metadata.pending_events,
            oldest_pending_ms=metadata.oldest_pending_ms,
            known_loss=metadata.known_loss,
        )


def _trend_buckets(
    window: UsageWindow, coverage: UsageCoverage, bucket: UsageBucket
) -> Iterator[tuple[datetime, int | None]]:
    step = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
    start = window.from_at.replace(minute=0, second=0, microsecond=0)
    if bucket == "day":
        start = start.replace(hour=0)
    since, through = coverage.collecting_since, coverage.projected_through
    while start < window.to_at:
        end = start + step
        covered = (
            not coverage.has_gaps
            and since is not None
            and through is not None
            and since <= max(start, window.from_at)
            and through >= min(end, window.to_at)
        )
        yield start, 0 if covered else None
        start = end


def _trend_analysis(
    buckets: list[tuple[datetime, int | None]], observed: list[UsageTrendSeriesBucket]
) -> UsageTrendAnalysis:
    ids = {row.series_id for row in observed}
    other_id = "__other__"
    while other_id in ids:
        other_id += "_"
    by_id = {}
    by_bucket = {}
    for row in observed:
        series_id, name = (
            (other_id, "其他")
            if row.series_id is None
            else (row.series_id, row.series_name or row.series_id)
        )
        if series_id not in by_id:
            by_id[series_id] = UsageTrendSeries(id=series_id, name=name, dispatched_calls=0)
        by_id[series_id].dispatched_calls += row.dispatched_calls
        by_bucket[row.time, series_id] = UsageTrendSeriesValue(
            series_id=series_id,
            dispatched_calls=row.dispatched_calls,
            cost_usd=row.cost_usd,
            unpriced_calls=row.unpriced_calls,
        )
    series = sorted(
        by_id.values(), key=lambda item: (item.id == other_id, -item.dispatched_calls, item.id)
    )
    return UsageTrendAnalysis(
        series=series,
        points=[
            UsageTrendAnalysisPoint(
                time=time,
                values=[
                    by_bucket.get((time, item.id))
                    or UsageTrendSeriesValue(
                        series_id=item.id,
                        dispatched_calls=empty,
                        cost_usd=None if empty is None else Decimal(0),
                        unpriced_calls=empty,
                    )
                    for item in series
                ],
            )
            for time, empty in buckets
        ],
    )


def _window(filters: UsageScope) -> UsageWindow:
    now = datetime.now(UTC)
    oldest = now - timedelta(days=30)
    start, end = filters.from_at or oldest, filters.to_at or now
    if not oldest <= start < end <= now:
        raise InvalidUsageWindow
    return UsageWindow(from_at=start.astimezone(UTC), to_at=end.astimezone(UTC))
