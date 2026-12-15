from collections.abc import Callable
from typing import Annotated, Literal

import anyio
import httpx
from pydantic import BaseModel, BeforeValidator, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench.config import GatewayConfig, MagpieTestPolicy, Settings
from ajazz_workbench.contracts.gateway_governance import Protection
from ajazz_workbench.contracts.gateway_v1 import CapabilityDeclaration, TokenUsage
from ajazz_workbench.contracts.model_policy import (
    AuthorizedModel,
    EmployeeModelPolicy,
    ModelTestResult,
)
from ajazz_workbench.contracts.usage import UsageErrorCategory
from ajazz_workbench.gateway_deployment import (
    DeploymentUnavailable,
    enroll_verified_employee,
    gateway_config,
    namespace,
)
from ajazz_workbench.repositories.model_access import ModelAccessRepository, ModelAccessUnavailable
from ajazz_workbench.repositories.roster import RosterEntry
from ajazz_workbench.services.model_access import effective_models


class _DispatchTransport(httpx.AsyncHTTPTransport):
    def __init__(self, on_dispatch: Callable[[], None], retries: int):
        # HTTPX retries connection establishment only, never a POST or a response stream.
        super().__init__(trust_env=False, retries=retries)
        self.on_dispatch = on_dispatch

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await anyio.lowlevel.checkpoint_if_cancelled()
        self.on_dispatch()
        return await super().handle_async_request(request)


class _Modalities(BaseModel):
    input: list[str] = Field(default_factory=lambda: ["text"])


class _CatalogModel(BaseModel):
    id: str = Field(min_length=1)
    display_name: str | None = None
    modalities: _Modalities = Field(default_factory=_Modalities)

    def public_model(self) -> AuthorizedModel:
        return AuthorizedModel(
            id=self.id,
            display_name=self.display_name or self.id,
            capabilities=CapabilityDeclaration(
                text="text" in self.modalities.input,
                image="image" in self.modalities.input,
            ),
        )


class _Catalog(BaseModel):
    object: Literal["list"]
    data: list[_CatalogModel]


class _AssistantMessage(BaseModel):
    role: Literal["assistant"]
    content: str | None


class _Choice(BaseModel):
    message: _AssistantMessage
    finish_reason: Literal["stop", "length"]


def gateway_usage(value: object) -> TokenUsage | None:
    """An invalid receipt cannot confirm tokens or invalidate an otherwise valid reply."""
    try:
        return TokenUsage.model_validate(value)
    except ValidationError:
        return None


class _Completion(BaseModel):
    object: Literal["chat.completion"]
    choices: list[_Choice] = Field(min_length=1)
    usage: TokenUsage | None = None


class _GatewayCompletion(_Completion):
    usage: Annotated[TokenUsage | None, BeforeValidator(gateway_usage)] = None


class ModelTestError(Exception):
    def __init__(
        self,
        reason: Literal["unconfigured", "unavailable", "forbidden"],
        *,
        error_category: UsageErrorCategory = "internal_error",
    ):
        self.reason = reason
        self.error_category = error_category


def magpie_error_category(exc: Exception) -> UsageErrorCategory:
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, (httpx.ReadError, httpx.RemoteProtocolError)):
        return "interrupted"
    if isinstance(exc, httpx.HTTPError):
        return "upstream_error"
    return "invalid_response"


def _test_config(settings: Settings) -> MagpieTestPolicy | None:
    return settings.magpie_test_policy if settings.app_env == "test" else None


def magpie_client(
    config: GatewayConfig, *, on_dispatch: Callable[[], None] | None = None,
    protection: Protection | None = None, default_timeout: httpx.Timeout | float = 2,
) -> httpx.AsyncClient:
    retries = protection.connect_retries if protection else 0
    timeout = protection.timeout_seconds if protection else None
    return httpx.AsyncClient(
        transport=_DispatchTransport(on_dispatch, retries) if on_dispatch is not None else None,
        base_url=str(config.origin),
        headers={"Authorization": f"Bearer {config.gateway_key.get_secret_value()}"},
        timeout=timeout or default_timeout,
        trust_env=False,
    )


class ModelCatalogUnavailable(Exception):
    """The gateway did not return a usable enterprise catalog."""


async def fetch_model_catalog(config: GatewayConfig) -> tuple[AuthorizedModel, ...]:
    async with magpie_client(config) as client:
        try:
            response = await client.get("/v1/models")
            response.raise_for_status()
            catalog = _Catalog.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError):
            raise ModelCatalogUnavailable from None
    if len({row.id for row in catalog.data}) != len(catalog.data):
        raise ModelCatalogUnavailable
    return tuple(row.public_model() for row in catalog.data)


async def employee_model_policy(
    settings: Settings,
    employee: RosterEntry,
    ledger: Redis | None = None,
    *,
    config: GatewayConfig | None = None,
) -> EmployeeModelPolicy:
    try:
        config = config or gateway_config(settings)
        if config is None:
            return EmployeeModelPolicy(gateway_status="unconfigured")
        if config.deployment_digest is not None and (
            ledger is None
            or await ledger.get(namespace(settings) + ":deployment") != config.deployment_digest
        ):
            return EmployeeModelPolicy(gateway_status="unavailable")
    except (DeploymentUnavailable, RedisError):
        return EmployeeModelPolicy(gateway_status="unavailable")
    employee_id, department_id = employee.employee_id, employee.department_id
    access = None
    if config.deployment_digest is None:
        allowed = config.employee_models.get(employee_id, frozenset())
    else:
        if ledger is None:
            return EmployeeModelPolicy(version=config.version, gateway_status="no-access")
        try:
            if config.verified_default_models and not await enroll_verified_employee(
                settings, ledger, config, employee_id, department_id
            ):
                return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
            snapshot, access = await ModelAccessRepository(ledger).read_for_admission(
                settings.dingtalk_corp_id, employee_id, department_id, config,
                has_first_login_selection=employee.has_first_login_selection,
            )
            allowed = effective_models(snapshot, snapshot.department)
        except (ModelAccessUnavailable, RedisError, ValidationError):
            return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
    if not allowed:
        return EmployeeModelPolicy(version=config.version, gateway_status="no-access")
    try:
        catalog = await fetch_model_catalog(config)
    except ModelCatalogUnavailable:
        return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
    models = tuple(row for row in catalog if row.id in allowed and row.capabilities.text)
    policy = EmployeeModelPolicy(
        version=config.version,
        gateway_status=("ready" if config.deployment_digest else "test-only")
        if models
        else "no-access",
        models=models,
    )
    policy._access = access
    return policy


async def run_model_test(settings: Settings, employee: RosterEntry, model_id: str) -> ModelTestResult:
    config = _test_config(settings)
    if config is None:
        raise ModelTestError("unconfigured")
    policy = await employee_model_policy(settings, employee)
    if policy.gateway_status == "unavailable":
        raise ModelTestError("unavailable")
    if not any(model.id == model_id and model.capabilities.text for model in policy.models):
        raise ModelTestError("forbidden")
    await dispatch_test_text(config, model_id, "Isolated AJAZZ model policy test", max_tokens=1)
    return ModelTestResult(model_id=model_id, policy_version=config.version)


async def dispatch_test_text(
    config: GatewayConfig,
    model_id: str,
    content: str,
    *,
    max_tokens: int | None,
    reasoning_effort: str | None = None,
    on_dispatch: Callable[[], None] | None = None,
    allow_unverified_usage: bool = False,
    protection: Protection | None = None,
) -> _Completion:
    try:
        async with magpie_client(config, on_dispatch=on_dispatch, protection=protection) as client:
            response = await client.post(
                "/v1/chat/completions",
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": content}],
                    **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
                    "stream": False,
                    **({"max_tokens": max_tokens} if max_tokens is not None else {}),
                },
            )
            response.raise_for_status()
            completion = _GatewayCompletion if allow_unverified_usage else _Completion
            return completion.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError) as exc:
        raise ModelTestError("unavailable", error_category=magpie_error_category(exc)) from None
