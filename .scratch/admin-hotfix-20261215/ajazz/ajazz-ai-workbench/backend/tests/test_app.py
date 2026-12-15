from uuid import UUID

from ajazz_workbench.main import app
from fastapi.testclient import TestClient


def test_live_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


def test_bootstrap_does_not_expose_provider_credentials() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/bootstrap/workbench")

    assert response.status_code == 200
    assert response.json()["model_policy"]["provider_credentials_issued"] is False


def test_request_id_is_preserved_when_valid() -> None:
    request_id = "request-id_123"

    with TestClient(app) as client:
        response = client.get("/api/v1/health/live", headers={"X-Request-ID": request_id})

    assert response.headers["x-request-id"] == request_id


def test_request_id_is_generated_when_missing_or_invalid() -> None:
    with TestClient(app) as client:
        missing_response = client.get("/api/v1/health/live")
        invalid_response = client.get(
            "/api/v1/health/live",
            headers={"X-Request-ID": "invalid request id"},
        )

    UUID(missing_response.headers["x-request-id"])
    UUID(invalid_response.headers["x-request-id"])
    assert missing_response.headers["x-request-id"] != invalid_response.headers["x-request-id"]


def test_handled_error_contains_request_id_in_header_and_json() -> None:
    request_id = "handled-error-123"

    with TestClient(app) as client:
        response = client.get("/api/v1/route-that-does-not-exist", headers={"X-Request-ID": request_id})

    assert response.status_code == 404
    assert response.headers["x-request-id"] == request_id
    assert response.json() == {
        "error": {
            "code": "HTTP_ERROR",
            "message": "Request could not be processed",
            "request_id": request_id,
        }
    }
