from functools import partial
from typing import Annotated
from uuid import UUID

from ajazz_workbench import audit_management
from fastapi import APIRouter, Query, Request

from ajazz_admin.api.dependencies import (
    DB,
    AdminError,
    AdminRoute,
    AdminSession,
    Superadmin,
    SuperadminWriter,
)
from ajazz_admin.contracts.admin_accounts import (
    AccountCreate,
    AccountCredentialReset,
    AccountDingTalkChange,
    AccountPage,
    AccountStatusChange,
    AccountView,
)
from ajazz_admin.services.admin_accounts import (
    AccountError,
    AdminAccounts,
    ResetCredential,
    SetDingTalkBinding,
    SetEnabled,
)

router = APIRouter(prefix="/api/admin/accounts", tags=["admin accounts"], route_class=AdminRoute)


def _accounts(admin: AdminSession, db: DB) -> AdminAccounts:
    if not admin.policy.account_authority:
        raise AdminError(503, "admin_accounts_unavailable")
    return AdminAccounts(db, admin.policy.enterprise)


@router.get("")
async def list_admin_accounts(
    admin: Superadmin,
    db: DB,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AccountPage:
    rows, total = await _accounts(admin, db).page(page, page_size)
    return AccountPage(items=[AccountView.model_validate(row) for row in rows], total=total)


@router.post("", status_code=201)
async def create_admin_account(
    data: AccountCreate, request: Request, admin: SuperadminWriter, db: DB
) -> AccountView:
    try:
        row = await _accounts(admin, db).create(
            data.username, data.password.get_secret_value(), admin.policy.username
        )
    except AccountError as exc:
        raise AdminError(409, exc.code) from None
    request.state.admin_object = row.id
    return AccountView.model_validate(row)


async def _change(
    id: UUID,
    generation: int,
    change: SetEnabled | ResetCredential | SetDingTalkBinding,
    request: Request,
    admin: AdminSession,
    db: DB,
) -> AccountView:
    if record := audit_management.active_write.get():
        action = getattr(request.state, 'admin_action', record.action)
        audit_management.active_write.set(record.model_copy(update={'action': action, 'resource_id': id}))
    try:
        row = await _accounts(admin, db).change(
            id, generation, change, on_target=partial(setattr, request.state, "admin_object")
        )
    except AccountError as exc:
        raise AdminError(404 if exc.code == "account_not_found" else 409, exc.code) from None
    return AccountView.model_validate(row)


@router.patch("/{id}")
async def set_admin_account_status(
    id: UUID, data: AccountStatusChange, request: Request, admin: SuperadminWriter, db: DB
) -> AccountView:
    request.state.admin_action = "enable_admin_account" if data.enabled else "disable_admin_account"
    return await _change(id, data.expected_generation, SetEnabled(data.enabled), request, admin, db)


@router.post("/{id}/reset-credential")
async def reset_admin_account_credential(
    id: UUID, data: AccountCredentialReset, request: Request, admin: SuperadminWriter, db: DB
) -> AccountView:
    change = ResetCredential(data.password.get_secret_value())
    return await _change(id, data.expected_generation, change, request, admin, db)


@router.put("/{id}/dingtalk")
async def set_admin_account_dingtalk(
    id: UUID, data: AccountDingTalkChange, request: Request, admin: SuperadminWriter, db: DB
) -> AccountView:
    request.state.admin_action = (
        "unbind_admin_account_dingtalk"
        if data.stable_user_id is None
        else "bind_admin_account_dingtalk"
    )
    change = SetDingTalkBinding(data.stable_user_id)
    return await _change(id, data.expected_generation, change, request, admin, db)
