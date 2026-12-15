"""Public, same-origin monitor contract. Counts are requests/errors and individual tokens."""

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Period = Literal["today", "7d", "30d", "all"]
Bucket = Literal["hour", "day", "week"]
JS_NUMBER_LIMIT = 2**53


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period: Period = "7d"


class MonitorView(BaseModel):
    state: Literal["available", "partial", "unavailable"] = "unavailable"
    scope: Literal["dedicated", "unverified"] = "unverified"
    read_at: datetime | None = None
    reason: str | None = None


class Counts(BaseModel):
    calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class Metrics(Counts):
    errors: int | None = None


class PricingAmounts(BaseModel):
    """Magpie's effective-price subtotal in USD and the count of unpriced attempts."""

    cost_usd: float | None = Field(default=None, strict=True, ge=0, lt=JS_NUMBER_LIMIT)
    unpriced_calls: int | None = Field(default=None, strict=True, ge=0, lt=JS_NUMBER_LIMIT)


class Point(Counts, PricingAmounts):
    time: str


class Pricing(PricingAmounts):
    currency: Literal["USD"] = "USD"


class ModelUsage(Counts, PricingAmounts):
    id: str


class Quality(BaseModel):
    """Optional diagnostic evidence; TTFT is first-token time, not end-to-end latency."""

    success_percent: float | None = None
    mean_ttft_ms: float | None = None
    timed_calls: int | None = None


class DisplayCny(BaseModel):
    """Native aggregate preference. Null rate means display the original USD subtotal."""

    rate: float | None = Field(strict=True, gt=0, lt=JS_NUMBER_LIMIT)
    stale: bool = Field(strict=True)


class Overview(MonitorView):
    display_cny: DisplayCny | None = None
    quality: Quality = Field(default_factory=Quality)
    period: Period
    bucket: Bucket | None = None
    since: str | None = None
    # Only set for an explicit source cutoff and a fully attributable model breakdown.
    verified_until_exclusive: AwareDatetime | None = Field(default=None, exclude_if=lambda v: v is None)
    metrics: Metrics = Field(default_factory=Metrics)
    pricing: Pricing = Field(default_factory=Pricing)
    series: list[Point] = Field(default_factory=list)
    models: list[ModelUsage] = Field(default_factory=list)


class Channel(BaseModel):
    id: str
    models: list[str]


class Channels(MonitorView):
    channels: list[Channel] = Field(default_factory=list)
