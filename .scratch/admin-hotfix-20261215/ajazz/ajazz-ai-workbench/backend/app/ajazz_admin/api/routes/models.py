"""Public admin model access contract; never expose private deployment settings."""

from functools import partial
from uuid import UUID

from ajazz_workbench.contracts.model_access import ModelGroup, ModelGroupCreate
from ajazz_workbench.repositories.model_access import ModelAccessUnavailable
from fastapi import APIRouter, Request

from ajazz_admin.api.dependencies import (
    DB,
    Admin,
    AdminError,
    AdminRoute,
    Cache,
    Config,
    Writer,
)
from ajazz_admin.contracts.model_access import (
    AdminCatalog,
    DepartmentModelAccess,
    DepartmentModelAccessWrite,
    EmployeeModelAccess,
    EmployeeModelAccessWrite,
    FirstLoginDefault,
    FirstLoginDefaultWrite,
    ModelGroups,
    _ErrorResponse,
)
from ajazz_admin.repositories.model_access import (
    ModelAccessConflict,
    ModelGroupConflict,
    ModelGroupLimitReached,
)
from ajazz_admin.services.model_access import (
    AdminModelAccess,
    DepartmentRuleUnavailable,
    ModelsNotApproved,
    ModelsOutsideDepartment,
    WritesDisabled,
)
from ajazz_admin.services.roster import TargetNotFound

router = APIRouter(
    prefix="/api/admin",
    tags=["admin models"],
    route_class=AdminRoute,
    responses={
        401: {"model": _ErrorResponse, "description": "Not authenticated"},
        503: {
            "model": _ErrorResponse,
            "description": "Model access unavailable or writes disabled",
        },
    },
)
_NOT_FOUND = {"model": _ErrorResponse, "description": "No such target in this enterprise"}
_READ_ERRORS = {
    404: _NOT_FOUND,
    422: {"model": _ErrorResponse, "description": "Invalid target identifier"},
}
_WRITE_ERRORS = {
    403: {"model": _ErrorResponse, "description": "Invalid Origin or CSRF token"},
    404: _NOT_FOUND,
    409: {"model": _ErrorResponse, "description": "Stale policy revision or department"},
    422: {"model": _ErrorResponse, "description": "Malformed or inadmissible model access change"},
}


def _admin_error(exc: Exception) -> AdminError:
    status, code = {
        TargetNotFound: (404, "not_found"),
        ModelAccessConflict: (409, "model_access_conflict"),
        ModelGroupConflict: (409, "model_group_conflict"),
        ModelGroupLimitReached: (409, "model_group_limit_reached"),
        ModelAccessUnavailable: (503, "model_access_unavailable"),
        WritesDisabled: (503, "model_access_writes_disabled"),
        ModelsNotApproved: (422, "model_not_approved"),
        ModelsOutsideDepartment: (422, "model_outside_department"),
        DepartmentRuleUnavailable: (422, "department_rule_unavailable"),
    }[type(exc)]
    return AdminError(status, code)


@router.get("/models")
async def admin_models(admin: Admin, db: DB, cache: Cache, config: Config) -> AdminCatalog:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        return await access.catalog()
    except ModelAccessUnavailable as exc:
        raise _admin_error(exc) from None


@router.get("/model-groups")
async def admin_model_groups(admin: Admin, db: DB, cache: Cache, config: Config) -> ModelGroups:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        return ModelGroups(items=await access.list_groups())
    except ModelAccessUnavailable as exc:
        raise _admin_error(exc) from None


@router.post(
    "/model-groups",
    status_code=201,
    responses={
        403: _WRITE_ERRORS[403],
        409: {
            "model": _ErrorResponse,
            "description": "Duplicate group name or group limit reached",
        },
        422: _WRITE_ERRORS[422],
    },
)
async def admin_create_model_group(
    data: ModelGroupCreate, request: Request, admin: Writer, db: DB, cache: Cache, config: Config
) -> ModelGroup:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        group = await access.create_group(data)
    except (
        ModelAccessUnavailable,
        ModelGroupConflict,
        ModelGroupLimitReached,
        WritesDisabled,
        ModelsNotApproved,
    ) as exc:
        raise _admin_error(exc) from None
    request.state.admin_object = group.id
    return group


@router.get("/model-groups/first-login-default")
async def admin_first_login_default(admin: Admin, db: DB, cache: Cache, config: Config) -> FirstLoginDefault:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        return await access.first_login_default()
    except ModelAccessUnavailable as exc:
        raise _admin_error(exc) from None


@router.put("/model-groups/first-login-default", responses=_WRITE_ERRORS)
async def admin_save_first_login_default(
    data: FirstLoginDefaultWrite, request: Request, admin: Writer, db: DB, cache: Cache, config: Config
) -> FirstLoginDefault:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        saved = await access.save_first_login_default(data, admin.actor)
    except (TargetNotFound, ModelAccessConflict, ModelAccessUnavailable, WritesDisabled, ModelsNotApproved) as exc:
        raise _admin_error(exc) from None
    request.state.admin_object = saved.model_group_id or "first-login-default"
    return saved


@router.get("/departments/{id}/model-access", responses=_READ_ERRORS)
async def admin_department_model_access(
    id: UUID, admin: Admin, db: DB, cache: Cache, config: Config
) -> DepartmentModelAccess:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        return await access.department(id)
    except (TargetNotFound, ModelAccessUnavailable) as exc:
        raise _admin_error(exc) from None


@router.put("/departments/{id}/model-access", responses=_WRITE_ERRORS)
async def admin_save_department_model_access(
    id: UUID,
    data: DepartmentModelAccessWrite,
    request: Request,
    admin: Writer,
    db: DB,
    cache: Cache,
    config: Config,
) -> DepartmentModelAccess:
    access = AdminModelAccess(
        db,
        cache,
        config,
        admin.policy.enterprise,
        on_target=partial(setattr, request.state, "admin_object"),
    )
    try:
        return await access.department(id, write=data, actor=admin.actor)
    except (
        TargetNotFound,
        ModelAccessConflict,
        ModelAccessUnavailable,
        WritesDisabled,
        ModelsNotApproved,
        DepartmentRuleUnavailable,
    ) as exc:
        raise _admin_error(exc) from None


@router.get("/employees/{id}/model-access", responses=_READ_ERRORS)
async def admin_employee_model_access(
    id: UUID, admin: Admin, db: DB, cache: Cache, config: Config
) -> EmployeeModelAccess:
    access = AdminModelAccess(db, cache, config, admin.policy.enterprise)
    try:
        return await access.employee(id)
    except (TargetNotFound, ModelAccessUnavailable) as exc:
        raise _admin_error(exc) from None


@router.put("/employees/{id}/model-access", responses=_WRITE_ERRORS)
async def admin_save_employee_model_access(
    id: UUID,
    data: EmployeeModelAccessWrite,
    request: Request,
    admin: Writer,
    db: DB,
    cache: Cache,
    config: Config,
) -> EmployeeModelAccess:
    access = AdminModelAccess(
        db,
        cache,
        config,
        admin.policy.enterprise,
        on_target=partial(setattr, request.state, "admin_object"),
    )
    try:
        return await access.employee(id, write=data, actor=admin.actor)
    except (
        TargetNotFound,
        ModelAccessConflict,
        ModelAccessUnavailable,
        WritesDisabled,
        ModelsNotApproved,
        ModelsOutsideDepartment,
    ) as exc:
        raise _admin_error(exc) from None
