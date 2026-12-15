from uuid import UUID

from sqlalchemy import JSON, ForeignKeyConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class FirstLoginModelGroup(Base):
    """Durable first-verification decision; only selected defaults need replay."""

    __tablename__ = "first_login_model_groups"
    __table_args__ = (
        ForeignKeyConstraint(
            ["enterprise_id", "employee_id"],
            ["employees.enterprise_id", "employees.id"],
            name="fk_first_login_model_groups_employee",
            ondelete="CASCADE",
        ),
    )

    enterprise_id: Mapped[str] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID] = mapped_column(primary_key=True)
    group_id: Mapped[UUID]
    model_ids: Mapped[list[str]] = mapped_column(JSON)
    completed: Mapped[bool] = mapped_column(server_default="false")
