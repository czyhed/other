from dataclasses import dataclass, field, replace
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.dingtalk import VerifiedDepartment
from ajazz_workbench.models import (
    Department,
    Employee,
    EmploymentStatus,
    EnterpriseIdentity,
    FirstLoginModelGroup,
)


@dataclass(frozen=True)
class RosterEntry:
    employee_id: UUID
    employee_name: str
    status: EmploymentStatus
    department_id: UUID
    department_name: str
    verified: bool = False
    auth_generation: int = 0
    has_first_login_selection: bool = field(default=False, kw_only=True)
    # Only a transition in the caller's current transaction, not part of the roster view.
    first_verified_now: bool = field(default=False, compare=False, repr=False)


_UNASSIGNED = "local:unassigned"  # Reserved local identifier, never a DingTalk department ID.


def _binding(provider: str, enterprise_id: str, stable_user_id: str):
    return (
        EnterpriseIdentity.provider == provider,
        EnterpriseIdentity.enterprise_id == enterprise_id,
        EnterpriseIdentity.stable_user_id == stable_user_id,
    )


def _lookup(provider: str, enterprise_id: str, stable_user_id: str):
    return (
        select(
            Employee.id,
            Employee.name,
            Employee.status,
            Department.id,
            Department.name,
            EnterpriseIdentity.verified_at.is_not(None),
            Employee.auth_generation,
        )
        .select_from(EnterpriseIdentity)
        .join(Employee)
        .join(Department)
        .where(*_binding(provider, enterprise_id, stable_user_id))
    )


def _first_login_selection_exists(enterprise_id, employee_id):
    # Pending and completed selections both rule out implicit inheritance.
    return select(FirstLoginModelGroup.employee_id).where(
        FirstLoginModelGroup.enterprise_id == enterprise_id,
        FirstLoginModelGroup.employee_id == employee_id,
    ).exists()


async def first_login_group_id(
    session: AsyncSession, enterprise_id: str, employee_id: UUID
) -> UUID | None:
    query = select(FirstLoginModelGroup.group_id).filter_by(
        enterprise_id=enterprise_id, employee_id=employee_id
    )
    return (await session.execute(query)).scalar_one_or_none()


async def read_first_login_checkpoint(
    session: AsyncSession, enterprise_id: str, employee_id: UUID
) -> FirstLoginModelGroup | None:
    query = select(FirstLoginModelGroup).filter_by(enterprise_id=enterprise_id, employee_id=employee_id)
    return (await session.execute(query)).scalar_one_or_none()


async def record_first_login_checkpoint(
    session: AsyncSession, enterprise_id: str, employee_id: UUID, group_id: UUID, model_ids: list[str]
) -> None:
    await session.execute(
        insert(FirstLoginModelGroup).values(
            enterprise_id=enterprise_id,
            employee_id=employee_id,
            group_id=group_id,
            model_ids=model_ids,
        )
    )


async def complete_first_login_checkpoint(
    session: AsyncSession, enterprise_id: str, employee_id: UUID
) -> None:
    await session.execute(
        update(FirstLoginModelGroup)
        .where(
            FirstLoginModelGroup.enterprise_id == enterprise_id,
            FirstLoginModelGroup.employee_id == employee_id,
            FirstLoginModelGroup.completed.is_(False),
        )
        .values(completed=True)
    )


async def find_employee_by_identity(
    session: AsyncSession, *, provider: str, enterprise_id: str, stable_user_id: str
) -> RosterEntry | None:
    """Read the exact binding, including pending identities and inactive employees."""
    query = _lookup(provider, enterprise_id, stable_user_id).add_columns(
        _first_login_selection_exists(enterprise_id, Employee.id)
    )
    row = (await session.execute(query)).one_or_none()
    if row is None:
        return None
    *fields, selected = row
    return RosterEntry(*fields, has_first_login_selection=selected)


async def _sync_department_name(
    session: AsyncSession, enterprise_id: str, department: VerifiedDepartment
) -> None:
    await session.execute(
        update(Department)
        .where(
            Department.enterprise_id == enterprise_id,
            Department.external_id == department.external_id,
            Department.name != department.name,
        )
        .values(name=department.name)
    )


async def _department(
    session: AsyncSession,
    enterprise_id: str,
    department_id: UUID | None,
    verified_department: VerifiedDepartment | None = None,
):
    lookup = select(Department.id, Department.name).where(Department.enterprise_id == enterprise_id)
    if department_id is not None:
        row = (await session.execute(lookup.where(Department.id == department_id))).one_or_none()
        if row is None:
            raise ValueError("Unknown enterprise department")
        return row

    external_id = verified_department.external_id if verified_department else _UNASSIGNED
    department_name = verified_department.name if verified_department else "待分配"
    lookup = lookup.where(Department.external_id == external_id)
    row = (await session.execute(lookup)).one_or_none()
    if row is None:
        await session.execute(
            pg_insert(Department)
            .values(enterprise_id=enterprise_id, external_id=external_id, name=department_name)
            .on_conflict_do_nothing(
                index_elements=[Department.enterprise_id, Department.external_id]
            )
        )
        row = (await session.execute(lookup)).one()
    if verified_department is not None and row.name != department_name:
        await _sync_department_name(session, enterprise_id, verified_department)
        return row.id, department_name
    return row


async def ensure_employee(
    session: AsyncSession,
    *,
    enterprise_id: str,
    stable_user_id: str,
    name: str,
    department_id: UUID | None = None,
    verified: bool = False,
    verified_department: VerifiedDepartment | None = None,
) -> tuple[RosterEntry, bool]:
    """Pre-register or confirm a DingTalk binding; caller owns the READ COMMITTED transaction.

    Only the server-verified employee OAuth callback may set verified=True or supply
    its verified_department. An existing active employee can be verified and have a
    pending department filled, but their name and any explicit department stay unchanged.
    """
    key = {"provider": "dingtalk", "enterprise_id": enterprise_id, "stable_user_id": stable_user_id}
    lock = (
        select(Employee.id)
        .select_from(EnterpriseIdentity)
        .join(Employee)
        .where(*_binding(**key))
        .with_for_update(of=(Employee, EnterpriseIdentity))
    )
    if (await session.execute(lock)).scalar_one_or_none() is None:
        created = await _try_create(
            session, key, name, department_id, verified, verified_department if verified else None
        )
        if created is not None:
            return created, True
        (await session.execute(lock)).scalar_one()  # Lock the committed winner after conflict.

    # Read the department in a fresh statement after any wait for an admin transfer.
    lookup = _lookup(**key).add_columns(Department.external_id)
    *fields, external_id = (await session.execute(lookup)).one()
    entry = RosterEntry(*fields)
    if verified and entry.status == EmploymentStatus.ACTIVE:
        if not entry.verified:
            await session.execute(
                update(EnterpriseIdentity).filter_by(**key).values(verified_at=func.now())
            )
            entry = replace(entry, verified=True, first_verified_now=True)
        if external_id == _UNASSIGNED and verified_department is not None:
            dept_id, dept_name = await _department(session, enterprise_id, None, verified_department)
            await session.execute(
                update(Employee).where(Employee.id == entry.employee_id).values(department_id=dept_id)
            )
            entry = replace(entry, department_id=dept_id, department_name=dept_name)
        elif verified_department is not None:
            # A manual transfer takes precedence. Only refresh an existing directory mapping.
            await _sync_department_name(session, enterprise_id, verified_department)
            if external_id == verified_department.external_id:
                entry = replace(entry, department_name=verified_department.name)
    return entry, False


async def _try_create(
    session: AsyncSession,
    key: dict[str, str],
    name: str,
    department_id: UUID | None,
    verified: bool,
    verified_department: VerifiedDepartment | None,
) -> RosterEntry | None:
    enterprise_id = key["enterprise_id"]
    async with session.begin_nested() as attempt:
        dept_id, dept_name = await _department(
            session, enterprise_id, department_id, verified_department
        )
        employee_id = (
            await session.execute(
                insert(Employee)
                .values(
                    enterprise_id=enterprise_id,
                    department_id=dept_id,
                    name=name,
                    status=EmploymentStatus.ACTIVE,
                )
                .returning(Employee.id)
            )
        ).scalar_one()
        # The identity primary key serializes competing inserts from either entry point.
        # ON CONFLICT waits for the winner; the loser's speculative employee must not survive.
        bound = await session.execute(
            pg_insert(EnterpriseIdentity)
            .values(
                **key,
                employee_id=employee_id,
                verified_at=func.now() if verified else None,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    EnterpriseIdentity.provider,
                    EnterpriseIdentity.enterprise_id,
                    EnterpriseIdentity.stable_user_id,
                ]
            )
            .returning(EnterpriseIdentity.employee_id)
        )
        if bound.scalar_one_or_none() is not None:
            return RosterEntry(
                employee_id, name, EmploymentStatus.ACTIVE, dept_id, dept_name, verified,
                first_verified_now=verified,
            )
        await attempt.rollback()
        return None
