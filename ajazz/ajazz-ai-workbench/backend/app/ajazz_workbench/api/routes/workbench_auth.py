"""Browser consent -> enterprise OAuth -> single-use PKCE ticket -> desktop session.

Only the operator-configured HTTPS callback is sent to DingTalk. Only the exact
loopback listener saved at authorize can receive a desktop code. A grant/session
pins both the verified DingTalk identity and the local employee it mapped to.
"""

import asyncio
import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.audit import AuditSettings, observe
from ajazz_workbench.auth_store import EMPLOYEE_SESSION_TTL, TicketStore
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.contracts.model_policy import ModelTestRequest, ModelTestResult
from ajazz_workbench.contracts.public_web_call import web_call
from ajazz_workbench.contracts.workbench_auth import (
    DesktopResult,
    DesktopStart,
    EmployeeProfile,
    ExchangeRequest,
    HeartbeatRequest,
    HeartbeatResponse,
    WorkbenchToken,
)
from ajazz_workbench.db import get_db_session
from ajazz_workbench.dingtalk import DingTalkProvider, ProviderDenied, ProviderUnavailable
from ajazz_workbench.gateway_calls import (
    AdmissionError,
    CallUsage,
    GatewayCall,
    GatewayResponseV1,
    InferenceStreamResponse,
    admit_call,
)
from ajazz_workbench.model_policy import ModelTestError, employee_model_policy, run_model_test
from ajazz_workbench.models import EmploymentStatus
from ajazz_workbench.public_web import execute_public_web
from ajazz_workbench.repositories.model_access import ModelAccessUnavailable
from ajazz_workbench.repositories.roster import (
    RosterEntry,
    ensure_employee,
    find_employee_by_identity,
)
from ajazz_workbench.services.first_login_model_group import FirstLoginModelGroups

COOKIE = "__Host-workbench-oauth"
FLOW_TTL, CODE_TTL = 120, 30
HANDLE = re.compile(r"[A-Za-z0-9_-]{43}")
LOOPBACK = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/callback")
CALLBACK = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/api/workbench/auth/callback")


class AuthError(Exception):
    def __init__(self, status: int, error: str):
        self.status, self.error = status, error


class AuthRoute(APIRoute):
    """Do not reflect request fields, provider errors or storage exceptions."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                if len(request.scope["query_string"]) > 4096:
                    raise AuthError(414, "invalid_request")
                response = await handler(request)
            except AuthError as exc:
                headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
                body = {"error": exc.error}
                if exc.error == "dingtalk_not_configured":
                    body["message"] = (
                        "钉钉登录尚未配置，请联系管理员检查服务端应用配置和 HTTPS 回调地址。"
                    )
                response = JSONResponse(body, exc.status, headers=headers)
            except RequestValidationError:
                response = JSONResponse({"error": "invalid_request"}, 400)
            except (RedisError, SQLAlchemyError):
                response = JSONResponse({"error": "service_unavailable"}, 503)
            if response.status_code >= 400 and hasattr(request.state, 'login_audit'):
                redis, enterprise = request.state.login_audit
                await observe(redis, request, enterprise, 'login_failed', result='failure')
            response.headers.update(
                {
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff",
                }
            )
            return response

        return handle


router = APIRouter(prefix="/api/workbench", tags=["employee login"], route_class=AuthRoute)
Config = Annotated[Settings, Depends(get_settings)]
DB = Annotated[AsyncSession, Depends(get_db_session)]


def get_provider(settings: Config) -> DingTalkProvider:
    secret = settings.dingtalk_app_secret
    if not (
        settings.dingtalk_app_key.strip()
        and secret
        and secret.get_secret_value().strip()
        and settings.dingtalk_corp_id.strip()
        and CALLBACK.fullmatch(settings.dingtalk_callback_url)
    ):
        raise AuthError(503, "dingtalk_not_configured")
    return DingTalkProvider(
        settings.dingtalk_app_key,
        secret.get_secret_value(),
        settings.dingtalk_corp_id,
        settings.dingtalk_callback_url,
    )


def get_store(request: Request, settings: Config, redis: Annotated[Redis, Depends(get_redis_client)]) -> TicketStore:
    if request.scope['route'].name in {'exchange', 'callback', 'desktop_result'}:
        request.state.login_audit = redis, settings.dingtalk_corp_id
    return TicketStore(redis, settings.dingtalk_corp_id)


Provider = Annotated[DingTalkProvider, Depends(get_provider)]
Store = Annotated[TicketStore, Depends(get_store)]


def digest(value: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).rstrip(b"=").decode()


def reject_duplicates(request: Request, *fields: str) -> None:
    if any(len(request.query_params.getlist(field)) > 1 for field in fields):
        raise AuthError(400, "invalid_request")


@router.get("/auth/authorize", response_class=RedirectResponse, status_code=302)
async def authorize(
    request: Request,
    provider: Provider,
    store: Store,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    code_challenge_method: str,
):
    reject_duplicates(request, "redirect_uri", "state", "code_challenge", "code_challenge_method")
    port = LOOPBACK.fullmatch(redirect_uri)
    if not (
        port
        and 1024 <= int(port[1]) <= 65535
        and re.fullmatch(r"[!-~]{1,256}", state)
        and HANDLE.fullmatch(code_challenge)
        and code_challenge_method == "S256"
    ):
        raise AuthError(400, "invalid_request")
    if not await store.reserve_state(state):
        raise AuthError(409, "state_already_used")
    browser = secrets.token_urlsafe(32)
    flow = await store.issue(
        "flow",
        {
            "redirect": redirect_uri,
            "state": state,
            "challenge": code_challenge,
            "browser": digest(browser),
        },
        FLOW_TTL,
    )
    return redirect_to_dingtalk(provider, flow, browser)


def redirect_to_dingtalk(provider: DingTalkProvider, flow: str, browser: str) -> RedirectResponse:
    response = RedirectResponse(provider.authorization_url(flow), status_code=302)
    response.set_cookie(
        COOKIE, browser, max_age=FLOW_TTL, secure=True, httponly=True, samesite="lax"
    )
    return response


def login_page(content: str) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>工作台钉钉登录</title><main><h1>工作台钉钉登录</h1>' + content + '</main></html>',
        headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"},
    )


@router.post('/auth/desktop/start')
async def desktop_start(fields: DesktopStart, store: Store, provider: Provider):
    if not await store.reserve_state(fields.state):
        raise AuthError(409, 'state_already_used')
    request_id = await store.issue('desktop', {'challenge': fields.code_challenge}, FLOW_TTL)
    browser_ticket = await store.issue('desktop-browser', {
        'delivery': digest(request_id),
    }, FLOW_TTL)
    return {'request_id': request_id, 'browser_ticket': browser_ticket}


@router.get('/auth/desktop/open', response_class=RedirectResponse, status_code=302)
async def desktop_open(ticket: str, request: Request, store: Store, provider: Provider):
    reject_duplicates(request, 'ticket')
    launch = HANDLE.fullmatch(ticket) and await store.load('desktop-browser', ticket, consume=True)
    if not launch:
        raise AuthError(400, 'invalid_request')
    browser = secrets.token_urlsafe(32)
    flow = await store.issue('flow', {**launch, 'browser': digest(browser)}, FLOW_TTL)
    return redirect_to_dingtalk(provider, flow, browser)


@router.post('/auth/desktop/result')
async def desktop_result(request: Request, fields: DesktopResult, store: Store, settings: Config, db: DB):
    pending = await store.load('desktop', fields.request_id)
    if not pending or not secrets.compare_digest(pending['challenge'], digest(fields.code_verifier)):
        raise AuthError(400, 'invalid_grant')
    result = await store.load('desktop-result', digest(fields.request_id), consume=True)
    if not result:
        return Response(status_code=202, headers={'Retry-After': '2'})
    if await store.load('desktop', fields.request_id, consume=True) != pending:
        raise AuthError(400, 'invalid_grant')
    if 'error' in result:
        # The callback already recorded this denial when it stored the handoff.
        if hasattr(request.state, 'login_audit'):
            del request.state.login_audit
        raise AuthError(403, result['error'])
    return await issue_employee_session(request, store, settings, db, result)


async def handoff(request: Request, store: TicketStore, flow: dict[str, str], **outcome: str) -> Response:
    if 'error' in outcome and hasattr(request.state, 'login_audit'):
        redis, enterprise = request.state.login_audit
        await observe(redis, request, enterprise, 'login_failed', result='failure')
    if 'delivery' in flow:
        await store.save_once('desktop-result', flow['delivery'], outcome, CODE_TTL)
        message = '已完成钉钉授权，可以返回工作台。' if 'uid' in outcome else '本次登录未完成，请返回工作台重试。'
        response = login_page(f'<p>{message}</p>')
    else:
        params = urlencode({"state": flow["state"], **outcome})
        response = RedirectResponse(flow["redirect"] + "?" + params, status_code=303)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return response


async def roster(db: AsyncSession, settings: Settings, uid: str) -> RosterEntry | None:
    return await find_employee_by_identity(
        db, provider="dingtalk", enterprise_id=settings.dingtalk_corp_id, stable_user_id=uid
    )


@router.get("/auth/callback", response_class=RedirectResponse, status_code=303)
async def callback(
    request: Request,
    provider: Provider,
    store: Store,
    settings: Config,
    db: DB,
    state: str,
    authCode: str | None = None,
    code: str | None = None,
    error: str | None = None,
):
    reject_duplicates(request, "state", "authCode", "code", "error")
    value = authCode if authCode is not None else code
    browser = request.cookies.get(COOKIE, "")
    if not (HANDLE.fullmatch(state) and HANDLE.fullmatch(browser)) or (
        (authCode is not None and code is not None and authCode != code)
        or (value is None) == (error is None)
        or (value is not None and not re.fullmatch(r"[!-~]{1,1024}", value))
    ):
        raise AuthError(400, "invalid_request")
    flow = await store.load("flow", state)
    if not flow or not secrets.compare_digest(flow["browser"], digest(browser)):
        raise AuthError(400, "invalid_state")
    if await store.load("flow", state, consume=True) != flow:
        raise AuthError(400, "invalid_state")
    if error is not None:
        return await handoff(
            request, store, flow,
            error=error if error in {"access_denied", "cancelled", "expired"} else "provider_error",
        )
    try:
        identity = await provider.employee_identity(value)
        if identity.enterprise_id != settings.dingtalk_corp_id:
            return await handoff(request, store, flow, error="access_denied")
        employee, _ = await ensure_employee(
            db,
            enterprise_id=identity.enterprise_id,
            stable_user_id=identity.stable_user_id,
            name=identity.name,
            verified=True,
            verified_department=identity.department,
        )
        if not employee.verified or employee.status != EmploymentStatus.ACTIVE:
            await db.rollback()
            return await handoff(request, store, flow, error="access_denied")
        first_login_groups = FirstLoginModelGroups(db, store.redis, identity.enterprise_id)
        # First verification is independent of whether model traffic is currently enabled.
        selection = await first_login_groups.prepare(
            employee.employee_id, initialize=employee.first_verified_now
        )
        await db.commit()  # Never mint a grant for an employee whose creation may still roll back.
        if selection is not None:
            await first_login_groups.apply(employee.employee_id, selection)
        subject = {
            "uid": identity.stable_user_id,
            "employee": str(employee.employee_id),
            "generation": str(employee.auth_generation),
        }
        if 'delivery' in flow:
            return await handoff(request, store, flow, **subject)
        ticket = await store.issue(
            "grant",
            {
                **subject,
                "redirect": flow["redirect"],
                "state": flow["state"],
                "challenge": flow["challenge"],
            },
            CODE_TTL,
        )
    except ProviderDenied:
        return await handoff(request, store, flow, error="access_denied")
    except (ProviderUnavailable, ModelAccessUnavailable, SQLAlchemyError, RedisError):
        await db.rollback()
        return await handoff(request, store, flow, error="service_unavailable")
    return await handoff(request, store, flow, code=ticket)


def unique_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


@router.post(
    "/auth/exchange",
    response_model=WorkbenchToken,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": ExchangeRequest.model_json_schema()}},
        }
    },
)
async def exchange(request: Request, store: Store, settings: Config, db: DB):
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "application/json"
    ):
        raise AuthError(415, "invalid_request")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 4096:
            raise AuthError(413, "invalid_request")
        raw.extend(chunk)
    try:
        fields = ExchangeRequest.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
    except (ValueError, ValidationError, RecursionError):
        raise AuthError(400, "invalid_grant") from None
    grant = await store.load("grant", fields.code)
    if (
        not grant
        or (grant["state"], grant["redirect"]) != (fields.state, fields.redirect_uri)
        or not (secrets.compare_digest(grant["challenge"], digest(fields.code_verifier)))
    ):
        raise AuthError(400, "invalid_grant")
    # Only the winner of GETDEL may mint a session. A bad verifier never consumes a ticket.
    if await store.load("grant", fields.code, consume=True) != grant:
        raise AuthError(400, "invalid_grant")
    return await issue_employee_session(request, store, settings, db, grant)


async def issue_employee_session(request: Request, store: TicketStore, settings: Settings, db: AsyncSession, grant: dict[str, str]):
    employee = await roster(db, settings, grant["uid"])
    if (
        not employee
        or not employee.verified
        or str(employee.auth_generation) != grant.get("generation", "0")
        or str(employee.employee_id) != grant["employee"]
        or employee.status != EmploymentStatus.ACTIVE
    ):
        raise AuthError(400, "invalid_grant")
    token = await store.issue(
        "session",
        {"uid": grant["uid"], "employee": grant["employee"], "generation": str(employee.auth_generation)},
        EMPLOYEE_SESSION_TTL,
    )
    await observe(store.redis, request, settings.dingtalk_corp_id, 'login', actor=grant['uid'],
                  role='employee', source='dingtalk')
    return WorkbenchToken(access_token=token, expires_in=EMPLOYEE_SESSION_TTL)


def session_handle(
    request: Request,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> str:
    if (
        len(request.headers.getlist("authorization")) != 1
        or not bearer
        or not HANDLE.fullmatch(bearer.credentials)
    ):
        raise AuthError(401, "invalid_token")
    return bearer.credentials


SessionHandle = Annotated[str, Depends(session_handle)]


@router.post("/auth/logout", status_code=204, response_class=Response)
async def logout(request: Request, settings: Config, store: Store, handle: SessionHandle):
    if AuditSettings().audit_enabled:
        try:
            subject = await store.load('session', handle, consume=True)
        except (RedisError, ValueError):
            # Revocation does not require readable attribution. Preserve legacy DEL semantics.
            await store.revoke_session(handle)
            subject = None
        identity = {'actor': subject['uid'], 'role': 'employee', 'source': 'dingtalk'} if (
            isinstance(subject, dict) and isinstance(subject.get('uid'), str)
        ) else {}
        await observe(store.redis, request, settings.dingtalk_corp_id, 'logout', **identity)
    else:
        await store.revoke_session(handle)
    return Response(status_code=204)


async def session_employee(request: Request, store: Store, settings: Config, db: DB, handle: SessionHandle):
    return await verified_subject(await store.load("session", handle), settings, db, request)


async def verified_subject(subject, settings: Config, db: DB, request: Request):
    if not subject:
        raise AuthError(401, "invalid_token")
    employee = await roster(db, settings, subject["uid"])
    if not employee or not employee.verified or str(employee.employee_id) != subject["employee"]:
        raise AuthError(401, "invalid_token")
    if employee.status != EmploymentStatus.ACTIVE:
        raise AuthError(403, "access_denied")
    if str(employee.auth_generation) != subject.get("generation", "0"):
        raise AuthError(401, "invalid_token")
    request.state.verified_dingtalk_id = subject["uid"]
    return employee


VerifiedEmployee = Annotated[RosterEntry, Depends(session_employee)]


async def current_employee(store: Store, handle: SessionHandle, employee: VerifiedEmployee):
    if not await store.renew(store.key("session", handle)):
        raise AuthError(401, "invalid_token")
    return employee


@router.post("/auth/heartbeat", response_model=HeartbeatResponse)
async def heartbeat(
    fields: HeartbeatRequest, store: Store, handle: SessionHandle, employee: VerifiedEmployee
):
    token = fields.inference_token
    if token is not None and not HANDLE.fullmatch(token):
        raise AuthError(401, "invalid_token")
    if not await store.renew(store.key("session", handle), token):
        raise AuthError(401, "invalid_token")
    return HeartbeatResponse(expires_in=EMPLOYEE_SESSION_TTL)


ActiveEmployee = Annotated[RosterEntry, Depends(current_employee)]


def get_web_executor():
    return execute_public_web


@router.post("/tools/web", tags=["employee tools"])
async def employee_web_tool(
    request: Request, employee: ActiveEmployee, settings: Config,
    execute: Annotated[Callable, Depends(get_web_executor)],
):
    """Return untrusted search hits or excerpt candidates, not a model submission."""
    if request.url.query:
        raise AuthError(400, "invalid_request")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise AuthError(415, "invalid_request")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 32768:
            raise AuthError(413, "invalid_request")
        raw.extend(chunk)
    try:
        call = web_call.validate_python(json.loads(raw, object_pairs_hook=unique_fields))
    except (ValueError, RecursionError):
        raise AuthError(400, "invalid_request") from None
    # After the body is consumed, ASGI delivers http.disconnect to this receive channel.
    # A regular JSON handler is not otherwise cancelled when Electron aborts the request.
    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    fetch = asyncio.create_task(execute(settings, call.operation, call.arguments.model_dump(exclude_unset=True)))
    disconnect = asyncio.create_task(wait_for_disconnect())
    try:
        done, _ = await asyncio.wait((fetch, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if disconnect in done:
            disconnect.result()
            raise AuthError(499, "request_cancelled")
        return fetch.result()
    finally:
        for task in (fetch, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.gather(fetch, disconnect, return_exceptions=True)


@router.get("/me", response_model=EmployeeProfile)
async def me(
    settings: Config,
    employee: ActiveEmployee,
    ledger: Annotated[Redis, Depends(get_redis_client)],
):
    return EmployeeProfile(
        id=str(employee.employee_id),
        name=employee.employee_name,
        department=employee.department_name,
        workspace_id=employee.employee_id,
        model_policy=await employee_model_policy(settings, employee, ledger),
    )


@router.post("/gateway/calls", response_model=GatewayResponseV1)
async def gateway_call(
    request: GatewayCall,
    http_request: Request,
    settings: Config,
    employee: ActiveEmployee,
    ledger: Annotated[Redis, Depends(get_redis_client)],
):
    usage = CallUsage.for_employee(settings, employee, ledger, request.call_id, http_request)
    try:
        reserved = await admit_call(settings, employee, ledger, request, usage=usage)
    except AdmissionError as exc:
        await usage.reject(exc.code, client_call_id=True)
        raise AuthError(exc.status, exc.code) from None
    try:
        if http_request.headers.get("accept", "").strip().lower() == "text/event-stream":
            return InferenceStreamResponse(
                reserved.events(),
                media_type="text/event-stream",
                headers={"X-Accel-Buffering": "no", "Vary": "Accept"},
            )
        return await reserved.complete()
    except AdmissionError as exc:
        raise AuthError(exc.status, exc.code) from None


@router.post("/model-test", response_model=ModelTestResult)
async def model_test(request: ModelTestRequest, settings: Config, employee: ActiveEmployee):
    try:
        return await run_model_test(settings, employee, request.model_id)
    except ModelTestError as exc:
        status, code = {
            "unconfigured": (404, "model_test_unconfigured"),
            "unavailable": (503, "model_test_unavailable"),
            "forbidden": (403, "model_not_authorized"),
        }[exc.reason]
        raise AuthError(status, code) from None
