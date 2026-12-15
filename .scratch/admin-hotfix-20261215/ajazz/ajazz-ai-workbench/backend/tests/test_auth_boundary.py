import logging

from ajazz_workbench.config import Settings, get_settings
from ajazz_workbench.main import api, app
from fastapi.testclient import TestClient

AUTHORIZE = "/api/workbench/auth/authorize"
BINDING = {
    "state": "desktop-state",
    "code_challenge": "a" * 43,
    "redirect_uri": "http://127.0.0.1:45678/callback",
    "code_challenge_method": "S256",
}


def test_unconfigured_login_is_actionable_not_a_mock():
    api.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, dingtalk_app_key="")
    try:
        with TestClient(app) as client:
            response = client.get(AUTHORIZE, params=BINDING, follow_redirects=False)
    finally:
        api.dependency_overrides.pop(get_settings)
    assert response.status_code == 503
    assert response.json()["error"] == "dingtalk_not_configured"
    assert "管理员" in response.json()["message"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "location" not in response.headers


def test_uvicorn_access_log_does_not_expose_callback_query(caplog):
    with TestClient(app), caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "client",
            "GET",
            "/api/workbench/auth/callback?authCode=opaque-sensitive-value",
            "1.1",
            303,
        )
    assert "opaque-sensitive-value" not in caplog.text
