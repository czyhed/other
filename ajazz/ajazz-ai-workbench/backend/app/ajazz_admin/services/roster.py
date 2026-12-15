"""Administrative roster use cases, independent of HTTP.

Writes commit after the whole operation succeeds. The request session is closed
(and any uncommitted transaction rolled back) by its owner on exit.
"""

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from ajazz_workbench import audit_management
from ajazz_workbench.models import Department, Employee, EmploymentStatus
from ajazz_workbench.repositories import roster
from sqlalchemy.exc import NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_admin.repositories import roster as admin_roster


class TargetNotFound(Exception):
    """The employee or department does not exist in the enterprise."""


class InvalidRosterEntry(Exception):
    """The shared identity registration refused the candidate."""


@dataclass(frozen=True)
class Preregistration:
    stable_user_id: str
    name: str
    department_id: UUID | None = None


@dataclass(frozen=True)
class EmployeeChanges:
    department_id: UUID | None = None
    status: EmploymentStatus | None = None


@dataclass(frozen=True)
class EmployeeDetails:
    id: UUID
    name: str
    department_id: UUID
    department_name: str
    status: EmploymentStatus
    verified: bool


def _employee_details(employee: Employee, department: Department, verified: bool) -> EmployeeDetails:
    return EmployeeDetails(
        id=employee.id,
        name=employee.name,
        department_id=department.id,
        department_name=department.name,
        status=employee.status,
        verified=verified,
    )


_LOCAL_PREFIX = "local:department:"


def _department_source(external_id: str) -> str:
    if external_id == "local:unassigned":
        return "unassigned"
    if external_id.startswith(_LOCAL_PREFIX):
        return "local"
    # Verified DingTalk department IDs are positive decimal integers. Leave legacy keys unlabeled.
    if external_id.isascii() and external_id.isdecimal() and not external_id.startswith("0"):
        return "dingtalk"
    return "unknown"


async def list_departments(session: AsyncSession, enterprise: str) -> Sequence[tuple[UUID, str, str]]:
    rows = await admin_roster.list_departments(session, enterprise)
    return [(row.id, row.name, _department_source(row.external_id)) for row in rows]


async def create_local_department(session: AsyncSession, enterprise: str, name: str) -> UUID | None:
    # The enterprise/external ID constraint deduplicates concurrent creates without matching DingTalk names.
    external_id = _LOCAL_PREFIX + hashlib.sha256(name.casefold().encode()).hexdigest()
    department_id = await admin_roster.insert_department(session, enterprise, external_id, name)
    await session.commit()
    return department_id


async def list_employees(
    session: AsyncSession, enterprise: str, page: int, page_size: int
) -> tuple[list[EmployeeDetails], int]:
    rows, total = await admin_roster.list_employees(session, enterprise, page, page_size)
    return [_employee_details(*row) for row in rows], total


async def _target_department(
    session: AsyncSession, enterprise: str, department_id: UUID
) -> Department:
    department = await admin_roster.find_department(session, enterprise, department_id)
    if department is None:
        raise TargetNotFound
    return department


async def preregister(
    session: AsyncSession, enterprise: str, data: Preregistration
) -> tuple[EmployeeDetails, bool]:
    if data.department_id is not None:
        await _target_department(session, enterprise, data.department_id)
    # An admin supplies a candidate identity, never proof of membership.
    try:
        entry, created = await roster.ensure_employee(
            session,
            enterprise_id=enterprise,
            stable_user_id=data.stable_user_id,
            name=data.name,
            department_id=data.department_id,
            verified=False,
        )
    except ValueError:
        raise InvalidRosterEntry from None
    row = await admin_roster.get_employee(session, enterprise, entry.employee_id)
    result = _employee_details(*row)
    await audit_management.commit(session, result.id)
    return result, created


async def update_employee(
    session: AsyncSession,
    enterprise: str,
    employee_id: UUID,
    changes: EmployeeChanges,
    *,
    on_target: Callable[[UUID], None],
) -> EmployeeDetails:
    try:
        employee, department, verified = await admin_roster.get_employee(
            session, enterprise, employee_id, for_update=True
        )
    except NoResultFound:
        raise TargetNotFound from None
    # The caller may audit the resolved target even if a later change fails.
    on_target(employee.id)
    if changes.department_id is not None:
        department = await _target_department(session, enterprise, changes.department_id)
        employee.department_id = department.id
    if changes.status is not None:
        employee.status = changes.status
    result = _employee_details(employee, department, verified)
    await audit_management.commit(session, result.id)
    return result
