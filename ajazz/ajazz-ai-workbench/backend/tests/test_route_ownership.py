from ajazz_workbench.main import api
from fastapi import routing


def test_registered_admin_and_employee_routes_have_distinct_owners():
    # Older FastAPI releases expose included routes directly on the app.
    routes = getattr(routing, "iter_route_contexts", iter)(api.routes)
    endpoints = [(route.path, route.endpoint.__module__) for route in routes]
    paths = {path for path, _ in endpoints}
    assert {"/api/admin/skills", "/api/workbench/skills", "/api/v1/bootstrap/admin"} <= paths
    for path, owner in endpoints:
        if path.startswith("/api/admin/") or path == "/api/v1/bootstrap/admin":
            assert owner.startswith("ajazz_admin.api.routes."), path
        elif path.startswith(("/api/workbench/", "/model/v1/")) or path == "/api/v1/bootstrap/workbench":
            assert owner.startswith("ajazz_workbench.api.routes."), path
