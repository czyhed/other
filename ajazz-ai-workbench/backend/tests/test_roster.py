"""Run against a migrated PostgreSQL database via ROSTER_TEST_DATABASE_URL."""

import asyncio
import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from ajazz_workbench.models import Base, Department, Employee, EmploymentStatus, EnterpriseIdentity
from ajazz_workbench.repositories import roster
from ajazz_workbench.repositories.roster import RosterEntry, find_employee_by_identity
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


def test_models_registered() -> None:
    assert {"departments", "employees", "enterprise_identities"} <= Base.metadata.tables.keys()


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    url = os.environ.get("ROSTER_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set ROSTER_TEST_DATABASE_URL to a migrated PostgreSQL test database")
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine) as session:
            yield session  # Closing rolls back all synthetic rows.
    finally:
        await engine.dispose()


@pytest.fixture
async def employees(session: AsyncSession) -> list[Employee]:
    departments = [
        Department(enterprise_id="corp-a", external_id="sales", name="甲企销售"),
        Department(enterprise_id="corp-a", external_id="service", name="甲企客服"),
        Department(enterprise_id="corp-b", external_id="sales", name="乙企销售"),
    ]
    session.add_all(departments)
    await session.flush()
    staff = [
        Employee(
            enterprise_id=dept.enterprise_id, department_id=dept.id, name="李明", status=status
        )
        for dept, status in zip(
            departments,
            [EmploymentStatus.ACTIVE, EmploymentStatus.DISABLED, EmploymentStatus.SUSPENDED],
            strict=True,
        )
    ]
    session.add_all(staff)
    await session.flush()
    return staff


async def test_lookup_by_complete_verified_key(session: AsyncSession, employees: list[Employee]):
    keys = [
        ("dingtalk", "corp-a", "user-1"),
        ("dingtalk", "corp-a", "user-2"),
        ("dingtalk", "corp-b", "user-1"),
        ("other", "corp-a", "user-1"),
    ]
    staff = [*employees, employees[1]]
    departments = ["甲企销售", "甲企客服", "乙企销售", "甲企客服"]
    for (provider, corp, user), employee in zip(keys, staff, strict=True):
        session.add(
            EnterpriseIdentity(
                provider=provider, enterprise_id=corp, stable_user_id=user, employee_id=employee.id
            )
        )
    await session.flush()

    for (provider, corp, user), employee, department in zip(keys, staff, departments, strict=True):
        entry = await find_employee_by_identity(
            session, provider=provider, enterprise_id=corp, stable_user_id=user
        )
        assert entry == RosterEntry(
            employee.id, "李明", employee.status, employee.department_id, department
        )

    for provider, corp, user in [("other", "corp-b", "user-1"), ("dingtalk", "corp-a", "unknown")]:
        assert (
            await find_employee_by_identity(
                session, provider=provider, enterprise_id=corp, stable_user_id=user
            )
            is None
        )

    # The binding survives a transfer and immediately reflects the current roster.
    employees[0].department_id = employees[1].department_id
    employees[0].status = EmploymentStatus.SUSPENDED
    await session.flush()
    assert await find_employee_by_identity(
        session, provider="dingtalk", enterprise_id="corp-a", stable_user_id="user-1"
    ) == RosterEntry(
        employees[0].id, "李明", EmploymentStatus.SUSPENDED, employees[1].department_id, "甲企客服",
        auth_generation=1,
    )


async def test_duplicate_department_external_id(session: AsyncSession, employees: list[Employee]):
    session.add(
        Department(enterprise_id=employees[0].enterprise_id, external_id="sales", name="重复")
    )
    with pytest.raises(IntegrityError) as error:
        await session.flush()
    assert error.value.orig.sqlstate == "23505"


async def test_duplicate_identity_cannot_bind_another_employee(
    session: AsyncSession, employees: list[Employee]
):
    key = {"provider": "dingtalk", "enterprise_id": "corp-a", "stable_user_id": "user-1"}
    await session.execute(insert(EnterpriseIdentity).values(**key, employee_id=employees[0].id))
    with pytest.raises(IntegrityError) as error:
        await session.execute(insert(EnterpriseIdentity).values(**key, employee_id=employees[1].id))
    assert error.value.orig.sqlstate == "23505"


@pytest.mark.parametrize("cross_enterprise", [False, True], ids=["missing", "other-enterprise"])
async def test_employee_requires_local_department(
    session: AsyncSession, employees: list[Employee], cross_enterprise: bool
):
    department_id = employees[2].department_id if cross_enterprise else uuid4()
    session.add(
        Employee(
            enterprise_id="corp-a",
            name="新员工",
            status=EmploymentStatus.ACTIVE,
            department_id=department_id,
        )
    )
    with pytest.raises(IntegrityError) as error:
        await session.flush()
    assert error.value.orig.sqlstate == "23503"


@pytest.mark.parametrize("cross_enterprise", [False, True], ids=["missing", "other-enterprise"])
async def test_identity_requires_local_employee(
    session: AsyncSession, employees: list[Employee], cross_enterprise: bool
):
    employee_id = employees[2].id if cross_enterprise else uuid4()
    session.add(
        EnterpriseIdentity(
            provider="dingtalk",
            enterprise_id="corp-a",
            stable_user_id="new-user",
            employee_id=employee_id,
        )
    )
    with pytest.raises(IntegrityError) as error:
        await session.flush()
    assert error.value.orig.sqlstate == "23503"


async def test_database_rejects_unknown_status(session: AsyncSession, employees: list[Employee]):
    with pytest.raises(IntegrityError) as error:
        await session.execute(
            insert(Employee).values(
                enterprise_id="corp-a",
                department_id=employees[0].department_id,
                name="李明",
                status="unknown",
            )
        )
    assert error.value.orig.sqlstate == "23514"


async def test_ensure_uses_enterprise_specific_pending_department_and_caller_transaction(session):
    async def add(corp, uid):
        entry, created = await roster.ensure_employee(
            session, enterprise_id=corp, stable_user_id=uid, name="同名员工"
        )
        assert created and entry.status == EmploymentStatus.ACTIVE and not entry.verified
        assert entry.department_name == "待分配"
        return entry

    first, second, other = (
        await add("corp-a", "1"),
        await add("corp-a", "2"),
        await add("corp-b", "1"),
    )
    assert first.department_id == second.department_id != other.department_id
    assert len({e.employee_id for e in (first, second, other)}) == 3
    await session.rollback()
    for model in (EnterpriseIdentity, Employee, Department):
        assert not (
            await session.execute(select(model).where(model.enterprise_id == "corp-a"))
        ).first()


@pytest.mark.parametrize("status", list(EmploymentStatus))
async def test_scan_only_confirms_specific_active_binding_and_only_once(session, employees, status):
    employee = employees[0]
    employee.status = status
    rows = [
        EnterpriseIdentity(
            provider="dingtalk", enterprise_id="corp-a", stable_user_id=uid, employee_id=employee.id
        )
        for uid in ("subject", "other")
    ]
    session.add_all(rows)
    await session.flush()
    key = {"enterprise_id": "corp-a", "stable_user_id": "subject", "name": "不覆盖"}
    entry, created = await roster.ensure_employee(session, **key, verified=True)
    assert not created and entry.employee_id == employee.id and entry.employee_name == "李明"
    assert entry.verified == (status == EmploymentStatus.ACTIVE)
    for binding in rows:
        await session.refresh(binding)
    assert rows[1].verified_at is None
    first_scan = rows[0].verified_at
    if entry.verified:
        assert first_scan is not None and first_scan.utcoffset().total_seconds() == 0
    else:
        assert first_scan is None
    for verified in (False, True):
        assert await roster.ensure_employee(session, **key, verified=verified) == (entry, False)
    await session.refresh(rows[0])
    assert rows[0].verified_at == first_scan


async def test_ensure_rejects_nonlocal_department(session, employees):
    with pytest.raises(ValueError):
        await roster.ensure_employee(
            session,
            enterprise_id="corp-a",
            stable_user_id="new",
            name="新人",
            department_id=employees[2].department_id,
        )


@pytest.mark.parametrize("admin", [False, True], ids=["two-scans", "scan-and-admin"])
async def test_concurrent_ensure_leaves_one_binding_and_no_orphan(session, admin):
    # Independent transactions on the explicitly opted-in disposable database.
    engine = session.bind
    corp = "concurrent-test-" + uuid4().hex
    dept = Department(enterprise_id=corp, external_id="team", name="原部门")
    session.add(dept)
    await session.flush()
    department_id = dept.id
    await session.commit()
    barrier = asyncio.Barrier(2)

    async def caller(is_admin):
        async with AsyncSession(engine) as db:
            await db.connection()  # Both callers own a separate PG connection before starting.
            await barrier.wait()
            result = await roster.ensure_employee(
                db,
                enterprise_id=corp,
                stable_user_id="verified",
                name="手工" if is_admin else "扫码",
                department_id=department_id if is_admin else None,
                verified=not is_admin,
            )
            await db.commit()
            return result

    try:
        outcomes = await asyncio.wait_for(asyncio.gather(caller(False), caller(admin)), 10)
        first, other = outcomes
        assert first[0].verified  # First caller is the scan, even if admin won the initial insert.
        assert first[0].employee_id == other[0].employee_id and first[1] != other[1]
        current = await roster.find_employee_by_identity(
            session, provider="dingtalk", enterprise_id=corp, stable_user_id="verified"
        )
        assert current == first[0]
        for model in (Employee, EnterpriseIdentity):
            assert (
                await session.scalar(
                    select(func.count()).select_from(model).where(model.enterprise_id == corp)
                )
                == 1
            )
        employee = await session.get(Employee, first[0].employee_id)
        employee.name, employee.status = "管理员维护", EmploymentStatus.DISABLED
        employee.department_id = department_id
        await session.flush()
        entry, created = await roster.ensure_employee(
            session, enterprise_id=corp, stable_user_id="verified", name="新钉钉姓名"
        )
        assert not created and entry == RosterEntry(
            employee.id, "管理员维护", EmploymentStatus.DISABLED, department_id, "原部门", True,
            auth_generation=1,
        )
    finally:
        await session.rollback()
        for model in (EnterpriseIdentity, Employee, Department):
            await session.execute(delete(model).where(model.enterprise_id == corp))
        await session.commit()
