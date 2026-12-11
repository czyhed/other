"""Scoped model grants for the native employee desktop."""

import hashlib
import json
import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis

from ajazz_workbench.api.routes.workbench_auth import (
    DB,
    AuthError,
    AuthRoute,
    Config,
    SessionHandle,
    Store,
    VerifiedEmployee,
    verified_subject,
)
from ajazz_workbench.auth_store import EMPLOYEE_SESSION_TTL
from ajazz_workbench.cache import get_redis_client
from ajazz_workbench.gateway_calls import AdmissionError, CallUsage, GatewayCall, admit_call
from ajazz_workbench.hermes_chat import LIMIT, forward, prepare_payload
from ajazz_workbench.model_policy import employee_model_policy

router = APIRouter(prefix="/model/v1", route_class=AuthRoute)
Ledger = Annotated[Redis, Depends(get_redis_client)]


def public_alias(name: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", name) and not name.startswith("mapped-"):
        return name
    slug = re.sub("[^A-Za-z0-9._-]+", "-", name)[:56]
    return f"mapped-{slug}-{hashlib.sha256(name.encode()).hexdigest()[:24]}"


@router.post("/session")
async def issue(
    store: Store, settings: Config, employee: VerifiedEmployee, ledger: Ledger, handle: SessionHandle
):
    catalog = await employee_model_policy(
        settings, employee.employee_id, ledger, department_id=employee.department_id
    )
    if catalog.gateway_status != "ready":
        raise AuthError(503, "model_unavailable")
    models = {public_alias(m.id): m.id for m in catalog.models if m.capabilities.text}
    if not models:
        raise AuthError(503, "model_unavailable")
    token = await store.issue_inference(handle, catalog.version, models)
    if token is None:
        raise AuthError(401, "invalid_token")
    return {
        "workspace_id": str(employee.employee_id),
        "model": next(iter(models)),
        "models": list(models),
        "access_token": token,
        "expires_in": EMPLOYEE_SESSION_TTL,
    }


@router.post("/chat/completions")
async def complete(
    request: Request, store: Store, settings: Config, db: DB, ledger: Ledger, handle: SessionHandle
):
    grant = await store.load("inference", handle)
    parent = await ledger.get(grant["parent"]) if grant else None
    employee = await verified_subject(json.loads(parent) if parent else None, settings, db)
    call_id = uuid4()
    usage = CallUsage.for_employee(settings, employee, ledger, call_id)
    raw = bytearray()
    async for piece in request.stream():
        if len(raw) + len(piece) > LIMIT:
            await usage.reject("request_too_large")
            raise AuthError(413, "request_too_large")
        raw.extend(piece)
    try:
        body = json.loads(raw)
        if not isinstance(body, dict) or type(body.get("stream", False)) is not bool:
            raise ValueError
        model = grant["models"].get(body.get("model"))
        if model is None:
            raise AuthError(403, "model_not_authorized")
        call = GatewayCall(
            model_id=model,
            task_id=uuid4(),
            call_id=call_id,
            session_ref=str(employee.employee_id),
            model_policy_version=grant["version"],
            capability={},
            source="text",
            payload={"prompt": "Hermes"},
        )
        usage.identify_model(model)
        if not await store.renew(grant["parent"], handle):
            raise AuthError(401, "invalid_token")
        reserved = await admit_call(
            settings,
            employee,
            ledger,
            call,
            usage=usage,
            prepare_content=lambda pattern: prepare_payload(body, pattern),
        )
        return await forward(reserved, body["model"])
    except AdmissionError as exc:
        if exc.code != "model_unavailable":
            await usage.reject(exc.code)
        raise AuthError(exc.status, exc.code) from None
    except AuthError as exc:
        await usage.reject(exc.error)
        raise
    except (ValueError, TypeError, KeyError, RecursionError):
        await usage.reject("invalid_request")
        raise AuthError(400, "invalid_request") from None
