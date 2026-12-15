"""A published version's bytes, audience and signature never change."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, LargeBinary, UniqueConstraint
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
