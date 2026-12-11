"""Employee-only Chat Completions transport; no provider credentials leave this process."""
import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import anyio
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool


@dataclass(frozen=True)
class ModelTarget:
    url: str
    model: str
    key: str = field(repr=False)


def configured_models():
    # The first public alias is the default. Incomplete configuration must not break login.
    try:
        rows = json.loads(os.getenv('WORKBENCH_MODELS') or '[]')
        if not isinstance(rows, list) or len(rows) > 64:
            return {}
        result = {}
        for row in rows:
            alias, url, model = (row[k] for k in ('alias', 'url', 'model'))
            parts = urlsplit(url)
            key = os.environ[row.get('key_env', 'WORKBENCH_MODEL_API_KEY')]
            if (not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,95}', alias) or alias in result
                    or parts.scheme != 'https' or not parts.hostname or '@' in parts.netloc
                    or parts.query or parts.fragment or not isinstance(model,str) or not model.strip()
                    or not re.fullmatch(r'[!-~]+', key)):
                return {}
            result[alias] = ModelTarget(url,model,key)
        return result
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}


ERRORS = {
    'invalid_session': (401, '登录已失效，请关闭工作台后重新扫码。'),
    'model_unconfigured': (503, '企业模型未配置，请联系管理员。'),
    'model_unavailable': (503, '企业模型暂不可用，请稍后重试。'),
    'model_denied': (403, '未获准使用此模型。'),
    'invalid_request': (400, '模型请求格式无效。'),
    'too_large': (413, '模型请求过大。'),
}


def failure(code):
    status, message = ERRORS[code]
    return JSONResponse({'error': {'code': code, 'message': message}}, status_code=status)


async def events(upstream):
    try:
        # An upstream EOF without [DONE] is not a successful completion.
        fields = []
        async for line in upstream.aiter_lines():
            if line == 'data' or line.startswith('data:'):
                fields.append(line[5:].removeprefix(' '))
            elif not line and fields:
                data = '\n'.join(fields)
                fields.clear()
                if data == '[DONE]':
                    yield b'data: [DONE]\n\n'
                    return
                chunk = json.loads(data)
                if not isinstance(chunk, dict) or chunk.get('error'):
                    break
                yield ('data: ' + json.dumps(chunk, separators=(',', ':')) + '\n\n').encode()
    except (httpx.HTTPError, ValueError, UnicodeError):
        pass
    yield b'data: {"error":{"code":"model_unavailable","message":"Enterprise model stream interrupted"}}\n\n'


def install(app, store, bearer, models, client):
    def token(request):
        try:
            return bearer(request)
        except HTTPException:
            return None

    @app.post('/model/v1/session')
    def start(request: Request):
        desktop = token(request)
        if not desktop:
            return failure('invalid_session')
        if not models:
            return failure('model_unconfigured' if store.me(desktop) else 'invalid_session')
        grant = store.issue_inference(desktop)
        if grant is None:
            return failure('invalid_session')
        return {**grant, 'model': next(iter(models)), 'models': list(models)}

    @app.post('/model/v1/chat/completions')
    async def completions(request: Request):
        inference = token(request)
        if not inference or not await run_in_threadpool(store.inference_workspace, inference):
            return failure('invalid_session')
        if not models:
            return failure('model_unconfigured')
        data = bytearray()
        async for piece in request.stream():
            if len(piece) + len(data) > 8 * 1024 * 1024:
                return failure('too_large')
            data.extend(piece)
        try:
            body = json.loads(data)
        except (ValueError, RecursionError):
            return failure('invalid_request')
        if (not isinstance(body, dict) or not isinstance(body.get('messages'), list)
                or not isinstance(body.get('model'), str) or type(body.get('stream',False)) is not bool):
            return failure('invalid_request')
        target = models.get(body['model'])
        if target is None:
            return failure('model_denied')
        allowed = {'model','messages','stream','tools','tool_choice','parallel_tool_calls','stream_options',
                   'temperature','top_p','max_tokens','max_completion_tokens','reasoning_effort','stop',
                   'presence_penalty','frequency_penalty','seed','response_format'}
        payload = {k:v for k,v in body.items() if k in allowed}
        payload['model'] = target.model
        try:
            req = client.build_request('POST', target.url, headers={'Authorization':'Bearer '+target.key},json=payload)
            upstream = await client.send(req, stream=True, follow_redirects=False)
        except httpx.HTTPError:
            return failure('model_unavailable')
        streaming = False
        try:
            if upstream.status_code != 200:
                return failure('model_unavailable')
            mime = upstream.headers.get('content-type','').partition(';')[0].strip().lower()
            if body.get('stream') and mime == 'text/event-stream':
                async def stream():
                    try:
                        async for event in events(upstream):
                            yield event
                    finally:
                        with anyio.CancelScope(shield=True):
                            await upstream.aclose()
                streaming = True
                return StreamingResponse(stream(), media_type='text/event-stream',headers={'X-Accel-Buffering':'no'})
            if not body.get('stream') and mime == 'application/json':
                raw = bytearray()
                async for part in upstream.aiter_bytes():
                    if len(raw)+len(part)>8*1024*1024:
                        return failure('too_large')
                    raw.extend(part)
                result = json.loads(raw)
                if isinstance(result,dict) and isinstance(result.get('choices'),list):
                    return JSONResponse(result)
            return failure('model_unavailable')
        except (httpx.HTTPError,ValueError, RecursionError):
            return failure('model_unavailable')
        finally:
            if not streaming:
                await upstream.aclose()
