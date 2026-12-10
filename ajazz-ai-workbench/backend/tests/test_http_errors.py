import pytest
from ajazz_workbench.main import app
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/missing/health/ready", 404),
        ("POST", "/api/v1/health/ready", 405),
        ("POST", "/api/v1/health/live", 405),
    ],
)
def test_router_errors_keep_http_semantics(method, path, status):
    with TestClient(app) as client:
        response = client.request(method, path, headers={"X-Request-ID": "router-probe"})
    assert response.status_code == status
    assert response.json()["error"]["code"] == "HTTP_ERROR"
    assert response.headers["x-request-id"] == "router-probe"
    if status == 405:
        assert "GET" in response.headers["allow"].split(", ")
