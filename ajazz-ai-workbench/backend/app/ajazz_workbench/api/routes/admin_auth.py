"""Only the deployment-bound superuser can enter the admin domain. No employee fallback."""

import asyncio
import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from ajazz_workbench.admin_password import FORMAT, derive
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import Settings, get_settings

COOKIE = "__Host-admin-session"
SESSION_TTL = 30 * 60
HANDLE = re.compile(r"[A-Za-z0-9_-]{43}")
# Use the server's configured logger rather than relying on the root INFO level.
AUDIT = logging.getLogger("uvicorn.error.admin.audit")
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


class AdminError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code


class AdminRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await handler(request)
            except AdminError as exc:
                response = JSONResponse({"error": {"code": exc.code}}, exc.status)
            except (RequestValidationError, HTTPException):
                response = JSONResponse({"error": {"code": "invalid_request"}}, 422)
            except (RedisError, SQLAlchemyError):
                # SQL parameters, Redis keys, upstream errors and validation inputs are private.
                response = JSONResponse({"error": {"code": "service_unavailable"}}, 503)
            except Exception as exc:  # noqa: BLE001 -- report code location, not exception data.
                site = "handler"
                frame = exc.__traceback__
                while frame is not None:
                    module = frame.tb_frame.f_globals.get("__name__", "")
                    if module.startswith("ajazz_workbench."):
                        site = f"{module}:{frame.tb_lineno}"
                    frame = frame.tb_next
                AUDIT.error(
                    "admin_fault route=%s site=%s kind=%s", self.name, site, type(exc).__name__
                )
                response = JSONResponse({"error": {"code": "internal_error"}}, 500)
            response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            if request.method != "GET":
                AUDIT.info(
                    "time=%s actor=%s action=%s object=%s result=%s",
                    datetime.now(UTC).isoformat(),
                    getattr(request.state, "admin_actor", "-"),
                    self.name,
                    getattr(request.state, "admin_object", "-"),
                    response.status_code,
                )
            return response

        return handle


class AdminAccessFilter(logging.Filter):
    """Even rejected admin URLs can contain a credential or an arbitrary path segment."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            peer, method, path, version, status = args
            if "/api/admin/" in path:
                record.args = peer, method, "/api/admin/[redacted]", version, status
        return True


admin_access_filter = AdminAccessFilter()


def protect_admin_access_logs() -> None:
    logging.getLogger("uvicorn.access").addFilter(admin_access_filter)


router = APIRouter(prefix="/api/admin/auth", tags=["admin auth"], route_class=AdminRoute)
Config = Annotated[Settings, Depends(get_settings)]
Cache = Annotated[Redis, Depends(get_redis_client)]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class AdminPolicy:
    enterprise: str
    origin: str
    username: str
    salt: bytes
    verifier: bytes
    actor: str
    prefix: str

    def session_key(self, cookie: str) -> str:
        return self.prefix + ":session:" + digest(cookie)


def current_policy(cfg: Config) -> AdminPolicy:
    encoded = cfg.admin_superuser_password_hash.get_secret_value()
    match = FORMAT.fullmatch(encoded)
    username, enterprise, origin = (
        cfg.admin_superuser_username,
        cfg.admin_enterprise_id,
        cfg.admin_origin,
    )
    if not (
        match
        and 1 <= len(username) <= 128
        and username.strip() == username
        and enterprise.strip()
        and enterprise.strip() == enterprise == cfg.dingtalk_corp_id
        and re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin)
    ):
        raise AdminError(503, "admin_not_configured")
    # Rotating any binding means prior cookies no longer address a live session.
    binding = digest(json.dumps([enterprise, origin, username, encoded]))
    actor = str(uuid5(NAMESPACE_URL, json.dumps(["admin:superuser", enterprise, username])))
    return AdminPolicy(
        enterprise,
        origin,
        username,
        bytes.fromhex(match[1]),
        bytes.fromhex(match[2]),
        actor,
        f"admin:auth:v1:{{{binding}}}",
    )


Policy = Annotated[AdminPolicy, Depends(current_policy)]


def same_origin(request: Request, policy: AdminPolicy) -> None:
    if request.headers.getlist("origin") != [policy.origin]:
        raise AdminError(403, "invalid_origin")


@dataclass(frozen=True, repr=False)
class AdminSession:
    policy: AdminPolicy
    key: str
    csrf: str


async def current_admin(request: Request, policy: Policy, cache: Cache) -> AdminSession:
    handle = request.cookies.get(COOKIE, "")
    if not HANDLE.fullmatch(handle):
        raise AdminError(401, "not_authenticated")
    key = policy.session_key(handle)
    csrf = await cache.get(key)
    if not isinstance(csrf, str) or not HANDLE.fullmatch(csrf):
        raise AdminError(401, "not_authenticated")
    request.state.admin_actor = policy.actor
    return AdminSession(policy, key, csrf)


Admin = Annotated[AdminSession, Depends(current_admin)]


def writable_admin(request: Request, admin: Admin) -> AdminSession:
    same_origin(request, admin.policy)
    tokens = request.headers.getlist("x-csrf-token")
    if (
        len(tokens) != 1
        or not HANDLE.fullmatch(tokens[0])
        or not secrets.compare_digest(tokens[0], admin.csrf)
    ):
        raise AdminError(403, "invalid_csrf")
    return admin


Writer = Annotated[AdminSession, Depends(writable_admin)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=256)


class Csrf(BaseModel):
    csrf_token: str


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
async def admin_me(admin: Admin) -> Csrf:
    return Csrf(csrf_token=admin.csrf)


@router.post("/logout", status_code=204)
async def admin_logout(admin: Writer, cache: Cache) -> Response:
    await cache.delete(admin.key)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
    return response
