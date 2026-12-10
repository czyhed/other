from fastapi import APIRouter

from ajazz_workbench.api.routes import bootstrap, health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(bootstrap.router)
