import pytest
from ajazz_workbench.config import Settings, get_settings
from pydantic import ValidationError


def test_default_settings_are_development_only() -> None:
    settings = get_settings()

    assert settings.app_env == "development"
    assert settings.gateway_contract_version == "gateway.v1"
    assert settings.model_policy_source == "test-only-unconfigured"
    assert settings.cors_origins


@pytest.mark.parametrize(
    "origin",
    [
        "http://example.invalid:41000",
        "http://127.0.0.1",
        "https://127.0.0.1:41000",
        "http://127.0.0.1:41000/path",
        "http://127.0.0.1:41000/?query=1",
        "http://local-user@127.0.0.1:41000",
    ],
)
def test_magpie_test_policy_requires_a_dedicated_loopback_origin(origin):
    with pytest.raises(ValidationError, match="dedicated IPv4 loopback origin"):
        Settings(
            _env_file=None,
            app_env="test",
            magpie_test_policy={
                "origin": origin,
                "gateway_key": "magpie-synthetic",
                "version": "fixture-v1",
                "employee_models": {},
            },
        )
