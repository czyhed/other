"""Versioned model access stored beside the atomic admission ledger."""

import json
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints, TypeAdapter, ValidationError
from redis.asyncio import Redis

from ajazz_workbench.config import GatewayConfig
from ajazz_workbench.contracts.model_access import (
    ModelAccessGuard,
    ModelAccessSnapshot,
)
from ajazz_workbench.effective_gateway_policy import EffectivePolicy


class ModelAccessUnavailable(Exception):
    pass


def access_key(prefix: str) -> str:
    return prefix + ":model-access"


_READ = """
local p,access,employee,department = KEYS[1],KEYS[2],ARGV[1],ARGV[2]
local baseline = access..':baseline'
local result = {
    redis.call('GET',p..':deployment') or '',
    redis.call('HGET',baseline,'digest') or '',
    redis.call('HGET',access,'revision') or '0',
    redis.call('HGET',baseline,'version') or '',
    redis.call('HGET',baseline,'default') or '',
    redis.call('HGET',baseline,'employee:'..employee) or '',
    redis.call('HGET',access,'employee:'..employee) or '',
    redis.call('HGET',access,'department:'..department) or '',
    redis.call('HGET',p..':department:'..department,'policy') or '',
    redis.call('HGETALL',p..':employee:'..employee),
    redis.call('SISMEMBER',p..':employees',employee),
    redis.call('SISMEMBER',p..':departments',department),
    redis.call('GET',p..':onboarding') or ''
}
if ARGV[3] == 'groups' then
    result[14] = redis.call('HGET',access,'group:employee:'..employee) or ''
    result[15] = redis.call('HGET',access,'group:department:'..department) or ''
end
return result
"""

_MODELS = TypeAdapter(list[Annotated[str, StringConstraints(min_length=1, max_length=256)]])


class ModelAccessRepository:
    def __init__(self, ledger: Redis):
        self.ledger = ledger

    async def read_for_admission(
        self, enterprise: str, employee: UUID, department: UUID, deployment: GatewayConfig
    ) -> tuple[ModelAccessSnapshot, ModelAccessGuard]:
        return await self._read(enterprise, employee, department, deployment)

    async def _read(
        self,
        enterprise: str,
        employee: UUID | None,
        department: UUID | None,
        deployment: GatewayConfig | None = None,
        *,
        expected_digest: str | None = None,
        include_groups: bool = False,
    ) -> tuple[ModelAccessSnapshot, ModelAccessGuard]:
        prefix = f"gateway:{enterprise}"
        (
            digest,
            baseline_digest,
            revision,
            version,
            default,
            personal,
            employee_override,
            department_override,
            department_policy,
            grants,
            employee_seen,
            department_seen,
            onboarding,
            *group_ids,
        ) = await self.ledger.eval(
            _READ,
            2,
            prefix,
            access_key(prefix),
            str(employee or ""),
            str(department or ""),
            "groups" if include_groups else "",
        )
        if deployment is not None:
            expected_digest = deployment.deployment_digest
        if not digest or (expected_digest is not None and digest != expected_digest):
            raise ModelAccessUnavailable()
        if baseline_digest == digest:
            enterprise_default = frozenset(_MODELS.validate_json(default))
            configured_personal = frozenset(_MODELS.validate_json(personal)) if personal else None
        elif deployment is not None and not baseline_digest and revision == "0":
            # The upgraded API can serve the existing policy before the publisher adopts it.
            version = deployment.version
            enterprise_default = deployment.verified_default_models
            configured_personal = deployment.employee_models.get(employee)
        else:
            raise ModelAccessUnavailable()
        legacy_grants = frozenset(
            model
            for model, grant_version in zip(grants[::2], grants[1::2], strict=True)
            if grant_version == version
        )
        if employee_override:
            configured_personal = (
                None
                if employee_override == "null"
                else frozenset(_MODELS.validate_json(employee_override))
            )
            legacy_grants = None
        if deployment is None and enterprise_default and onboarding:
            # Administrative preview projects first-use enrollment without spending quota
            # or creating state for the employee. Admission uses the materialized rule.
            if employee is not None and not employee_seen and not employee_override:
                legacy_grants = legacy_grants | enterprise_default
            if department is not None and not department_seen:
                default_rule = json.loads(onboarding)
                del default_rule["call_limit"]
                department_policy = json.dumps(default_rule)
        try:
            rule = EffectivePolicy.model_validate_json(department_policy)
        except ValidationError:
            rule = None
        department_models = rule.model_ids if rule else []
        if department_override:
            department_models = _MODELS.validate_json(department_override)
        employee_group, department_group = group_ids or ("", "")
        try:
            snapshot = ModelAccessSnapshot(
                int(revision),
                enterprise_default,
                configured_personal,
                frozenset(department_models),
                rule is not None,
                legacy_grants,
                UUID(employee_group)
                if employee_group and employee_override not in {"", "null"}
                else None,
                UUID(department_group) if department_group and department_override else None,
            )
        except ValueError:
            raise ModelAccessUnavailable from None
        return snapshot, ModelAccessGuard(department_policy, employee_override, department_override)
