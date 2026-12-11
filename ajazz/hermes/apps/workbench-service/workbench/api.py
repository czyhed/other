from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .packages import PackageError, check_name
from .store import Store


class Skill(BaseModel):
    name: str
    description: str
    href: str


class Workspace(BaseModel):
    id: UUID
    profile: str
    cwd: str
    skills: list[Skill]


def create_app() -> FastAPI:
    return application(Store.configured())


def application(store: Store) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        try:
            await store.initialize()
            yield
        finally:
            await store.engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def local_reads(request: Request, call_next):
        origin = request.headers.get('origin')
        if origin is not None and origin not in {'http://127.0.0.1:8765', 'http://localhost:8765'}:
            return Response(status_code=403)
        response = await call_next(request)
        response.headers.update({'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store',
                                 'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; sandbox"})
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'])

    @app.exception_handler(PackageError)
    async def package_conflict(request, exc):
        return PlainTextResponse(str(exc), status_code=409)

    @app.get('/workspace', response_model=Workspace)
    async def workspace():
        return await store.snapshot()

    @app.get('/skills/{name}/SKILL.md', response_class=PlainTextResponse)
    async def document(name: str):
        try:
            check_name(name)
        except PackageError:
            raise HTTPException(404) from None
        content = await store.document(name)
        if content is None:
            raise HTTPException(404)
        return PlainTextResponse(content)

    return app
