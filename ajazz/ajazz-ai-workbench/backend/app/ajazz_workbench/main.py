import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from uuid import uuid4

from ajazz_admin.api.dependencies import protect_admin_access_logs
from ajazz_admin.api.routes.admin_accounts import router as admin_accounts_router
from ajazz_admin.api.routes.admin_gateway import router as admin_gateway_router
from ajazz_admin.api.routes.audit import router as admin_audit_router
from ajazz_admin.api.routes.auth import router as admin_auth_router
from ajazz_admin.api.routes.company_skills import router as company_admin_router
from ajazz_admin.api.routes.dingtalk_auth import router as admin_dingtalk_router
from ajazz_admin.api.routes.models import router as admin_models_router
from ajazz_admin.api.routes.roster import router as admin_roster_router
from ajazz_admin.api.routes.usage import router as admin_usage_router
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from ajazz_workbench import cache, db
from ajazz_workbench.api.router import api_router
from ajazz_workbench.api.routes.company_skills import workbench_router as company_workbench_router
from ajazz_workbench.api.routes.employee_inference import router as inference_router
from ajazz_workbench.api.routes.health import ReadinessCheckError
from ajazz_workbench.api.routes.workbench_auth import router as workbench_auth_router
from ajazz_workbench.audit import observe
from ajazz_workbench.config import get_settings
from ajazz_workbench.middleware.auth_access_log import protect_access_logs
from ajazz_workbench.middleware.request_id import RequestIdMiddleware


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, object]]:
    protect_access_logs()
    protect_admin_access_logs()
    async with AsyncExitStack() as resources:
        engine = db.create_engine()
        resources.push_async_callback(engine.dispose)
        redis = cache.create_redis_client()
        resources.push_async_callback(redis.aclose)
        await observe(redis, None, get_settings().dingtalk_corp_id, 'application_start',
                      actor='system', role='system', source='system')
        yield {
            "redis": redis,
            "session_factory": async_sessionmaker(engine, expire_on_commit=False),
        }


settings = get_settings()
api = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Shared API scaffold for the AJAZZ AI Workbench and Admin backend.",
    lifespan=lifespan,
)
api.add_middleware(RequestIdMiddleware)
api.include_router(api_router)
api.include_router(workbench_auth_router)
api.include_router(inference_router)
api.include_router(admin_auth_router)
api.include_router(admin_audit_router)
api.include_router(admin_dingtalk_router)
api.include_router(admin_accounts_router)
api.include_router(admin_roster_router)
api.include_router(admin_usage_router)
api.include_router(admin_gateway_router)
# Company releases share the same FastAPI lifecycle and authorization dependencies.
api.include_router(company_admin_router)
api.include_router(company_workbench_router)
api.include_router(admin_models_router)


def _request_id(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    if not request_id:
        request_id = str(uuid4())
        request.state.request_id = request_id
    return request_id


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    response = JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "request_id": request_id}},
        headers=headers,
    )
    response.headers["X-Request-ID"] = request_id
    return response


@api.exception_handler(ReadinessCheckError)
async def readiness_error_handler(request: Request, exc: ReadinessCheckError) -> JSONResponse:
    logging.getLogger("uvicorn.error").warning(
        "readiness_failed check=%s kind=%s request_id=%s", exc.check, exc.kind, _request_id(request)
    )
    return _error_response(request, 503, "READINESS_FAILED", "Service readiness check failed")


@api.exception_handler(RequestValidationError)
async def request_validation_error_handler(
    request: Request, _: RequestValidationError
) -> JSONResponse:
    return _error_response(request, 422, "VALIDATION_ERROR", "Request validation failed")


@api.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return _error_response(
        request, exc.status_code, "HTTP_ERROR", "Request could not be processed", exc.headers
    )


@api.exception_handler(Exception)
async def unhandled_error_handler(request: Request, _: Exception) -> JSONResponse:
    return _error_response(request, 500, "INTERNAL_ERROR", "Internal server error")


@api.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"service": settings.app_name, "docs": "/docs", "health": "/api/v1/health/live"}


# Keep CORS outside Starlette's error middleware, including on unexpected 500 responses.
app = CORSMiddleware(
    api,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
