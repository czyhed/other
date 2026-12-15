"""Enterprise-wide roster operations for the explicitly provisioned admin only."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ajazz_admin.api.dependencies import DB, Admin, AdminError, AdminRoute, Writer
from ajazz_admin.contracts.roster import (
    CreateDepartment,
    CreateEmployee,
    Departments,
    DepartmentView,
    Employees,
    EmployeeView,
    UpdateEmployee,
)
from ajazz_admin.services import roster as roster_service

router = APIRouter(prefix="/api/admin", tags=["admin roster"], route_class=AdminRoute)


@router.get("/departments")
async def admin_departments(admin: Admin, db: DB) -> Departments:
    rows = await roster_service.list_departments(db, admin.policy.enterprise)
    return Departments(
        items=[DepartmentView(id=id, name=name, source=source) for id, name, source in rows]
    )


@router.post("/departments", status_code=201)
async def admin_create_department(
    data: CreateDepartment, request: Request, admin: Writer, db: DB
) -> DepartmentView:
    department_id = await roster_service.create_local_department(db, admin.policy.enterprise, data.name)
    if department_id is None:
        raise AdminError(409, "department_name_conflict")
    request.state.admin_object = department_id
    return DepartmentView(id=department_id, name=data.name, source="local")


def employee_view(entry: roster_service.EmployeeDetails) -> EmployeeView:
    return EmployeeView(
        id=entry.id,
        name=entry.name,
        status=entry.status,
        department_id=entry.department_id,
        department=entry.department_name,
        verification_status="verified" if entry.verified else "pending",
    )


@router.get("/employees")
async def admin_employees(
    admin: Admin,
    db: DB,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Employees:
    entries, total = await roster_service.list_employees(
        db, admin.policy.enterprise, page, page_size
    )
    return Employees(items=[employee_view(entry) for entry in entries], total=total)


@router.post(
    "/employees",
    status_code=201,
    responses={200: {"model": EmployeeView, "description": "Existing roster entry, unchanged"}},
)
async def admin_create_employee(
    data: CreateEmployee, request: Request, response: Response, admin: Writer, db: DB
) -> EmployeeView:
    registration = roster_service.Preregistration(data.stable_user_id, data.name, data.department_id)
    try:
        entry, created = await roster_service.preregister(db, admin.policy.enterprise, registration)
    except roster_service.TargetNotFound:
        raise AdminError(404, "not_found") from None
    except roster_service.InvalidRosterEntry:
        raise AdminError(422, "invalid_roster_entry") from None
    request.state.admin_object = entry.id
    response.status_code = 201 if created else 200
    return employee_view(entry)


@router.patch("/employees/{id}")
async def admin_update_employee(
    id: UUID, data: UpdateEmployee, request: Request, admin: Writer, db: DB
) -> EmployeeView:
    enterprise = admin.policy.enterprise

    def record_target(employee_id: UUID) -> None:
        request.state.admin_object = employee_id

    changes = roster_service.EmployeeChanges(department_id=data.department_id, status=data.status)
    try:
        entry = await roster_service.update_employee(db, enterprise, id, changes, on_target=record_target)
    except roster_service.TargetNotFound:
        raise AdminError(404, "not_found") from None
    return employee_view(entry)
