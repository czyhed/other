"""Versioned model access stored beside the atomic admission ledger."""

import json
from dataclasses import dataclass
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import StringConstraints, TypeAdapter, ValidationError
from redis.asyncio import Redis

from ajazz_workbench.config import GatewayConfig
from ajazz_workbench.contracts.model_access import (
    EmployeeModelAccessMode,
    ModelAccessGuard,
    ModelAccessSnapshot,
    ModelGroup,
)
from ajazz_workbench.effective_gateway_policy import EffectivePolicy


class ModelAccessUnavailable(Exception):
    pass


def access_key(prefix: str) -> str:
    return prefix + ":model-access"


def model_groups_key(prefix: str) -> str:
    return access_key(prefix) + ":groups"


def parse_model_group(field: str, value: str) -> ModelGroup:
    try:
        group = ModelGroup.model_validate_json(value)
    except ValidationError:
        raise ModelAccessUnavailable from None
    if field != f"id:{group.id}":
        raise ModelAccessUnavailable
    return group


FIRST_LOGIN_GROUP = "first-login-group"
FIRST_LOGIN_SNAPSHOT = "first-login-snapshot"
FIRST_LOGIN_REVISION = "first-login-revision"


def first_login_snapshot_id(enterprise: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"ajazz:first-login-default:{enterprise}")


@dataclass(frozen=True)
class FirstLoginSelection:
    group_id: UUID
    model_ids: list[str]


_APPLY_FIRST_LOGIN = """
local prefix,access = KEYS[1],KEYS[2]
local employee, group, models = ARGV[1],ARGV[2],ARGV[3]
local target, marker = 'employee:'..employee, 'first-login:'..employee
if redis.call('HEXISTS',access,marker) == 1 then return 'complete' end
local baseline = access..':baseline'
local digest = redis.call('GET',prefix..':deployment')
if not digest or redis.call('HGET',baseline,'digest') ~= digest then return 'unavailable' end
-- Presence, not truthiness of the selection: both [] and null are explicit admin writes.
if redis.call('HEXISTS',access,target) == 1 or redis.call('HEXISTS',baseline,target) == 1 then
    redis.call('HSET',access,marker,'preserved')
    return 'complete'
end
local revision = tonumber(redis.call('HGET',access,'revision'))
if not revision then return 'unavailable' end
revision = revision + 1
local now = redis.call('TIME')
local audit = redis.pcall('XADD',access..':audit','*','actor','system:first-login','target',target,
    'action','assign_first_login_group','result','saved','revision',revision,'timestamp',now[1])
if type(audit)=='table' and audit.err then return 'unavailable' end
redis.call('HSET',access,'revision',revision,target,models,'group:'..target,group,marker,'assigned')
return 'complete'
"""


_READ = """
local p,access,employee,department = KEYS[1],KEYS[2],ARGV[1],ARGV[2]
local baseline = access..':baseline'
local first_login = redis.call('HGET',access,'first-login:'..employee) or ''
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
    redis.call('GET',p..':onboarding') or '',
    first_login
}
if ARGV[3] ~= '' or first_login == 'assigned' or first_login == 'preserved' then
    result[15] = redis.call('HGET',access,'group:employee:'..employee) or ''
    result[16] = ARGV[3] == 'groups' and redis.call('HGET',access,'group:department:'..department) or ''
end
return result
"""

_MODELS = TypeAdapter(list[Annotated[str, StringConstraints(min_length=1, max_length=256)]])


class ModelAccessRepository:
    def __init__(self, ledger: Redis):
        self.ledger = ledger

    async def first_login_default_record(
        self, enterprise: str, *, allow_unavailable_group: bool = False
    ) -> tuple[int, UUID | None, ModelGroup | None]:
        prefix = f"gateway:{enterprise}"
        # Read the revision and the inline snapshot together. Named groups are immutable.
        revision, selected, snapshot = await self.ledger.hmget(
            access_key(prefix), FIRST_LOGIN_REVISION, FIRST_LOGIN_GROUP, FIRST_LOGIN_SNAPSHOT
        )
        try:
            revision = int(revision or 0)
            group_id = UUID(selected) if selected else None
        except (TypeError, ValueError, AttributeError):
            raise ModelAccessUnavailable from None
        if group_id is None:
            return revision, None, None
        field = f"id:{group_id}"
        if snapshot and group_id == first_login_snapshot_id(enterprise):
            record = snapshot
        else:
            # An older server can change the selected ID without updating the inline copy.
            record = await self.ledger.hget(model_groups_key(prefix), field) or snapshot
        try:
            group = parse_model_group(field, record) if record else None
        except ModelAccessUnavailable:
            if not allow_unavailable_group:
                raise
            group = None
        return revision, group_id, group

    async def first_login_selection(self, enterprise: str) -> FirstLoginSelection | None:
        _, group_id, group = await self.first_login_default_record(enterprise)
        if group_id is None:
            return None
        if group is None:
            raise ModelAccessUnavailable
        return FirstLoginSelection(group.id, group.model_ids)

    async def apply_first_login_selection(
        self, enterprise: str, employee_id: UUID, selection: FirstLoginSelection
    ) -> None:
        prefix = f"gateway:{enterprise}"
        result = await self.ledger.eval(
            _APPLY_FIRST_LOGIN, 2, prefix, access_key(prefix), str(employee_id),
            str(selection.group_id), json.dumps(selection.model_ids),
        )
        if result != "complete":
            raise ModelAccessUnavailable

    async def read_for_admission(
        self,
        enterprise: str,
        employee: UUID,
        department: UUID,
        deployment: GatewayConfig,
        *,
        has_first_login_selection: bool,
    ) -> tuple[ModelAccessSnapshot, ModelAccessGuard]:
        snapshot, guard = await self._read(
            enterprise, employee, department, deployment,
            has_first_login_selection=has_first_login_selection,
        )
        if has_first_login_selection and snapshot.inherits_implicitly:
            raise ModelAccessUnavailable
        return snapshot, guard

    async def _read(
        self,
        enterprise: str,
        employee: UUID | None,
        department: UUID | None,
        deployment: GatewayConfig | None = None,
        *,
        expected_digest: str | None = None,
        include_groups: bool = False,
        explicit_department_ids: frozenset[UUID] = frozenset(),
        proposed_mode: EmployeeModelAccessMode | None = None,
        has_first_login_selection: bool = False,
    ) -> tuple[ModelAccessSnapshot, ModelAccessGuard]:
        prefix = f"gateway:{enterprise}"
        group_fields = "groups" if include_groups else "employee-group" if has_first_login_selection else ""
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
            first_login,
            *group_ids,
        ) = await self.ledger.eval(
            _READ,
            2,
            prefix,
            access_key(prefix),
            str(employee or ""),
            str(department or ""),
            group_fields,
        )
        if deployment is not None:
            expected_digest = deployment.deployment_digest
            explicit_department_ids = deployment.explicit_department_ids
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
        employee_group, department_group = group_ids or ("", "")
        if employee_override in {"", "null"}:
            employee_group = ""
        # Use the proposed mode on edits and preserve the cohort across marker loss.
        uses_group = bool(employee_group) if proposed_mode is None else proposed_mode == "group"
        first_login_cohort = has_first_login_selection or first_login in {"assigned", "preserved"}
        personal_only_department = None
        if first_login_cohort and not department_override and department not in explicit_department_ids:
            if rule is not None:
                personal_only_department = frozenset(rule.model_ids)
            if uses_group:
                rule = None
        department_models = rule.model_ids if rule else []
        if department_override:
            department_models = _MODELS.validate_json(department_override)
        try:
            snapshot = ModelAccessSnapshot(
                int(revision),
                enterprise_default,
                configured_personal,
                frozenset(department_models),
                rule is not None,
                legacy_grants,
                UUID(employee_group) if employee_group else None,
                UUID(department_group) if department_group and department_override else None,
                personal_only_department=personal_only_department,
            )
        except ValueError:
            raise ModelAccessUnavailable from None
        return snapshot, ModelAccessGuard(department_policy, employee_override, department_override)
