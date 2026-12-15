from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ajazz_workbench.contracts.model_access import RequiredModelBindings
from ajazz_workbench.contracts.usage import ScheduledUsagePrice


class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin: AnyHttpUrl
    gateway_key: SecretStr = Field(min_length=1, repr=False)
    version: str = Field(min_length=1, max_length=100)
    employee_models: dict[UUID, frozenset[str]]
    verified_default_models: frozenset[str] = frozenset()
    # Populated only by the private server deployment loader.
    deployment_digest: str | None = None
    explicit_department_ids: frozenset[UUID] = frozenset()


class MagpieTestPolicy(GatewayConfig):
    @field_validator("origin")
    @classmethod
    def require_test_listener(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            url.scheme != "http"
            or url.host != "127.0.0.1"
            or not url.port
            or url.port < 1024
            or url.username is not None
            or url.password is not None
            or url.path != "/"
            or url.query is not None
            or url.fragment is not None
        ):
            raise ValueError("Magpie test policy requires a dedicated IPv4 loopback origin")
        return url

    @field_validator("gateway_key")
    @classmethod
    def require_bearer_token(cls, key: SecretStr) -> SecretStr:
        if not all(33 <= ord(char) <= 126 for char in key.get_secret_value()):
            raise ValueError("Magpie test gateway credential must be one printable ASCII token")
        return key


class PublicWebProvider(BaseModel):
    """Explicit server-managed search source; no default vendor or credentials."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["searxng"]
    origin: AnyHttpUrl
    api_key: SecretStr | None = Field(default=None, repr=False)

    @field_validator("origin")
    @classmethod
    def require_public_web_origin(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            url.scheme != "https"
            or url.port != 443
            or url.username is not None
            or url.path not in {None, "/"}
            or url.query is not None
            or url.fragment is not None
        ):
            raise ValueError("Public web provider requires a bare HTTPS origin on port 443")
        return url

    @field_validator("api_key")
    @classmethod
    def require_public_web_token(cls, key: SecretStr | None) -> SecretStr | None:
        if key is not None:
            token = key.get_secret_value()
            if not 1 <= len(token) <= 4096 or not all(33 <= ord(char) <= 126 for char in token):
                raise ValueError("Public web credential must be a bounded printable ASCII token")
        return key


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "AJAZZ AI Workbench"
    app_env: str = "development"
    dingtalk_app_key: str = ""
    dingtalk_app_secret: SecretStr = SecretStr("")
    dingtalk_corp_id: str = ""
    dingtalk_callback_url: str = ""
    # Independent, deployment-provisioned roster superuser; empty settings grant no access.
    admin_superuser_username: str = ""
    admin_superuser_password_hash: SecretStr = SecretStr("")
    admin_enterprise_id: str = ""
    admin_origin: str = ""
    # Isolated local account authority only; never activate it in a deployed environment.
    admin_local_accounts_enabled: bool = False
    # Only after verifying the deployment's single recovery admin and PostgreSQL authority.
    admin_account_authority_confirmation: str = Field(default="", repr=False)
    # Separate registered OAuth application; never inherit the employee application or callback.
    admin_dingtalk_app_key: str = ""
    admin_dingtalk_app_secret: SecretStr = SecretStr("")
    admin_dingtalk_callback_url: str = ""
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://ajazz:ajazz@localhost:5432/ajazz_workbench"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: list[str] = ["http://localhost:8000", "http://localhost:5173"]
    gateway_contract_version: str = "gateway.v1"
    model_policy_source: str = "test-only-unconfigured"
    magpie_test_policy: MagpieTestPolicy | None = Field(default=None, repr=False)
    # Production uses only a private reader socket. Local listeners remain development-only.
    magpie_monitor_socket: Path | None = Field(default=None, repr=False)
    # Parse the operator's allowlist at read time: a malformed monitor must not break login.
    magpie_monitor_origin: str = Field(default="", repr=False)
    magpie_monitor_enterprise_id: str = ""
    magpie_monitor_providers_file: Path | None = Field(default=None, repr=False)
    magpie_monitor_public_models: str = Field(default="", repr=False)
    # The Web process serves masking observations on a separate private listener.
    magpie_web_origin: str = Field(default="", repr=False)
    magpie_web_key_file: Path | None = Field(default=None, repr=False)
    gateway_enabled: bool = False
    gateway_deployment_file: Path | None = None
    # Only enable after the controlled cutover removes old API and publisher processes.
    admin_model_access_writes_enabled: bool = False
    # Bindings disambiguate routes; they do not replace the required model list.
    # An explicit empty list retains the unrestricted catalog for generic deployments.
    admin_required_models: RequiredModelBindings | None = None
    public_web_provider: PublicWebProvider | None = Field(default=None, repr=False)
    usage_price_schedule: tuple[ScheduledUsagePrice, ...] = Field(default=(), repr=False)

    @field_validator("usage_price_schedule")
    @classmethod
    def require_unique_price_effective_times_and_versions(
        cls, schedule: tuple[ScheduledUsagePrice, ...],
    ) -> tuple[ScheduledUsagePrice, ...]:
        if len({(rate.model_id, rate.effective_at) for rate in schedule}) != len(schedule):
            raise ValueError("Price effective times must be unique per model")
        if len({(rate.model_id, rate.version) for rate in schedule}) != len(schedule):
            raise ValueError("Price versions must be unique per model")
        return schedule


@lru_cache
def get_settings() -> Settings:
    return Settings()
