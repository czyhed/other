"""Ordinary admin authorization, independent of the employee roster."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class AdminAccount(Base):
    __tablename__ = "admin_accounts"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "username", name="uq_admin_account_username"),
        UniqueConstraint("enterprise_id", "stable_user_id", name="uq_admin_account_dingtalk"),
        CheckConstraint("generation >= 1", name="ck_admin_account_generation"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enterprise_id: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(128))
    verifier: Mapped[str] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(default=True)
    stable_user_id: Mapped[str | None] = mapped_column(String(256))
    generation: Mapped[int] = mapped_column(BigInteger, default=1)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
