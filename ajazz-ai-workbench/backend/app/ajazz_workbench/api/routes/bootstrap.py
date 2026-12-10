from fastapi import APIRouter

from ajazz_workbench.config import get_settings

router = APIRouter(prefix="/bootstrap", tags=["bootstrap"])


@router.get("/workbench")
async def workbench_bootstrap() -> dict[str, object]:
    settings = get_settings()
    return {
        "product": "workbench",
        "app_name": settings.app_name,
        "environment": settings.app_env,
        "gateway_contract_version": settings.gateway_contract_version,
        "model_policy": {
            "source": settings.model_policy_source,
            "status": "test-only-unconfigured",
            "provider_credentials_issued": False,
        },
    }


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
