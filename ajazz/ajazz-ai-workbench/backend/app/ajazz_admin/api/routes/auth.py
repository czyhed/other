import secrets

from ajazz_workbench.audit import observe
from fastapi import APIRouter, Request, Response

from ajazz_admin.api.dependencies import (
    COOKIE,
    DB,
    Admin,
    AdminError,
    AdminRoute,
    Cache,
    Policy,
    Writer,
    cancel_admin_scan,
    issue_session,
    limit_login,
    same_origin,
)
from ajazz_admin.contracts.auth import AdminSessionView, Credentials, Csrf
from ajazz_admin.services.admin_accounts import AdminAccounts, matches

router = APIRouter(prefix="/api/admin/auth", tags=["admin auth"], route_class=AdminRoute)


@router.post("/login")
async def admin_login(
    data: Credentials, request: Request, response: Response, policy: Policy, cache: Cache, db: DB
) -> Csrf:
    request.state.login_audit = cache, policy.enterprise
    same_origin(request, policy)
    await limit_login(request, cache, policy.prefix)
    secret = data.password.get_secret_value()
    recovery = secrets.compare_digest(data.username.encode(), policy.username.encode())
    authorization = None
    if policy.account_authority and not recovery:
        authorization = await AdminAccounts(db, policy.enterprise).authenticate(
            data.username, secret, policy.salt, policy.verifier
        )
        valid = authorization is not None
    else:
        valid = await matches(secret, policy.salt, policy.verifier) and recovery
    if not valid:
        raise AdminError(401, "invalid_credentials")
    await cancel_admin_scan(request, policy, cache)
    csrf = await issue_session(request, response, policy, cache, authorization)
    return Csrf(csrf_token=csrf)


@router.get("/me")
async def admin_me(admin: Admin) -> AdminSessionView:
    return AdminSessionView(csrf_token=admin.csrf, role=admin.role)


@router.post("/logout", status_code=204)
async def admin_logout(request: Request, admin: Writer, cache: Cache) -> Response:
    await cancel_admin_scan(request, admin.policy, cache)
    await cache.delete(admin.key)
    await observe(cache, request, admin.policy.enterprise, "logout", **admin.audit_identity)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
    return response
