"""Enterprise-scoped roster queries in the caller's transaction."""

from collections.abc import Sequence
from uuid import UUID

from ajazz_workbench.models import Department, Employee, EnterpriseIdentity
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

type EmployeeRow = tuple[Employee, Department, bool]


async def list_departments(session: AsyncSession, enterprise: str) -> Sequence[Department]:
    rows = await session.scalars(
        select(Department)
        .where(Department.enterprise_id == enterprise)
        .order_by(Department.name, Department.id)
    )
    return rows.all()


async def insert_department(
    session: AsyncSession, enterprise: str, external_id: str, name: str
) -> UUID | None:
    return await session.scalar(
        insert(Department)
        .values(enterprise_id=enterprise, external_id=external_id, name=name)
        .on_conflict_do_nothing(index_elements=[Department.enterprise_id, Department.external_id])
        .returning(Department.id)
    )


async def find_department(
    session: AsyncSession, enterprise: str, department_id: UUID
) -> Department | None:
    return await session.scalar(
        select(Department).where(
            Department.enterprise_id == enterprise, Department.id == department_id
        )
    )


def _employee_rows(enterprise: str):
    # The composite FK joins both enterprise and department id. Scope the source too.
    # EXISTS preserves pagination/count even if several identities map to an employee.
    verified = (
        select(EnterpriseIdentity.employee_id)
        .where(
            EnterpriseIdentity.enterprise_id == Employee.enterprise_id,
            EnterpriseIdentity.employee_id == Employee.id,
            EnterpriseIdentity.provider == "dingtalk",
            EnterpriseIdentity.verified_at.is_not(None),
        )
        .exists()
    )
    return (
        select(Employee, Department, verified)
        .join(Department)
        .where(Employee.enterprise_id == enterprise, Department.enterprise_id == enterprise)
    )


async def list_employees(
    session: AsyncSession, enterprise: str, page: int, page_size: int
) -> tuple[Sequence[EmployeeRow], int]:
    query = _employee_rows(enterprise)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = await session.execute(
        query.order_by(Employee.name, Employee.id).offset((page - 1) * page_size).limit(page_size)
    )
    return [(employee, department, verified) for employee, department, verified in rows], total


async def get_employee(
    session: AsyncSession, enterprise: str, employee_id: UUID, *, for_update: bool = False
) -> EmployeeRow:
    """Raise NoResultFound for a missing or nonlocal employee; optionally lock only the employee."""
    if for_update:
        lock = (
            select(Employee.id)
            .where(Employee.enterprise_id == enterprise, Employee.id == employee_id)
            .with_for_update()
        )
        (await session.execute(lock)).scalar_one()
    # A transfer may have committed while the lock was waiting. Join in a fresh
    # statement instead of rechecking the old department join after that wait.
    query = _employee_rows(enterprise).where(Employee.id == employee_id)
    employee, department, verified = (await session.execute(query)).one()
    return employee, department, verified
