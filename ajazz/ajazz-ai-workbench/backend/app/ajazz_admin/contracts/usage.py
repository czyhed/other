import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from ajazz_workbench.contracts.usage import UsageCallStatus, UsageErrorCategory, UsageStatus
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

UsageGroupBy = Literal["employee", "department"]
UsageBucket = Literal["hour", "day"]
UsageTrendDimension = Literal["model", "department"]
UsdEstimate = Annotated[Decimal, PlainSerializer(lambda value: format(value, "f"), return_type=str)]


class UsageScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_at: AwareDatetime | None = Field(
        default=None,
        alias="from",
        description="Inclusive RFC 3339 start. Omit for the rolling 30-day retention cutoff; "
        "an explicit start can expire between pages.",
    )
    to_at: AwareDatetime | None = Field(
        default=None,
        alias="to",
        description="Exclusive RFC 3339 end. Defaults to the current time; pass it explicitly "
        "to pin the end while leaving the start at the rolling retention cutoff.",
    )
    employee_id: UUID | None = None
    department_id: UUID | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("from_at", "to_at", mode="before")
    @classmethod
    def require_timestamp(cls, value: object) -> object:
        if (
            value is not None
            and not isinstance(value, datetime)
            and not (
                isinstance(value, str)
                and re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
                    r"(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})",
                    value,
                )
            )
        ):
            raise ValueError("Use an RFC 3339 timestamp with a timezone")
        return value


class UsageFilter(UsageScope):
    page: int = Field(default=1, ge=1, le=1_000_000)
    page_size: int = Field(default=20, ge=1, le=100)


class UsageSummaryFilter(UsageFilter):
    group_by: UsageGroupBy
    sort: Literal["confirmed_tokens"] | None = Field(
        default=None, description="Rank by confirmed Tokens descending, with null totals last."
    )


class UsageTrendFilter(UsageScope):
    bucket: UsageBucket = Field(
        description="UTC bucket size. Hourly windows may span up to 24 hours."
    )
    dimension: UsageTrendDimension | None = Field(
        default=None,
        description="Break down dispatched calls and fixed cost estimates by dimension.",
    )


class UsageCallsFilter(UsageFilter):
    status: UsageCallStatus | None = None
    call_id: UUID | None = None


class UsageWindow(BaseModel):
    from_at: AwareDatetime = Field(serialization_alias="from")
    to_at: AwareDatetime = Field(serialization_alias="to")
    timezone: Literal["UTC"] = "UTC"


UsageCoverageStatus = Literal["complete", "partial", "unavailable"]


class UsageCoverage(BaseModel):
    source: Literal["ajazz_usage_projection"] = "ajazz_usage_projection"
    status: UsageCoverageStatus = Field(
        description="Window fully covered, only partly verifiable, or without verifiable overlap."
    )
    collecting_since: AwareDatetime | None
    projected_through: AwareDatetime | None
    has_gaps: bool
    pending_events: int | None = Field(ge=0, description="Unacknowledged events, not calls.")
    oldest_pending_ms: int | None = Field(ge=0, description="Null if drained or unverifiable.")
    known_loss: bool | None = Field(description="Recorded capture or projection loss, not backlog.")


class UsageCostMetrics(BaseModel):
    cost_usd: UsdEstimate | None = Field(description="Subtotal of fixed internal USD estimates.")
    unpriced_calls: int | None = Field(description="Observed dispatches without a fixed estimate.")


class UsageGroup(UsageCostMetrics):
    """Observed dispatch counts and confirmed Token subtotals, not estimates for gaps.

    A covered group with no dispatches has zeros. With incomplete coverage and no
    dispatches, metrics are null. If dispatches exist but none have trustworthy
    receipts, confirmed Token subtotals are null regardless of coverage.
    """

    group_id: UUID
    group_name: str | None
    dispatched_calls: int | None
    successful_calls: int | None
    abnormal_calls: int | None
    pending_usage_calls: int | None
    confirmed_input_tokens: int | None
    confirmed_output_tokens: int | None
    confirmed_tokens: int | None


class CallMetadata(BaseModel):
    """Whitelisted telemetry; attribution IDs are captured at call time.

    Employee and department names are current roster labels for those IDs,
    and are null if a matching name no longer exists in the enterprise roster.
    """

    call_id: UUID
    request_id: UUID | None
    queue_wait_ms: int | None
    employee_id: UUID
    employee_name: str | None
    department_id: UUID
    department_name: str | None
    model_id: str
    started_at: AwareDatetime
    dispatched: bool
    status: UsageCallStatus
    duration_ms: int | None
    error_category: UsageErrorCategory | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    usage_status: UsageStatus
    cost_usd: UsdEstimate | None
    price_version: str | None
    input_usd_per_million: UsdEstimate | None
    output_usd_per_million: UsdEstimate | None


class UsagePage(BaseModel):
    total: int = Field(description="Matching projected items, not proof of complete coverage.")
    page: int
    page_size: int
    window: UsageWindow
    coverage: UsageCoverage


class UsageSummary(UsagePage):
    group_by: UsageGroupBy
    items: list[UsageGroup]


class UsageCalls(UsagePage):
    items: list[CallMetadata]


class UsageTrendPoint(BaseModel):
    time: AwareDatetime = Field(description="UTC bucket start, which may precede the window start.")
    input_tokens: int | None
    output_tokens: int | None


class UsageTrendTotals(UsageCostMetrics):
    dispatched_calls: int | None
    successful_calls: int | None
    confirmed_tokens: int | None
    pending_usage_calls: int | None


class UsageTrendSeries(BaseModel):
    id: str
    name: str
    dispatched_calls: int


class UsageTrendSeriesValue(UsageCostMetrics):
    series_id: str
    dispatched_calls: int | None


class UsageTrendAnalysisPoint(BaseModel):
    time: AwareDatetime
    values: list[UsageTrendSeriesValue]


class UsageTrendAnalysis(BaseModel):
    series: list[UsageTrendSeries] = Field(
        description="Top six observed series by dispatched calls, plus 其他 for any remaining calls."
    )
    points: list[UsageTrendAnalysisPoint] = Field(
        description="One point per UTC bucket; values follow the series order."
    )


class UsageTrend(BaseModel):
    """Observed dispatches and confirmed Token subtotals for the selected window.

    Empty intervals report zero only where coverage is complete. Dispatches
    without confirmed receipts leave Token values null.
    """

    window: UsageWindow
    coverage: UsageCoverage
    bucket: UsageBucket
    points: list[UsageTrendPoint]
    totals: UsageTrendTotals
    analysis: UsageTrendAnalysis | None = None

    @model_serializer(mode="wrap")
    def _omit_unrequested_analysis(self, serialize: SerializerFunctionWrapHandler):
        data = serialize(self)
        if self.analysis is None:
            # Preserve meaningful nulls and default values in the existing response.
            data.pop("analysis", None)
        return data


class UsageQueryErrorDetail(BaseModel):
    code: Literal["invalid_request", "invalid_window"]


class UsageQueryError(BaseModel):
    error: UsageQueryErrorDetail


class ReconciliationFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: str = Field(min_length=1, max_length=256)


class ComparisonCounts(BaseModel):
    calls: int | None
    tokens: int | None
    unpriced: int | None


class SourceTotals(ComparisonCounts):
    cost_usd: UsdEstimate | None


class UsageReconciliation(BaseModel):
    model_id: str
    period: Literal["7d"] = "7d"
    reason: Literal["scope_unverified", "window_unverified", "model_unverified", "upstream_unavailable"] | None = None
    window: UsageWindow | None = None
    coverage: UsageCoverage | None = None
    ledger: SourceTotals | None = None
    magpie: SourceTotals | None = None
    difference: ComparisonCounts | None = Field(default=None, description="Magpie minus observed ledger; unpriced attempts versus unpriced dispatches.")
