"""A published version's bytes, audience and signature never change."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class CompanySkillRelease(Base):
    __tablename__ = "company_skill_releases"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "skill_name", "version", name="uq_company_skill_version"),
        CheckConstraint("status IN ('published','withdrawn')", name="ck_company_skill_status"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enterprise_id: Mapped[str]
    skill_name: Mapped[str]
    description: Mapped[str]
    version: Mapped[str]
    department_ids: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(default="published")
    sha256: Mapped[str]
    signature: Mapped[str]
    signing_key_id: Mapped[str]
    public_key: Mapped[str]
    size_bytes: Mapped[int]
    content: Mapped[bytes] = mapped_column(LargeBinary)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class CompanySkillSubmission(Base):
    __tablename__ = "company_skill_submissions"
    __table_args__ = (
        Index("ix_skill_submission_owner", "enterprise_id", "employee_id", "submitted_at"),
        CheckConstraint("status IN ('pending','published','rejected','withdrawn')"),
        CheckConstraint("(status = 'pending') = (content IS NOT NULL)"),
        CheckConstraint("(status IN ('published','withdrawn')) = (release_id IS NOT NULL)"),
        CheckConstraint("(status = 'rejected') = (rejection_reason IS NOT NULL)"),
        CheckConstraint(
            "release_id IS NULL OR (content_passed IS TRUE AND security_passed IS TRUE)"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enterprise_id: Mapped[str]
    employee_id: Mapped[UUID | None]
    submitter: Mapped[str]
    skill_name: Mapped[str]
    description: Mapped[str]
    version: Mapped[str]
    sha256: Mapped[str]
    size_bytes: Mapped[int]
    content: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(default="pending")
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    content_passed: Mapped[bool | None]
    content_reviewer: Mapped[str | None]
    security_passed: Mapped[bool | None]
    security_reviewer: Mapped[str | None]
    rejection_reason: Mapped[str | None]
    release_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("company_skill_releases.id"), unique=True
    )
