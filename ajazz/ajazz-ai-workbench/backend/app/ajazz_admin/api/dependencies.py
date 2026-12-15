"""Recheck admin authorization independently of employee identity on every request."""

import hashlib
import json
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from ajazz_workbench import audit_management
from ajazz_workbench.audit import AuditSettings, observe, stage
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.db import get_db_session
from fastapi import Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from ajazz_admin.provision import FORMAT
from ajazz_admin.services.admin_accounts import AdminAccounts, Authorization
from ajazz_admin.services.dingtalk_login import AdminDingTalk

COOKIE = "__Host-admin-session"
BROWSER_COOKIE = "__Host-ajazz_admin_dingtalk"
SESSION_TTL = 30 * 60
HANDLE = re.compile(r"[A-Za-z0-9_-]{43}")
# Use the server's configured logger rather than relying on the root INFO level.
AUDIT = logging.getLogger("uvicorn.error.admin.audit")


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
                request.state.known_skill_failure = exc.code == "skill_signing_not_configured"
                response = JSONResponse({"error": {"code": exc.code}}, exc.status)
            except (RequestValidationError, HTTPException):
                response = JSONResponse({"error": {"code": "invalid_request"}}, 422)
            except (RedisError, SQLAlchemyError) as exc:
                request.state.known_skill_failure = isinstance(exc, audit_management.AbortedSkillWrite)
                # SQL parameters, Redis keys, upstream errors and validation inputs are private.
                response = JSONResponse({"error": {"code": "service_unavailable"}}, 503)
            except Exception as exc:  # noqa: BLE001 -- report code location, not exception data.
                site = "handler"
                frame = exc.__traceback__
                while frame is not None:
                    module = frame.tb_frame.f_globals.get("__name__", "")
                    if module.startswith(("ajazz_admin.", "ajazz_workbench.")):
                        site = f"{module}:{frame.tb_lineno}"
                    frame = frame.tb_next
                AUDIT.error(
                    "admin_fault route=%s site=%s kind=%s", self.name, site, type(exc).__name__
                )
                response = JSONResponse({"error": {"code": "internal_error"}}, 500)
            if hasattr(request.state, 'login_audit') and (
                response.status_code >= 400 or getattr(request.state, 'admin_outcome', 'success') != 'success'
            ):
                cache, enterprise = request.state.login_audit
                await observe(cache, request, enterprise, 'login_failed', result='failure')
            response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            if (
                request.method != "GET"
                or self.name in {"admin_masking_content", "admin_masking_settings"}
                or hasattr(request.state, "admin_outcome")
            ):
                AUDIT.info(
                    "time=%s actor=%s action=%s object=%s result=%s",
                    datetime.now(UTC).isoformat(),
                    getattr(request.state, "admin_actor", "-"),
                    getattr(request.state, "admin_action", self.name),
                    getattr(request.state, "admin_object", "-"),
                    getattr(request.state, "admin_outcome", response.status_code),
                )
            return response

        async def scoped(request: Request):
            token = audit_management.active_write.set(None)
            try:
                response = await handle(request)
                record = audit_management.active_write.get()
                if record and (400 <= response.status_code < 500 or
                               getattr(request.state, "known_skill_failure", False) or
                               (record.action == 'admin_save_masking_settings' and response.status_code < 400)):
                    # A remote transport failure can be ambiguous. Its durable attempt remains open.
                    result = 'failure' if response.status_code >= 400 else 'success'
                    try:
                        await stage(request.state.admin_cache, audit_management.outcome(record, result))
                    except RedisError:
                        AUDIT.warning('platform_audit_outcome_unavailable action=%s', record.action)
                        if result == 'success':
                            return JSONResponse({'error': {'code': 'audit_outcome_unconfirmed'}}, 503,
                                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
                return response
            finally:
                audit_management.active_write.reset(token)

        return scoped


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


DB = Annotated[AsyncSession, Depends(get_db_session)]
Config = Annotated[Settings, Depends(get_settings)]
Cache = Annotated[Redis, Depends(get_redis_client)]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


AccountAuthority = Literal["local", "postgres-v1"]


@dataclass(frozen=True, repr=False)
class AdminPolicy:
    enterprise: str
    origin: str
    username: str
    salt: bytes
    verifier: bytes
    actor: str
    prefix: str
    account_authority: AccountAuthority | None = None

    @property
    def scan_prefix(self) -> str:
        # An attempt started under a different authority must never grant a new session.
        return f"{self.prefix}:{self.account_authority}"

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
    # No automatic discovery or fallback to another account source. An unknown or
    # conflicting authority disables ordinary accounts, never the recovery admin.
    authority: AccountAuthority | None = None
    confirmation = cfg.admin_account_authority_confirmation
    if (
        cfg.app_env == "production"
        and not cfg.admin_local_accounts_enabled
        and confirmation == f"single-superadmin+postgres-v1:{enterprise}"
    ):
        authority = "postgres-v1"
    elif (
        cfg.app_env in {"local", "development", "test"}
        and cfg.admin_local_accounts_enabled
        and not confirmation
    ):
        authority = "local"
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
        authority,
    )


Policy = Annotated[AdminPolicy, Depends(current_policy)]


# Reserve before performing provider work or a KDF; atomic across workers with expiry.
_RATE_LIMIT = """
for i, key in ipairs(KEYS) do
    local n = redis.call('INCR', key)
    if n == 1 then redis.call('EXPIRE', key, 60) end
    if n > tonumber(ARGV[i]) then return 0 end
end
return 1
"""


async def limit_login(request: Request, cache: Redis, prefix: str) -> None:
    peer = request.client.host if request.client else "unknown"
    if not await cache.eval(_RATE_LIMIT, 2, prefix + ":ip:" + digest(peer), prefix + ":all", 5, 30):
        raise AdminError(429, "login_limited")


def same_origin(request: Request, policy: AdminPolicy) -> None:
    if request.headers.getlist("origin") != [policy.origin]:
        raise AdminError(403, "invalid_origin")


@dataclass(frozen=True, repr=False)
class AdminSession:
    policy: AdminPolicy
    key: str
    csrf: str
    authorization: Authorization | None = None
    verified_id: str | None = None

    @property
    def role(self) -> Literal["admin", "superadmin"]:
        return "admin" if self.authorization is not None else "superadmin"

    @property
    def audit_identity(self) -> dict[str, str]:
        if self.verified_id:
            return {'actor': self.verified_id, 'role': self.role, 'source': 'dingtalk'}
        return {'actor': self.actor, 'role': self.role, 'source': 'internal'}

    @property
    def actor(self) -> str:
        return str(self.authorization.account_id) if self.authorization else self.policy.actor


async def cancel_admin_scan(request: Request, policy: AdminPolicy, cache: Redis) -> None:
    browser = request.cookies.get(BROWSER_COOKIE, "")
    if policy.account_authority and HANDLE.fullmatch(browser):
        await AdminDingTalk(cache, policy.scan_prefix, browser).cancel()


async def issue_session(
    request: Request,
    response: Response,
    policy: AdminPolicy,
    cache: Redis,
    authorization: Authorization | None,
    *,
    verified_id: str | None = None,
    commit_attempt: Callable[[str, str, int], Awaitable[bool]] | None = None,
) -> str:
    handle, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    key = policy.session_key(handle)
    value = csrf
    if authorization is not None:
        value = (
            f"{policy.account_authority}:{csrf}:"
            f"{authorization.account_id.hex}:{authorization.generation}"
        )
    if verified_id is not None and AuditSettings().audit_enabled:
        value += ':dingtalk:' + verified_id.encode().hex()
    if commit_attempt is None:
        if not await cache.set(key, value, ex=SESSION_TTL, nx=True):
            raise AdminError(503, "service_unavailable")
    elif not await commit_attempt(key, value, SESSION_TTL):
        raise AdminError(409, "dingtalk_attempt_expired")
    session = AdminSession(policy, key, csrf, authorization, verified_id)
    request.state.admin_actor = session.actor
    await observe(cache, request, policy.enterprise, "login", **session.audit_identity)
    response.set_cookie(
        COOKIE, handle, max_age=SESSION_TTL, secure=True, httponly=True, samesite="strict", path="/"
    )
    return csrf


_CACHED_ACCOUNT = re.compile(r"([A-Za-z0-9_-]{43}):([0-9a-f]{32}):([1-9][0-9]{0,18})(?::dingtalk:((?:[a-f0-9]{2}){1,1024}))?")


async def _cached_admin(request: Request, policy: Policy, cache: Cache) -> AdminSession:
    request.state.admin_cache = cache
    handle = request.cookies.get(COOKIE, "")
    if not HANDLE.fullmatch(handle):
        raise AdminError(401, "not_authenticated")
    key = policy.session_key(handle)
    value = await cache.get(key)
    if isinstance(value, str):
        # The deployment-configured recovery account retains its previous session format.
        if HANDLE.fullmatch(value):
            return AdminSession(policy, key, value)
        authority, _, payload = value.partition(":")
        if authority == policy.account_authority and (match := _CACHED_ACCOUNT.fullmatch(payload)):
            authorization = Authorization(UUID(hex=match[2]), int(match[3]))
            try:
                verified_id = bytes.fromhex(match[4]).decode() if match[4] else None
            except UnicodeError:
                raise AdminError(401, 'not_authenticated') from None
            return AdminSession(policy, key, match[1], authorization, verified_id)
    raise AdminError(401, "not_authenticated")


async def current_admin(
    request: Request, admin: Annotated[AdminSession, Depends(_cached_admin)], db: DB
) -> AdminSession:
    if admin.authorization and not await AdminAccounts(db, admin.policy.enterprise).is_current(
        admin.authorization
    ):
        raise AdminError(401, "not_authenticated")
    request.state.admin_actor = admin.actor
    return admin


Admin = Annotated[AdminSession, Depends(current_admin)]


async def writable_admin(request: Request, admin: Admin) -> AdminSession:
    same_origin(request, admin.policy)
    tokens = request.headers.getlist("x-csrf-token")
    if (
        len(tokens) != 1
        or not HANDLE.fullmatch(tokens[0])
        or not secrets.compare_digest(tokens[0], admin.csrf)
    ):
        raise AdminError(403, "invalid_csrf")
    await audit_management.begin(request, admin)
    return admin


Writer = Annotated[AdminSession, Depends(writable_admin)]


def require_superadmin(admin: Admin) -> AdminSession:
    if admin.role != "superadmin":
        raise AdminError(403, "insufficient_role")
    return admin


def require_superadmin_writer(admin: Writer) -> AdminSession:
    return require_superadmin(admin)


Superadmin = Annotated[AdminSession, Depends(require_superadmin)]
SuperadminWriter = Annotated[AdminSession, Depends(require_superadmin_writer)]
