from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.models import Department, Employee, EmploymentStatus, EnterpriseIdentity


@dataclass(frozen=True)
class RosterEntry:
    employee_id: UUID
    employee_name: str
    status: EmploymentStatus
    department_id: UUID
    department_name: str
    verified: bool = False
    auth_generation: int = 0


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
        .where(
            EnterpriseIdentity.provider == provider,
            EnterpriseIdentity.enterprise_id == enterprise_id,
            EnterpriseIdentity.stable_user_id == stable_user_id,
        )
    )


async def find_employee_by_identity(
    session: AsyncSession, *, provider: str, enterprise_id: str, stable_user_id: str
) -> RosterEntry | None:
    """Read the exact binding, including pending identities and inactive employees."""
    row = (await session.execute(_lookup(provider, enterprise_id, stable_user_id))).one_or_none()
    return RosterEntry(*row) if row is not None else None


async def _department(session: AsyncSession, enterprise_id: str, department_id: UUID | None):
    lookup = select(Department.id, Department.name).where(Department.enterprise_id == enterprise_id)
    if department_id is not None:
        row = (await session.execute(lookup.where(Department.id == department_id))).one_or_none()
        if row is None:
            raise ValueError("Unknown enterprise department")
        return row

    # Reserved local identifier, not a remote DingTalk department ID or an authorization role.
    pending = "local:unassigned"
    lookup = lookup.where(Department.external_id == pending)
    row = (await session.execute(lookup)).one_or_none()
    if row is None:
        await session.execute(
            pg_insert(Department)
            .values(enterprise_id=enterprise_id, external_id=pending, name="待分配")
            .on_conflict_do_nothing(
                index_elements=[Department.enterprise_id, Department.external_id]
            )
        )
        row = (await session.execute(lookup)).one()
    return row


async def ensure_employee(
    session: AsyncSession,
    *,
    enterprise_id: str,
    stable_user_id: str,
    name: str,
    department_id: UUID | None = None,
    verified: bool = False,
) -> tuple[RosterEntry, bool]:
    """Pre-register or confirm a DingTalk binding; caller owns the READ COMMITTED transaction.

    Only a server-verified employee OAuth callback may set verified=True. For an existing
    employee, the only permissible write is the first verification of this exact binding.
    """
    key = {"provider": "dingtalk", "enterprise_id": enterprise_id, "stable_user_id": stable_user_id}
    lookup = _lookup(**key).with_for_update(of=(Employee, EnterpriseIdentity))
    row = (await session.execute(lookup)).one_or_none()
    if row is None:
        created = await _try_create(session, key, name, department_id, verified)
        if created is not None:
            return created, True
        row = (await session.execute(lookup)).one()  # Read the committed winner after conflict.

    entry = RosterEntry(*row)
    if verified and entry.status == EmploymentStatus.ACTIVE and not entry.verified:
        await session.execute(
            update(EnterpriseIdentity).filter_by(**key).values(verified_at=func.now())
        )
        entry = replace(entry, verified=True)
    return entry, False


async def _try_create(
    session: AsyncSession,
    key: dict[str, str],
    name: str,
    department_id: UUID | None,
    verified: bool,
) -> RosterEntry | None:
    enterprise_id = key["enterprise_id"]
    async with session.begin_nested() as attempt:
        dept_id, dept_name = await _department(session, enterprise_id, department_id)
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
                employee_id, name, EmploymentStatus.ACTIVE, dept_id, dept_name, verified
            )
        await attempt.rollback()
        return None
