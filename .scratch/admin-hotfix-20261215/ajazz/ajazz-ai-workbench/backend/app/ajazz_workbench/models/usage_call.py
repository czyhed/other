from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class UsageCall(Base):
    """Reportable call metadata with attribution captured at the time of the call."""

    __tablename__ = "usage_calls"
    __table_args__ = (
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
