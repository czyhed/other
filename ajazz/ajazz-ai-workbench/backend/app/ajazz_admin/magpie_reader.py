"""Dedicated Magpie projections. Run as a separate process on a private Unix socket."""

import os
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from ajazz_admin.adapters import magpie_masking as masking
from ajazz_admin.adapters import masking_settings
from ajazz_admin.adapters.magpie_admin import MonitorUnavailable, NativeReader
from ajazz_admin.adapters.monitor_socket import scope_id
from ajazz_admin.contracts.gateway_overview import Period
from ajazz_admin.services.gateway_overview import read_channels, read_overview

Label = Annotated[str, Query(pattern=masking.LABEL_PATTERN)]
Key = Annotated[str, Query(pattern=masking.KEY_PATTERN)]


def create_reader(
    *, enterprise: str, providers: Path, public_models: str, web_key: Path
) -> FastAPI:
    if not enterprise.strip() or enterprise != enterprise.strip():
        raise ValueError("A dedicated enterprise is required")
    cfg = NativeReader(
        _env_file=None,
        app_env="production",
        magpie_monitor_enterprise_id=enterprise,
        magpie_monitor_providers_file=providers,
        magpie_monitor_public_models=public_models,
        magpie_web_key_file=web_key,
    )
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    expected = scope_id(enterprise)

    @app.middleware("http")
    async def scoped(request: Request, call_next):
        if request.headers.getlist("x-monitor-scope") != [expected]:
            return JSONResponse({}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(MonitorUnavailable)
    async def unavailable(request: Request, exc: MonitorUnavailable):
        statuses = {"missing_record": 404, "settings_conflict": 409, "invalid_rule": 422}
        return JSONResponse({}, status_code=statuses.get(str(exc), 503))

    # The original monitoring overlay remains read-only unless separately enabled.
    if os.environ.get("MAGPIE_MASKING_MANAGEMENT_ENABLED") == "true":

        @app.get("/settings", response_model_exclude_none=True)
        async def get_settings() -> masking_settings.MaskingSettings:
            return await masking_settings.read(cfg, enterprise)

        @app.put("/settings", response_model_exclude_none=True)
        async def put_settings(change: masking_settings.Edit) -> masking_settings.MaskingSettings:
            return await masking_settings.save(cfg, enterprise, change)

    @app.get("/overview")
    async def overview(period: Period):
        return await read_overview(cfg, enterprise, period)

    @app.get("/channels")
    async def channels():
        return await read_channels(cfg, enterprise)

    @app.get("/summary")
    async def summary(days: Literal["7", "30"]):
        return await masking.summary(cfg, enterprise, int(days))

    @app.get("/records")
    async def records(
        limit: Annotated[int, Query(ge=1, le=50)],
        before: Annotated[str | None, Query(pattern=masking.KEY_PATTERN)] = None,
        agent: Label = "",
        provider: Label = "",
        kind: Label = "",
        by: Label = "",
    ):
        filters = {"before": before, "agent": agent, "provider": provider, "kind": kind, "by": by}
        params = {"limit": limit, **{k: v for k, v in filters.items() if v}}
        return await masking.records(cfg, enterprise, params)

    @app.get("/record")
    async def record(key: Key):
        return await masking.record(cfg, enterprise, key)

    @app.get("/content")
    async def content(key: Key):
        return await masking.content(cfg, enterprise, key)

    return app


if __name__ == "__main__":
    # Do not log query strings, cookies or native response bodies.
    os.umask(0o077)
    app = create_reader(
        enterprise=os.environ["MAGPIE_DEDICATED_ENTERPRISE_ID"],
        providers=Path("/run/secrets/providers.json"),
        public_models=os.environ["MAGPIE_MONITOR_PUBLIC_MODELS"],
        web_key=Path("/run/secrets/magpie-web-key"),
    )
    # Uvicorn can create a 0666 socket. Both containers run under the same UID,
    # and only they mount this volume. Restrict traversal before opening the socket.
    socket_dir = Path("/run/monitor")
    socket_dir.chmod(0o700)
    uvicorn.run(
        app,
        uds=str(socket_dir / "reader.sock"),
        access_log=False,
        proxy_headers=False,
        server_header=False,
        ws="none",
    )
