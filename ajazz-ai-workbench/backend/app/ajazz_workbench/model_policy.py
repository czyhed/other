from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench.config import GatewayConfig, MagpieTestPolicy, Settings
from ajazz_workbench.contracts.gateway_v1 import CapabilityDeclaration, TokenUsage
from ajazz_workbench.contracts.model_policy import (
    AuthorizedModel,
    EmployeeModelPolicy,
    ModelTestResult,
)
from ajazz_workbench.effective_gateway_policy import EffectivePolicy
from ajazz_workbench.gateway_deployment import (
    DeploymentUnavailable,
    enroll_verified_employee,
    gateway_config,
    namespace,
)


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


class _Completion(BaseModel):
    object: Literal["chat.completion"]
    choices: list[_Choice] = Field(min_length=1)
    usage: TokenUsage | None = None


class ModelTestError(Exception):
    def __init__(self, reason: Literal["unconfigured", "unavailable", "forbidden"]):
        self.reason = reason


def _test_config(settings: Settings) -> MagpieTestPolicy | None:
    return settings.magpie_test_policy if settings.app_env == "test" else None


def magpie_client(config: GatewayConfig) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=str(config.origin),
        headers={"Authorization": f"Bearer {config.gateway_key.get_secret_value()}"},
        timeout=2,
        trust_env=False,
    )


async def employee_model_policy(
    settings: Settings,
    employee_id: UUID,
    ledger: Redis | None = None,
    *,
    config: GatewayConfig | None = None,
    department_id: UUID | None = None,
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
    allowed = config.employee_models.get(
        employee_id, config.verified_default_models if config.deployment_digest else frozenset()
    )
    if config.deployment_digest is not None:
        if department_id is None or ledger is None:
            return EmployeeModelPolicy(version=config.version, gateway_status="no-access")
        try:
            if config.verified_default_models and not await enroll_verified_employee(
                settings, ledger, config, employee_id, department_id
            ):
                return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
            prefix = namespace(settings)
            snapshot = await ledger.hget(f"{prefix}:department:{department_id}", "policy")
            effective = EffectivePolicy.model_validate_json(snapshot or "{}")
            grants = await ledger.hgetall(f"{prefix}:employee:{employee_id}")
            allowed = allowed.intersection(effective.model_ids).intersection(
                model for model, version in grants.items() if version == config.version
            )
        except ValidationError:
            return EmployeeModelPolicy(version=config.version, gateway_status="no-access")
        except RedisError:
            return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
    if not allowed:
        return EmployeeModelPolicy(version=config.version, gateway_status="no-access")
    try:
        async with magpie_client(config) as client:
            response = await client.get("/v1/models")
            response.raise_for_status()
            catalog = _Catalog.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError):
        return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
    if len({row.id for row in catalog.data}) != len(catalog.data):
        return EmployeeModelPolicy(version=config.version, gateway_status="unavailable")
    models = tuple(row.public_model() for row in catalog.data if row.id in allowed)
    return EmployeeModelPolicy(
        version=config.version,
        gateway_status=("ready" if config.deployment_digest else "test-only")
        if models
        else "no-access",
        models=models,
    )


async def run_model_test(settings: Settings, employee_id: UUID, model_id: str) -> ModelTestResult:
    config = _test_config(settings)
    if config is None:
        raise ModelTestError("unconfigured")
    policy = await employee_model_policy(settings, employee_id)
    if policy.gateway_status == "unavailable":
        raise ModelTestError("unavailable")
    if not any(model.id == model_id and model.capabilities.text for model in policy.models):
        raise ModelTestError("forbidden")
    await dispatch_test_text(config, model_id, "Isolated AJAZZ model policy test", max_tokens=1)
    return ModelTestResult(model_id=model_id, policy_version=config.version)


async def dispatch_test_text(
    config: GatewayConfig, model_id: str, content: str, *, max_tokens: int | None, reasoning_effort: str | None = None
) -> _Completion:
    try:
        async with magpie_client(config) as client:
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
            return _Completion.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError):
        raise ModelTestError("unavailable") from None
