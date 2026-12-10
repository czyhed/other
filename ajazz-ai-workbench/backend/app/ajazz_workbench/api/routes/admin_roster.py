"""Enterprise-wide roster operations for the explicitly provisioned admin only."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.api.routes.admin_auth import Admin, AdminError, AdminRoute, Writer
from ajazz_workbench.db import get_db_session
from ajazz_workbench.models import Department, Employee, EmploymentStatus, EnterpriseIdentity
from ajazz_workbench.repositories import roster

router = APIRouter(prefix="/api/admin", tags=["admin roster"], route_class=AdminRoute)
DB = Annotated[AsyncSession, Depends(get_db_session)]


class DepartmentView(BaseModel):
    id: UUID
    name: str


class Departments(BaseModel):
    items: list[DepartmentView]


class EmployeeView(BaseModel):
    id: UUID
    name: str
    department_id: UUID
    department: str
    status: EmploymentStatus
    verification_status: Literal["pending", "verified"]


class Employees(BaseModel):
    items: list[EmployeeView]
    total: int


class CreateEmployee(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stable_user_id: str = Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")
    name: str = Field(min_length=1, max_length=128)
    department_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def display_name(cls, value: str) -> str:
        name = value.strip()
        if not name or not name.isprintable():
            raise ValueError("Invalid display name")
        return name


class UpdateEmployee(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department_id: UUID | None = None
    status: EmploymentStatus | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Supply a department id or status")
        return self


@router.get("/departments")
async def admin_departments(admin: Admin, db: DB) -> Departments:
    rows = (
        await db.execute(
            select(Department.id, Department.name)
            .where(Department.enterprise_id == admin.policy.enterprise)
            .order_by(Department.name, Department.id)
        )
    ).mappings()
    return Departments(items=[DepartmentView(**row) for row in rows])


def employee_rows(enterprise: str):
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


def employee_view(employee: Employee, department: Department, verified: bool) -> EmployeeView:
    return EmployeeView(
        id=employee.id,
        name=employee.name,
        status=employee.status,
        department_id=department.id,
        department=department.name,
        verification_status="verified" if verified else "pending",
    )


@router.get("/employees")
async def admin_employees(
    admin: Admin,
    db: DB,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Employees:
    query = employee_rows(admin.policy.enterprise)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.execute(
        query.order_by(Employee.name, Employee.id).offset((page - 1) * page_size).limit(page_size)
    )
    return Employees(items=[employee_view(*row) for row in rows], total=total)


async def target_department(db: AsyncSession, enterprise: str, department_id: UUID) -> Department:
    target = await db.scalar(
        select(Department).where(
            Department.enterprise_id == enterprise, Department.id == department_id
        )
    )
    if target is None:
        raise AdminError(404, "not_found")
    return target


@router.post(
    "/employees",
    status_code=201,
    responses={200: {"model": EmployeeView, "description": "Existing roster entry, unchanged"}},
)
async def admin_create_employee(
    data: CreateEmployee, request: Request, response: Response, admin: Writer, db: DB
) -> EmployeeView:
    enterprise = admin.policy.enterprise
    if data.department_id is not None:
        await target_department(db, enterprise, data.department_id)
    # Admin supplies a candidate identity, never proof of membership. Only a trusted
    # workbench callback may promote a binding; pre-registration issues no employee grant.
    try:
        entry, created = await roster.ensure_employee(
            db,
            enterprise_id=enterprise,
            stable_user_id=data.stable_user_id,
            name=data.name,
            department_id=data.department_id,
            verified=False,
        )
    except ValueError:
        raise AdminError(422, "invalid_roster_entry") from None
    row = (
        await db.execute(employee_rows(enterprise).where(Employee.id == entry.employee_id))
    ).one()
    view = employee_view(*row)
    await db.commit()
    request.state.admin_object = entry.employee_id
    response.status_code = 201 if created else 200
    return view


@router.patch("/employees/{id}")
async def admin_update_employee(
    id: UUID, data: UpdateEmployee, request: Request, admin: Writer, db: DB
) -> EmployeeView:
    enterprise = admin.policy.enterprise
    row = (
        await db.execute(
            employee_rows(enterprise).where(Employee.id == id).with_for_update(of=Employee)
        )
    ).one_or_none()
    if row is None:
        raise AdminError(404, "not_found")
    employee, department, verified = row
    request.state.admin_object = employee.id
    if data.department_id is not None:
        department = await target_department(db, enterprise, data.department_id)
        employee.department_id = department.id
    if data.status is not None:
        employee.status = data.status
    view = employee_view(employee, department, verified)
    await db.commit()
    return view
