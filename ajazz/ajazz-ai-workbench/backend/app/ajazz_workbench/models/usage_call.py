from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Index,
    LargeBinary,
    Numeric,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class UsageProjectionReceipt(Base):
    """One committed delivery identity within an enterprise's usage stream."""

    __tablename__ = "usage_projection_receipts"
    __table_args__ = (Index(
        "ix_usage_receipts_denial_request", "enterprise_id", "denial_request_id",
        postgresql_where=text("denial_request_id IS NOT NULL"),
    ),)

    enterprise_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(41), primary_key=True)
    stream_id: Mapped[str] = mapped_column(String(41))
    call_id: Mapped[UUID]

    denial_request_id: Mapped[UUID | None]
    denial_witness: Mapped[bytes | None] = mapped_column(LargeBinary)


class UsageCall(Base):
    """Reportable call metadata with attribution captured at the time of the call."""

    __tablename__ = "usage_calls"
    __table_args__ = (
        Index("ix_usage_calls_denial_request_ids", "denial_request_ids", postgresql_using="gin"),
        Index("ix_usage_calls_enterprise_request", "enterprise_id", "request_id",
              postgresql_where=text("request_id IS NOT NULL")),
        Index("ix_usage_calls_enterprise_started_call", "enterprise_id", "started_at", "call_id"),
        Index(
            "ix_usage_calls_enterprise_employee_started",
            "enterprise_id",
            "employee_id",
            "started_at",
        ),
        Index(
            "ix_usage_calls_enterprise_department_started",
            "enterprise_id",
            "department_id",
            "started_at",
        ),
    )

    enterprise_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[UUID | None]
    denial_request_ids: Mapped[list[UUID] | None] = mapped_column(ARRAY(Uuid).with_variant(JSON(), "sqlite"))
    queue_wait_ms: Mapped[int | None] = mapped_column(BigInteger)
    employee_id: Mapped[UUID]
    department_id: Mapped[UUID]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model_id: Mapped[str] = mapped_column(String(256))
    dispatched: Mapped[bool]
    status: Mapped[str]
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    error_category: Mapped[str | None]
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger)
    usage_status: Mapped[str]
    price_version: Mapped[str | None] = mapped_column(String(100))
    input_usd_per_million: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    output_usd_per_million: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(38, 14))

    @classmethod
    def denial_identity(cls):
        """Bind a retry receipt to the observed row, not future reuse of its ledger key.

        The lookup separately matches enterprise and call ID. Epoch and a structured
        tuple avoid session time zones or ambiguous concatenation. Denial attribution
        and original request identity are immutable once projected.
        """
        return func.public.usage_denial_witness(cls.__table__.table_valued())
