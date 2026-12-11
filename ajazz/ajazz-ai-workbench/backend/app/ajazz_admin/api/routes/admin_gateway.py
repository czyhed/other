from typing import Annotated

from fastapi import APIRouter, Query

from ajazz_admin.api.dependencies import Admin, AdminRoute, Config
from ajazz_admin.contracts.gateway_overview import Channels, Overview, Window
from ajazz_admin.services.gateway_overview import read_channels, read_overview

router = APIRouter(prefix="/api/admin", tags=["admin monitor"], route_class=AdminRoute)


@router.get("/overview")
async def admin_overview(admin: Admin, cfg: Config, window: Annotated[Window, Query()]) -> Overview:
    return await read_overview(cfg, admin.policy.enterprise, window.period)


@router.get("/gateway/channels")
async def admin_gateway_channels(admin: Admin, cfg: Config) -> Channels:
    return await read_channels(cfg, admin.policy.enterprise)
