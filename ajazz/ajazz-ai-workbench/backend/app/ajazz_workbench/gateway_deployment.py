"""Explicit server gateway configuration and atomic policy publication.

No supplier credential enters this application. Only its independent Magpie access key
is read here; operator files and effective policy remain on the server.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError, field_validator
from redis.asyncio import Redis
from redis.exceptions import RedisError

from ajazz_workbench import audit_management
from ajazz_workbench.audit import AuditSettings, event, stage
from ajazz_workbench.config import GatewayConfig, Settings, get_settings
from ajazz_workbench.repositories.model_access import access_key


class DeploymentUnavailable(Exception):
    def __init__(self):
        super().__init__("gateway deployment is unavailable or not published")


class DepartmentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model_ids: list[str] = Field(max_length=256)
    redaction_version: str = Field(min_length=1, max_length=100)
    mask_literals: list[str] = Field(min_length=1, max_length=64)
    call_limit: int | None = Field(ge=0, le=1_000_000)

    @field_validator("mask_literals", "model_ids")
    @classmethod
    def bounded_terms(cls, value: list[str]) -> list[str]:
        if any(not term or len(term) > 256 for term in value):
            raise ValueError("invalid policy term")
        return value


class DeploymentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    version: str = Field(min_length=1, max_length=100)
    origin: AnyHttpUrl
    gateway_key_file: Path
    employee_models: dict[UUID, frozenset[str]]
    departments: dict[UUID, DepartmentPolicy]
    verified_employee_default: DepartmentPolicy | None = None

    @field_validator("origin")
    @classmethod
    def private_transport_or_https(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if (
            value.username is not None
            or "@" in str(value)
            or value.path != "/"
            or value.query is not None
            or value.fragment is not None
        ):
            raise ValueError("a bare gateway origin is required")
        if value.scheme == "http" and (
            value.host not in {"magpie", "localhost", "127.0.0.1", "[::1]"}
            or not value.port
            or value.port < 1024
        ):
            raise ValueError("plaintext is allowed only for the private Magpie service or loopback")
        return value

    @field_validator("gateway_key_file")
    @classmethod
    def absolute_key_file(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("absolute key path required")
        return value

    @field_validator("employee_models")
    @classmethod
    def bounded_models(cls, value: dict[UUID, frozenset[str]]) -> dict[UUID, frozenset[str]]:
        if len(value) > 10_000 or any(
            len(models) > 256 or any(not model or len(model) > 256 for model in models)
            for models in value.values()
        ):
            raise ValueError("invalid employee models")
        return value

    def published_document(self) -> str:
        public = self.model_dump(mode="json", exclude={"gateway_key_file"})
        if self.verified_employee_default is None:
            public.pop("verified_employee_default", None)
        public["employee_models"] = {
            str(employee): sorted(models) for employee, models in self.employee_models.items()
        }
        return json.dumps(public, sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.published_document().encode()).hexdigest()


def read_private_bytes(path: Path, limit: int) -> bytes:
    if not path.is_absolute():
        raise DeploymentUnavailable()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or info.st_mode & 0o077
            or info.st_size > limit
        ):
            raise DeploymentUnavailable()
        content = source.read(limit + 1)
        if len(content) > limit:
            raise DeploymentUnavailable()
        return content


def load_deployment(settings: Settings) -> DeploymentPolicy:
    try:
        if not settings.gateway_enabled or settings.gateway_deployment_file is None:
            raise DeploymentUnavailable()
        policy = DeploymentPolicy.model_validate_json(
            read_private_bytes(settings.gateway_deployment_file, 1024 * 1024)
        )
        if policy.enterprise_id != settings.dingtalk_corp_id:
            raise DeploymentUnavailable()
        return policy
    except (OSError, ValueError, ValidationError):
        raise DeploymentUnavailable() from None


def gateway_config(settings: Settings) -> GatewayConfig | None:
    if not settings.gateway_enabled:
        return settings.magpie_test_policy if settings.app_env == "test" else None
    return _gateway_config(load_deployment(settings))


def _gateway_config(policy: DeploymentPolicy) -> GatewayConfig:
    try:
        key = read_private_bytes(policy.gateway_key_file, 4096).decode("ascii").rstrip("\n")
        if not key or not all(33 <= ord(char) <= 126 for char in key):
            raise DeploymentUnavailable()
        return GatewayConfig(
            origin=policy.origin,
            gateway_key=key,
            version=policy.version,
            employee_models=policy.employee_models,
            deployment_digest=policy.digest,
            explicit_department_ids=frozenset(policy.departments),
            verified_default_models=frozenset(policy.verified_employee_default.model_ids)
            if policy.verified_employee_default
            else frozenset(),
        )
    except (OSError, ValueError, ValidationError):
        raise DeploymentUnavailable() from None


def namespace(settings: Settings) -> str:
    return (
        f"{'gateway' if settings.gateway_enabled else 'gateway-test'}:{settings.dingtalk_corp_id}"
    )


# Called only after authoritative roster verification. Membership distinguishes first
# sight from an explicit empty grant or a subsequent withdrawal. A version change
# shares the publish transaction with the membership reset; never refill used quota.
_ENROLL = """
local p,emp,dept=KEYS[1],ARGV[3],ARGV[4]
if redis.call('GET',p..':deployment') ~= ARGV[1] then return 0 end
local raw=redis.call('GET',p..':onboarding')
if not raw then return 0 end
local rule=cjson.decode(raw)
if redis.call('SADD',p..':departments',dept)==1 then
    local key=p..':department:'..dept
    local used=tonumber(redis.call('HGET',key,'used_calls') or '0')
    local available=rule.call_limit==cjson.null and "unlimited" or math.max(0,rule.call_limit-used)
    rule.call_limit=nil
    redis.call('HSET',key,'available_calls',available,
        'used_calls',used,'policy',cjson.encode(rule))
end
if redis.call('SADD',p..':employees',emp)==1 then
    for _,model in ipairs(rule.model_ids) do
        redis.call('HSET',p..':employee:'..emp,model,ARGV[2])
    end
end
return 1
"""


async def enroll_verified_employee(settings, ledger, config, employee_id, department_id):
    return await ledger.eval(
        _ENROLL,
        1,
        namespace(settings),
        config.deployment_digest,
        config.version,
        str(employee_id),
        str(department_id),
    )


# All policy/grant changes are atomic with admission's snapshot comparison. Each
# version can be published only once, and idempotent publication never refills quota.
_PUBLISH = """
local prefix = ARGV[1]
local doc = cjson.decode(ARGV[2])
local digest = ARGV[3]
local access = KEYS[1]
local baseline = access..':baseline'
local previous = redis.call('GET',prefix..':deployment') or ''
local adopted = redis.call('HGET',baseline,'digest') == previous

local function model_list(models)
    return #models == 0 and '[]' or cjson.encode(models)
end

local function publish_access()
    redis.call('DEL',baseline)
    local default = doc.verified_employee_default
    redis.call('HSET',baseline,'digest',digest,'version',doc.version,
        'default',default and model_list(default.model_ids) or '[]')
    for employee,models in pairs(doc.employee_models) do
        redis.call('HSET',baseline,'employee:'..employee,model_list(models))
    end
    redis.call('HINCRBY',access,'revision',1)
end

if previous == digest and adopted then
    return 'unchanged'
end
if previous ~= ARGV[5] then return 'stale_deployment' end
if previous == digest then
    -- Adopt legacy grants and counters in place, after verifying the published rules.
    local function matches(key, field, expected)
        local raw
        if field then raw = redis.call('HGET',key,field) else raw = redis.call('GET',key) end
        if not raw then return not expected end
        local ok, rule = pcall(cjson.decode,raw)
        return ok and expected and type(rule)=='table' and
            cjson.encode(rule.model_ids)==cjson.encode(expected.model_ids) and
            cjson.encode(rule.mask_literals)==cjson.encode(expected.mask_literals) and
            rule.redaction_version==expected.redaction_version and
            rule.call_limit==expected.call_limit
    end
    if not matches(prefix..':onboarding',false,doc.verified_employee_default) then
        return 'migration_mismatch'
    end
    for department,policy in pairs(doc.departments) do
        local live = {model_ids=policy.model_ids, mask_literals=policy.mask_literals,
                      redaction_version=policy.redaction_version}
        if not matches(prefix..':department:'..department,'policy',live) then
            return 'migration_mismatch'
        end
    end
    publish_access()
    return 'unchanged'
end
if previous ~= '' and not adopted then return 'migration_required' end
if redis.call('SISMEMBER',prefix..':versions',doc.version) == 1 then return 'version_reused' end
local old = redis.call('SMEMBERS',prefix..':employees')
for _,employee in ipairs(old) do redis.call('DEL',prefix..':employee:'..employee) end
redis.call('DEL',prefix..':employees')
for employee,models in pairs(doc.employee_models) do
    redis.call('SADD',prefix..':employees',employee)
    for _,model in ipairs(models) do
        redis.call('HSET',prefix..':employee:'..employee,model,doc.version)
    end
end
for department,policy in pairs(doc.departments) do
    local key = prefix..':department:'..department
    local used = tonumber(redis.call('HGET',key,'used_calls') or '0')
    redis.call('HSET',key,'available_calls',policy.call_limit==cjson.null and 'unlimited' or math.max(0,policy.call_limit-used),
        'policy',cjson.encode({model_ids=policy.model_ids,redaction_version=policy.redaction_version,
                             mask_literals=policy.mask_literals}), 'used_calls',used)
end
local departments = redis.call('SMEMBERS',prefix..':departments')
for _,department in ipairs(departments) do
    if not doc.departments[department] then
        redis.call('HDEL',prefix..':department:'..department,'policy')
        redis.call('HSET',prefix..':department:'..department,'available_calls',0)
    end
end
redis.call('DEL',prefix..':departments')
for department,_ in pairs(doc.departments) do redis.call('SADD',prefix..':departments',department) end
if doc.verified_employee_default then
    redis.call('SET',prefix..':onboarding',cjson.encode(doc.verified_employee_default))
else
    redis.call('DEL',prefix..':onboarding')
end
publish_access()
redis.call('SET',prefix..':deployment',digest)
redis.call('SADD',prefix..':versions',doc.version)
local now = redis.call('TIME')
redis.call('XADD',prefix..':policy-audit','*','actor',ARGV[4], 'version',doc.version,
    'previous_digest',previous,'effective_digest',digest,'timestamp',now[1])
return 'published'
"""


async def publish(settings: Settings, ledger: Redis, *, actor: str) -> str:
    record = None
    if AuditSettings().audit_enabled:
        action = "publish_gateway_policy"
        enterprise = settings.dingtalk_corp_id
        record = event(
            None, enterprise, action,
            actor="system", role="system", source="system", result="attempt",
            resource=audit_management.config_target(enterprise, action), operation_id=uuid4(),
        )
        await stage(ledger, record)
    try:
        return await _publish(settings, ledger, actor, record)
    except DeploymentUnavailable:
        # Validation and CAS refusals are definitive. A lost Redis reply remains an open attempt.
        if record:
            await stage(ledger, audit_management.outcome(record, "failure"))
        raise


async def _publish(settings, ledger, actor, record):
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,100}", actor):
        raise DeploymentUnavailable()
    prefix = namespace(settings)
    previous = await ledger.get(prefix + ":deployment") or ""
    policy = load_deployment(settings)
    # Validate the credential for this exact document before making it effective.
    _gateway_config(policy)
    result = await audit_management.evaluate(
        ledger, _PUBLISH, 1, access_key(prefix), prefix, policy.published_document(), policy.digest,
        actor, previous, record=record,
    )
    if result not in {"published", "unchanged"}:
        raise DeploymentUnavailable()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Publish private server gateway policy without resetting usage"
    )
    parser.add_argument("action", choices=["publish"])
    parser.add_argument("--actor", required=True)
    args = parser.parse_args()

    async def run():
        settings = get_settings()
        async with Redis.from_url(settings.redis_url, decode_responses=True) as ledger:
            return await publish(settings, ledger, actor=args.actor)

    try:
        print(asyncio.run(run()))
    except (DeploymentUnavailable, RedisError, OSError, ValueError):
        raise SystemExit(
            "Gateway policy was not published; check private configuration and Redis."
        ) from None


if __name__ == "__main__":
    main()
