import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4, uuid5

from pydantic import (
    AfterValidator,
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
    currency: Literal["USD"] = "USD"
    unit: Literal["per_million_tokens"] = "per_million_tokens"

    @field_validator("model_id", "version")
    @classmethod
    def require_identifier(cls, value: str) -> str:
        if not value.isprintable() or value != value.strip():
            raise ValueError("Use a nonblank, unpadded identifier")
        return value

    @field_validator("effective_at", mode="before")
    @classmethod
    def require_effective_timestamp(cls, value: object) -> object:
        if isinstance(value, datetime) or (isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})", value
        )):
            return value
        raise ValueError("Use an RFC 3339 timestamp with an offset and at most microsecond precision")


def _unique_rates(schedule: tuple[ScheduledUsagePrice, ...]) -> tuple[ScheduledUsagePrice, ...]:
    if len({(rate.model_id, rate.effective_at) for rate in schedule}) != len(schedule):
        raise ValueError("Price effective times must be unique per model")
    if len({(rate.model_id, rate.version) for rate in schedule}) != len(schedule):
        raise ValueError("Price versions must be unique per model")
    return schedule


PriceSchedule = Annotated[tuple[ScheduledUsagePrice, ...], AfterValidator(_unique_rates)]


class UnsupportedUsageVersion(ValueError):
    pass


class UsageEvent(BaseModel):
    """A metadata snapshot for one model call, with counts from a trusted receipt."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    schema_version: Literal[1, 2] = 1
    event_id: UUID = Field(default_factory=uuid4)
    enterprise_id: str = Field(min_length=1, max_length=256)
    call_id: UUID
    request_id: UUID | None = None
    queue_wait_ms: NonnegativeBigInt | None = None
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

    def denial_outcome_id(self, base_call_id: UUID, error: UsageErrorCategory | None) -> UUID:
        # Retries with identical reportable attribution, verified model and denial reason
        # are one usage outcome. Do not include per-attempt timestamps or client text.
        material = [self.enterprise_id, str(self.employee_id), str(self.department_id), self.model_id, error]
        return uuid5(base_call_id, json.dumps(material, separators=(",", ":")))

    def to_wire(self, *, versioned: bool) -> str:
        excluded = set() if versioned else {"schema_version", "event_id"}
        if not versioned or self.schema_version == 1:
            excluded.update({"request_id", "queue_wait_ms"})
        if self.price is None:
            excluded.add("price")
        return self.model_dump_json(exclude=excluded)

    @classmethod
    def from_wire(cls, payload: bytes, stream_id: str) -> tuple[Self, str]:
        """Unversioned backlog entries have neither identity field. Versioned deliveries require both."""
        fields = json.loads(payload)
        if not isinstance(fields, dict):
            raise TypeError("invalid_payload")
        if "schema_version" in fields:
            version = fields["schema_version"]
            if type(version) is not int or version not in (1, 2):
                raise UnsupportedUsageVersion
        if ("schema_version" in fields) != ("event_id" in fields):
            raise ValueError("invalid_payload")
        event = cls.model_validate(fields)
        identity = str(event.event_id) if "event_id" in fields else stream_id
        return event, identity

    @field_validator("started_at")
    @classmethod
    def normalize_start(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def check_receipt(self) -> Self:
        if self.schema_version == 2 and self.request_id is None:
            raise ValueError("linked usage requires a request ID")
        if self.schema_version == 1 and (self.request_id is not None or self.queue_wait_ms is not None):
            raise ValueError("link metadata requires version 2")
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
