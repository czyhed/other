"""Same-browser DingTalk consent for already authorized ordinary administrators."""

import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from ajazz_admin.adapters.dingtalk_admin import AdminDingTalkProvider, configured_provider
from ajazz_admin.api.dependencies import (
    BROWSER_COOKIE,
    DB,
    HANDLE,
    AdminError,
    AdminRoute,
    Cache,
    Config,
    Policy,
    issue_session,
    limit_login,
    same_origin,
)
from ajazz_admin.contracts.auth import DingTalkStart
from ajazz_admin.services.admin_accounts import AdminAccounts
from ajazz_admin.services.dingtalk_login import ATTEMPT_TTL, AdminDingTalk, ScanError, ScanOutcome

router = APIRouter(prefix="/api/admin/auth/dingtalk", tags=["admin auth"], route_class=AdminRoute)
_CODE = re.compile(r"[!-~]{1,2048}")


def get_admin_dingtalk_provider(policy: Policy, cfg: Config) -> AdminDingTalkProvider | None:
    if not policy.account_authority:
        return None
    return configured_provider(cfg, policy.origin, policy.enterprise)


Provider = Annotated[AdminDingTalkProvider | None, Depends(get_admin_dingtalk_provider)]


def _browser(request: Request) -> str | None:
    value = request.cookies.get(BROWSER_COOKIE, "")
    return value if HANDLE.fullmatch(value) else None


@router.post("/start")
async def admin_dingtalk_start(
    request: Request, response: Response, policy: Policy, provider: Provider, cache: Cache, db: DB
) -> DingTalkStart:
    same_origin(request, policy)
    if not policy.account_authority or provider is None:
        raise AdminError(503, "dingtalk_not_configured")
    await limit_login(request, cache, policy.prefix + ":dingtalk-start")
    browser = _browser(request) or secrets.token_urlsafe(32)
    scan = AdminDingTalk(cache, policy.scan_prefix, browser)
    url = await scan.start(AdminAccounts(db, policy.enterprise), provider)
    # Lax is required only for the temporary cookie forwarded on top-level OAuth navigation.
    response.set_cookie(
        BROWSER_COOKIE,
        browser,
        max_age=ATTEMPT_TTL,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return DingTalkStart(authorization_url=url, expires_in=ATTEMPT_TTL)


@router.post("/cancel", status_code=204)
async def admin_dingtalk_cancel(request: Request, policy: Policy, cache: Cache) -> Response:
    same_origin(request, policy)
    if policy.account_authority and (browser := _browser(request)):
        await AdminDingTalk(cache, policy.scan_prefix, browser).cancel()
    return Response(status_code=204)


def _result(request: Request, outcome: ScanOutcome) -> RedirectResponse:
    request.state.admin_outcome = outcome
    # Fixed same-origin destination. Do not reflect provider queries or supplied URLs.
    return RedirectResponse(f"/admin/?dingtalk={outcome}", status_code=303)


@router.get("/callback", response_class=RedirectResponse, status_code=303)
async def admin_dingtalk_callback(
    request: Request, policy: Policy, provider: Provider, cache: Cache, db: DB
) -> Response:
    request.state.login_audit = cache, policy.enterprise
    if not policy.account_authority or provider is None:
        return _result(request, "unavailable")
    browser = _browser(request)
    if browser is None or len(request.scope["query_string"]) > 4096:
        return _result(request, "expired")
    query = request.query_params
    state = query.get("state", "")
    if (
        not HANDLE.fullmatch(state)
        or any(len(query.getlist(key)) > 1 for key in ("state", "code", "authCode", "error"))
        or ("code" in query and "authCode" in query)
    ):
        return _result(request, "expired")
    code = query.get("authCode") or query.get("code", "")
    scan = AdminDingTalk(cache, policy.scan_prefix, browser)
    try:
        result = await scan.exchange(
            state,
            code if "error" not in query and _CODE.fullmatch(code) else None,
            provider,
            AdminAccounts(db, policy.enterprise),
        )
        response = _result(request, "success")
        await issue_session(
            request, response, policy, cache, result.account, verified_id=result.verified_id, commit_attempt=result.commit_session
        )
        return response
    except ScanError as exc:
        return _result(request, exc.outcome)
    except AdminError as exc:
        return _result(
            request, "expired" if exc.code == "dingtalk_attempt_expired" else "unavailable"
        )
    except (RedisError, SQLAlchemyError):
        return _result(request, "unavailable")
