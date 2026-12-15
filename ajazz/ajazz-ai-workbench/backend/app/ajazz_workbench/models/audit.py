from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_category_time", "category", "created_at"),
        Index("ix_audit_actor_time", "actor_id", "created_at"),
        Index("ix_audit_resource_time", "resource_type", "resource_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    category: Mapped[str]
    action: Mapped[str]
    actor_id: Mapped[str]
    actor_role: Mapped[str]
    resource_type: Mapped[str]
    resource_id: Mapped[str | None]
    result: Mapped[str]
    detail_json: Mapped[dict] = mapped_column(JSONB)
    ip: Mapped[str | None]
    request_id: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ArchiveCheckpoint(Base):
    __tablename__ = "archive_checkpoints"
    month: Mapped[date] = mapped_column(primary_key=True)
    dataset_id: Mapped[UUID]
    batch: Mapped[str]


class ArchivePublication(Base):
    __tablename__ = "archive_publications"
    dataset_id: Mapped[UUID] = mapped_column(primary_key=True)
    month: Mapped[date] = mapped_column(primary_key=True)
    batch: Mapped[str] = mapped_column(primary_key=True)


class AuditReceipt(Base):
    __tablename__ = "audit_projection_receipts"
    enterprise_id: Mapped[str] = mapped_column(primary_key=True)
    event_id: Mapped[UUID] = mapped_column(primary_key=True)


class AuditOutbox(Base):
    __tablename__ = "audit_projection_outbox"
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    payload: Mapped[str]
