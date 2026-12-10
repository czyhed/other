from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Enum, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ajazz_workbench.models.base import Base


class EmploymentStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    SUSPENDED = "suspended"


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "external_id", name="uq_departments_enterprise_external"),
        UniqueConstraint("enterprise_id", "id", name="uq_departments_enterprise_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enterprise_id: Mapped[str]
    external_id: Mapped[str]
    name: Mapped[str]


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id", name="uq_employees_enterprise_id"),
        ForeignKeyConstraint(
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
            name="fk_employees_enterprise_department",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enterprise_id: Mapped[str]
    department_id: Mapped[UUID]
    name: Mapped[str]
    auth_generation: Mapped[int] = mapped_column(server_default="0")
    status: Mapped[EmploymentStatus] = mapped_column(
        Enum(
            EmploymentStatus,
            values_callable=lambda members: [member.value for member in members],
            native_enum=False,
            create_constraint=True,
            name="ck_employees_status",
        )
    )


class EnterpriseIdentity(Base):
    __tablename__ = "enterprise_identities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["enterprise_id", "employee_id"],
            ["employees.enterprise_id", "employees.id"],
            name="fk_identities_enterprise_employee",
        ),
    )

    provider: Mapped[str] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str] = mapped_column(primary_key=True)
    stable_user_id: Mapped[str] = mapped_column(primary_key=True)
    employee_id: Mapped[UUID]
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
