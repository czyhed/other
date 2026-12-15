import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

UsageCallStatus = Literal[
    "started",
    "completed",
    "failed",
    "stopped",
    "interrupted",
    "incomplete",
    "pending-verification",
    "rejected",
]
UsageStatus = Literal["unknown", "confirmed", "pending"]
UsageErrorCategory = Literal[
    "admission_rejected",
    "quota_rejected",
    "redaction_rejected",
    "upstream_error",
    "timeout",
    "invalid_response",
    "interrupted",
    "internal_error",
]
NonnegativeBigInt = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


Rate = Annotated[
    Decimal,
    Field(ge=0, max_digits=18, decimal_places=8),
    PlainSerializer(lambda value: format(value, ".8f"), return_type=str),
]


class UsagePrice(BaseModel):
    """Server-configured model rates captured for a dispatch."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    version: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00]+$")
    input_usd_per_million: Rate
    output_usd_per_million: Rate

    @field_validator("input_usd_per_million", "output_usd_per_million", mode="before")
    @classmethod
    def require_exact_rate(cls, value: object) -> object:
        if isinstance(value, Decimal) or (
            isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,8})?", value)
        ):
            return value
        raise ValueError("Use a nonnegative decimal string with up to 8 fractional digits")


class ScheduledUsagePrice(UsagePrice):
    model_id: str = Field(min_length=1, max_length=256)
    effective_at: AwareDatetime


class UsageEvent(BaseModel):
    """A metadata snapshot for one model call, with counts from a trusted receipt."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    enterprise_id: str = Field(min_length=1, max_length=256)
    call_id: UUID
    employee_id: UUID
    department_id: UUID
    started_at: AwareDatetime
    model_id: str = Field(min_length=1, max_length=256)
    dispatched: bool = Field(strict=True)
    status: UsageCallStatus
    duration_ms: NonnegativeBigInt | None = None
    error_category: UsageErrorCategory | None = None
    input_tokens: NonnegativeBigInt | None = None
    output_tokens: NonnegativeBigInt | None = None
    total_tokens: NonnegativeBigInt | None = None
    usage_status: UsageStatus = "unknown"
    price: UsagePrice | None = None

    @field_validator("started_at")
    @classmethod
    def normalize_start(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def check_receipt(self) -> Self:
        counts = self.input_tokens, self.output_tokens, self.total_tokens
        if self.usage_status == "confirmed":
            if (
                not self.dispatched
                or self.input_tokens is None
                or self.output_tokens is None
                or self.total_tokens != self.input_tokens + self.output_tokens
            ):
                raise ValueError("confirmed usage requires a dispatched call and consistent counts")
        elif any(count is not None for count in counts):
            raise ValueError("only confirmed usage can include token counts")
        if self.price is not None and not self.dispatched:
            raise ValueError("only dispatched calls can carry a price snapshot")
        if self.status == "rejected" and self.dispatched:
            raise ValueError("a rejected call cannot have been dispatched")
        return self
