"""Exercise only the diagnostics boundary; no real routes, accounts, or stores."""

import httpx
from ajazz_workbench.api.routes.admin_auth import AdminRoute
from fastapi import APIRouter, FastAPI


async def test_internal_fault_reports_location_without_exception_or_request_data(caplog):
    router = APIRouter(route_class=AdminRoute)

    @router.get("/probe")
    def probe():
        raise TypeError("private-fixture-value")

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        response = await c.get("/probe", params={"example": "private-query-fixture"})
    assert response.status_code == 500 and response.json() == {"error": {"code": "internal_error"}}
    assert "route=probe site=ajazz_workbench." in caplog.text and "kind=TypeError" in caplog.text
    for value in ("private-fixture-value", "private-query-fixture", "Traceback"):
        assert value not in caplog.text and value not in response.text
