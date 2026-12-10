from contextlib import asynccontextmanager
import json
import re
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
import httpx
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .dingtalk import DingTalk, TenantDenied, UpstreamFailure
from .store import FLOW_TTL, SESSION_TTL, Store

COOKIE = '__Host-workbench-login'
OPAQUE = r'[A-Za-z0-9_-]{43}'
UNRESERVED = r'[A-Za-z0-9._~-]'


def match(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII) is not None


def query(request, name):
    values = request.query_params.getlist(name)
    if len(values) > 1:
        raise HTTPException(400, 'ambiguous parameter')
    return values[0] if values else None


def bearer(request):
    headers = request.headers.getlist('authorization')
    parts = headers[0].split(' ') if len(headers) == 1 else []
    if len(parts) != 2 or parts[0].lower() != 'bearer' or not match(parts[1], OPAQUE):
        raise unauthorized()
    return parts[1]


def unauthorized():
    return HTTPException(401, 'invalid session', headers={'WWW-Authenticate': 'Bearer'})


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('duplicate field')
    return fields


async def exchange_fields(request):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'expected JSON')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 2048:
            raise HTTPException(413, 'request too large')
        data.extend(chunk)
    try:
        fields = json.loads(data, object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise HTTPException(400, 'invalid JSON') from None
    if (not isinstance(fields, dict) or set(fields) != {'code', 'code_verifier'}
            or not match(fields['code'], OPAQUE) or not match(fields['code_verifier'], UNRESERVED + '{43,128}')):
        raise HTTPException(400, 'invalid exchange')
    return fields['code'], fields['code_verifier']


def create_app(store, provider, lifespan=None, *, models=None, model_transport=None):
    from contextlib import AsyncExitStack
    from .model_api import install

    inference = httpx.AsyncClient(transport=model_transport, trust_env=False, follow_redirects=False,
        timeout=httpx.Timeout(90, connect=8, pool=3), limits=httpx.Limits(max_connections=16))

    @asynccontextmanager
    async def lifecycle(application):
        async with AsyncExitStack() as resources:
            await resources.enter_async_context(inference)
            if lifespan:
                await resources.enter_async_context(lifespan(application))
            yield

    app = FastAPI(lifespan=lifecycle, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware('http')
    async def headers(request, call_next):
        if len(request.scope['query_string']) > 4096:
            response = Response(status_code=414)
        else:
            response = await call_next(request)
        response.headers.update({'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
                                 'X-Content-Type-Options': 'nosniff'})
        return response

    @app.get('/auth/start')
    def start(request: Request):
        pkce, port, state = (query(request, key) for key in ('code_challenge', 'port', 'state'))
        if (not match(pkce, OPAQUE) or not match(port, r'[1-9][0-9]{3,4}')
                or not 1024 <= int(port) <= 65535 or not match(state, UNRESERVED + '{16,256}')):
            raise HTTPException(400, 'invalid login parameters')
        server_state, browser = store.start(pkce, int(port), state)
        response = RedirectResponse(provider.login_url(server_state), status_code=302)
        response.set_cookie(COOKIE, browser, max_age=FLOW_TTL, secure=True, httponly=True, samesite='lax', path='/')
        return response

    @app.get('/auth/callback')
    def callback(request: Request):
        state = query(request, 'state')
        browser = request.cookies.get(COOKIE)
        if not match(state, OPAQUE) or not match(browser, OPAQUE):
            raise HTTPException(400, 'invalid login')
        code, auth_code = query(request, 'code'), query(request, 'authCode')
        value = code or auth_code
        if (query(request, 'error') is not None or (code is not None and auth_code is not None and code != auth_code)
                or not match(value, r'[!-~]{1,1024}')):
            value = None
        flow = store.take_flow(state, browser, value)
        if flow is None:
            raise HTTPException(400, 'invalid or expired login')
        try:
            union_id = provider.verified_union_id(value)
        except TenantDenied:
            raise HTTPException(403, 'access denied') from None
        except UpstreamFailure:
            raise HTTPException(502, 'identity provider unavailable') from None
        grant = store.grant(union_id, flow['challenge'])
        if grant is None:
            raise HTTPException(403, 'access denied')
        params = urlencode({'code': grant, 'state': flow['desktop_state']})
        response = RedirectResponse(f"http://127.0.0.1:{flow['port']}/callback?{params}", status_code=302)
        response.delete_cookie(COOKIE, path='/', secure=True, httponly=True, samesite='lax')
        return response

    @app.post('/auth/exchange')
    async def exchange(request: Request):
        code, verifier = await exchange_fields(request)
        token = await run_in_threadpool(store.exchange, code, verifier)
        if token is None:
            raise HTTPException(400, 'invalid grant')
        return {'access_token': token, 'expires_in': SESSION_TTL}

    @app.get('/me')
    def me(request: Request):
        profile = store.me(bearer(request))
        if profile is None:
            raise unauthorized()
        return profile

    @app.post('/auth/logout', status_code=204)
    def logout(request: Request):
        if not store.logout(bearer(request)):
            raise unauthorized()
        return Response(status_code=204)

    install(app, store, bearer, models or {}, inference)
    return app


def production_app():
    from .database import Database

    settings = Settings.from_env()
    db = Database.from_env()
    store = Store(db)
    client = httpx.Client(timeout=8, trust_env=False, follow_redirects=False)

    @asynccontextmanager
    async def lifespan(app):
        try:
            await run_in_threadpool(store.check_realm, settings)
            yield
        finally:
            client.close()
            db.engine.dispose()

    from .model_api import configured_models
    return create_app(store, DingTalk(settings, client), lifespan, models=configured_models())
