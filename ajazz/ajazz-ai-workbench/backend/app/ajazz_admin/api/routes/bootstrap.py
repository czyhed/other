from ajazz_workbench.config import get_settings
from fastapi import APIRouter

router = APIRouter(prefix="/bootstrap", tags=["bootstrap"])


@router.get("/admin")
async def admin_bootstrap() -> dict[str, object]:
    settings = get_settings()
    return {
        "product": "admin",
        "app_name": settings.app_name,
        "environment": settings.app_env,
        "gateway_contract_version": settings.gateway_contract_version,
        "production_connections_enabled": False,
    }
