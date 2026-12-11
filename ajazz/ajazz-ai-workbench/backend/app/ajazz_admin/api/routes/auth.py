import asyncio
import secrets

from fastapi import APIRouter, Request, Response

from ajazz_admin.api.dependencies import (
    COOKIE,
    SESSION_TTL,
    Admin,
    AdminError,
    AdminRoute,
    Cache,
    Policy,
    Writer,
    digest,
    same_origin,
)
from ajazz_admin.contracts.auth import AdminSessionView, Credentials, Csrf
from ajazz_admin.provision import derive

router = APIRouter(prefix="/api/admin/auth", tags=["admin auth"], route_class=AdminRoute)

# Both counters are per deployment, not per submitted username. Reserve before doing a KDF.
# Atomic across workers, with expiry even if the worker disconnects during verification.
RATE_LIMIT = """
for i, key in ipairs(KEYS) do
    local n = redis.call('INCR', key)
    if n == 1 then redis.call('EXPIRE', key, 60) end
    if n > tonumber(ARGV[i]) then return 0 end
end
return 1
"""


@router.post("/login")
async def admin_login(
    data: Credentials, request: Request, response: Response, policy: Policy, cache: Cache
) -> Csrf:
    same_origin(request, policy)
    peer = request.client.host if request.client else "unknown"
    if not await cache.eval(
        RATE_LIMIT, 2, policy.prefix + ":ip:" + digest(peer), policy.prefix + ":all", 5, 30
    ):
        raise AdminError(429, "login_limited")
    value = await asyncio.to_thread(derive, data.password.get_secret_value(), policy.salt)
    if not (
        secrets.compare_digest(value, policy.verifier)
        and secrets.compare_digest(data.username.encode(), policy.username.encode())
    ):
        raise AdminError(401, "invalid_credentials")
    handle, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    if not await cache.set(policy.session_key(handle), csrf, ex=SESSION_TTL, nx=True):
        raise AdminError(503, "service_unavailable")
    request.state.admin_actor = policy.actor
    response.set_cookie(
        COOKIE, handle, max_age=SESSION_TTL, secure=True, httponly=True, samesite="strict", path="/"
    )
    return Csrf(csrf_token=csrf)


@router.get("/me")
async def admin_me(admin: Admin) -> AdminSessionView:
    return AdminSessionView(csrf_token=admin.csrf, role="superadmin")


@router.post("/logout", status_code=204)
async def admin_logout(admin: Writer, cache: Cache) -> Response:
    await cache.delete(admin.key)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
    return response
